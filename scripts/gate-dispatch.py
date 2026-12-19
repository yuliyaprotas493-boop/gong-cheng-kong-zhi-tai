#!/usr/bin/env python3
"""gate-dispatch.py — 派活前任务书闸门（工部 2026-12-17，2026-12-18 强化）

依据 AGENTS.md 与运行制度：任务书四要素（目标/原文输入/边界禁区/验收回执）
必须齐全且填实；常驻席位绑通道前须真测并核额度（无额度、额度不明不许绑）；
审查者不得参与施工，L2 审查至少 2 人。本闸门做机械核验，语义仍归门下。

检查项（任一不过即退出码非 0）：
  1. 四要素齐全 —— ## 目标 / ## 原文输入 / ## 验收回执 四节
     必须存在，且剥掉 <占位符> 与注释后仍有实际内容。
  2. 级别已选定 —— 必须有「级别：」行且写明唯一 L0/L1/L2；留候选原样、写
      「待定」等识别不出的值、多候选并存或缺行都按未裁决拦截，绝不静默按
      默认口径放行（拿不准就升一级写死）。
  3. 席位通道额度已核 —— ## 席位通道 节每行席位必须带四个字段：
     通道 / 额度已核(YYYY-MM-DD) / 剩余 / 重置；额度已核缺失、写「未核」
     或核对日超过 --max-age-days（默认 1 天，额度每天刷新两次）判违规。
     支持 `- 席位 | 键: 值` 行式与 markdown 表格式两种写法。
  4. 审查人不参与施工 —— 施工: 与 审查: 名单（`席位@模型` 逗号分隔）取
     交集判违规；L1/L2 必须有审查，L2 审查至少 2 人，统筹也不得兼任 L1/L2
     审查。家族交叉（审查至少 1 人与全部施工不同家族）需模型家族表，本闸门
     只提示人工核验，不判。
  5. 施工路非主干独占（2026-12-18 强化）—— L1/L2 必须按
     「- 施工路N: 席位@模型, 席位@模型 | 工作区: … 分支: … 产出: …」逐路
     声明；旧式扁平 `施工:` 列单不证分路并行，一律拦。每路必须声明工作区
     与分支；分支/工作区写 main/master/develop/trunk/主干 的判「占主干」
     拦截；两路共用同一分支或同一工作区路径也拦（分路隔离是假的）。
     每路必须有独立产出路径（一路一产出，回执指得到文件）。
  6. 每路模型数达级别门槛（2026-12-18 强化）—— L1/L2 至少 2 路并行，每路
     至少 2 个不同模型（席位@模型 令牌缺 @模型、或同模型双开凑数都算不达标）；
     L2 全任务（施工+审查）至少 6 实例。家族数门槛只在 --roster 名册提供家族
     映射时机械判（L1 每路 ≥2 家族、L2 全任务 ≥3 家族），名册缺家族信息降级
     为人工核验提示。
  7. 外部 Agent 承担施工（2026-12-18 强化）—— 施工席位不得是内置角色
     （Muse/太子/中书/门下/尚书：统筹与审查线不下场施工）；给了
     --roster 名册（默认 backend/data/agent-roster.json，可用环境变量
     CONSOLE_AGENT_ROSTER 覆写）时，每个施工席位必须已登记且 kind=external，
     Muse 原生子代理（kind=native）承担施工直接拦；名册没接通时只按内置
     禁区拦并在输出明标「外部登记核验未接通」，不静默当通过。
  8. 每路登记行齐全（2026-12-19 干活零人急修，刑部条件2/5 返工）——
     干活显示只认 workers-live.json 登记心跳，登记靠派活方记性已实证
     失效（2026-12-18 22:55 后派的活无人登记，工程台在干人数归零）。
     任务书必须在「编成/登记」节内为每条施工路**与每名审查人**写明
     登记命令 `workers.py register|run ... --id 真id`（外部 CLI 用
     run 包装、已有进程用 register --watch-pid、无进程句柄用 register）；
     id 必须是真 id：占位形态（<路1id> 等尖括号/占位词、AGENTS/README
     模板字面真路id/placeholder/example/sample）与非法字符
     直接拦截不计数，正文其他节提及登记命令不计数；多行续行（行尾
     反斜杠或 -- 参数续行）与引号包 id 正常计数不误拦。路 id 互不
     重复；缺行/少行/重 id/占位 id 拦截，不得开跑后补登记。
  9. 常驻指令注入齐全（2026-12-19 礼部施工）—— 任务书声明的每名施工与
     审查席位必须在「## 常驻指令注入（程序生成，勿手改）」节有对应注入块
     （scripts/seat-instruction.py 生成：INSTRUCTION.md+BOT.md+MEMORY.md
     全文带 seat slug/来源/sha256 指纹/注入日期）。缺块、指纹与注入内容
     不一致（手改）、指纹与当前席位文件不一致（过期，须重跑注入）、
     注入块只有占位/固定节不全、席位中文名映射不到 slug、席位文件缺失，
     一律拦截并点名。返工绑核（刑部条件1/2）：一块只满足一名声明
     （双席泛称与具名并存须注两席，已核计数按 distinct slug）；注入块
     必须在固定节内（节外/标题微改/多节不计数并拦截）；来源须精确等于
     <seats-dir名>/<slug>/INSTRUCTION.md; …BOT.md; …MEMORY.md 三段；
     注入日期须为真实 YYYY-MM-DD、块头与字段一致且不得为未来日期。
     席位文件目录 --seats-dir（默认仓库 bots/，环境变量
     CONSOLE_SEATS_DIR 可覆；本机档案传 ~/workspace/bots）。

 10. MiniMax+DeepSeek 大量真派（2026-12-19 绽定，刑部审 3 条件返工、
     复核 1 条件返工2、再复核 1 条件返工3、机制2 正向谓词白名单）——
     任务书必须有标题锚定「## MiniMax+DeepSeek 大量真派」节（允许其后
     括号注记，不允许前缀词/缺通道名/附录说明冒充；只许一节，围栏内
     标题不算），节内逐行声明 MiniMax路N / DeepSeek路N，两通道各至少
     2 路（编码/审查都可计、须真产物，产物真实性归独审，本闸门只核
     声明结构）。计数前剥围栏块与 HTML 注释（围栏记标记种类与长度，
     闭合须同种、长度 ≥ 开围栏且闭合行除标记外仅空白：``` 内 ~~~
     或反之不闭合、```` 内 ``` 不闭合、``` 内 ```python 带 info
     string 不闭合，均按围栏内内容剥），表格/围栏/
     注释内写法不计数；任务描述与产出值过占位判定（模板占位 <…>/
     待定/TODO 原样不计数）、空任务不计数、产出须具路径形态（至少含
     / 或文件扩展名且非纯扩展名，产出 x 不计数）；路号去重且同通道
     同产出只算 1 路，产出入去重集合前先路径规范化（去 ./ 前缀、合并
     连续 /、normpath 消内部 ./ 与可消 ..，out/m1.md 与 ./out/m1.md、
     out//m1.md 同一文件别名不凑路；../out/m1.md 与 out/m1.md 真不同
     不误伤）。缺节、或某通道路数 <2 且无明标降级行判违规拦截；降级
     行须以「降级:」锚定起头、通道名为其后第一个通道词（一行只降一
     通道）、理由命中正向降级谓词白名单（机制2，刑部终复核残余
     改进：不再靠否定词表。理由按标点分段，每段须被白名单词元
     完全覆盖且含真谓词才成立——谓词：真测不可用/真测失败/通道
     不可用/真测报错/报错/连接超时/请求超时/不可用、429 事件
     （是/返回(了)/出现(了)/发生(了)/触发(了)/收到/遇到(了)+429，
     可带事件/硬停/限流中/限流/错误/报错）、(周/月/日)额度(已)
     耗尽/用尽/用完、无/没有/没(可用)额度、(周/月/日)额度(为/是)
     0(%)/(周/月/日)额度(还)剩/剩余0(%)/额度不足/不够用/不够/
     没了/没有了；非计数连接词：并非额度问题/不是额度问题/并非
     额度/不是没额度/不是没有额度/不是无额度/没有出现429/没有
     429/未出现429/没出现429/未发生429/无429/未重置/待重置/未
     恢复/硬停/但/了。返工堵拼接：429 否定连接词紧跟裸报错（没有
     429报错等）该段不成立、没有429但报错不误伤；机制3：毒化前缀
     后紧跟但时但后子段独立判定（没有429报错但真测不可用放行、
     但额度充足/但没有429报错拦截，真测不可用但额度充足口径不变，
     不按但全拆段）；数字间 . / 与中英文逗号不分段（429.5/0.429/
     1/429/额度还剩0.5%/额度还剩0，5%/429，5 不冒充，不是没额度，
     是429/429，额度耗尽不误伤）。段内有未覆盖残余
     字即不成立：额度依然充足/毫无问题/完全够用/还剩很多、429
     并不存在/根本没发生/从来没有发生过、不见429踪影、并非真测
     不可用、额度未耗尽等冒充降级一律拦截，不逐词扩否定表；无
     额度/没有额度了/并非额度问题真测不可用/真测不可用无429/
     不是没额度是429/额度为0未重置等真降级不误伤；额度非常紧张
     非耗尽、不成立，须写真谓词）、证据值具路径形态
     （证据: .md、证据: / 不放行），合规明标降级 warn 放行。订阅不
     闲置：只核额度不派活过不了闸。
 11. 席位核验（2026-12-19 指南落地10）—— 任务书声明的施工席与审查席
     逐席读席位绑定真相源 backend/data/seat-bindings.json（--seat-bindings
     或环境变量 CONSOLE_SEAT_BINDINGS 可覆，便于自测注入夹具；真相源只读，
     本闸门不写），先复算指纹（seat_bindings.bindings_fingerprint 共用
     实现，缺失/不符疑手改即拦），时效与 execution_loop 预检同口径：
     generatedAt 缺失/不可解析/在未来（容差 300 秒，同 execution_loop
     age<-300）/年龄 >26 小时（QUOTA_MAX_AGE_SEC 同值）fail-closed
     拦截点名年龄，降级不覆盖，须程序重生成。再核每席
     verificationStatus=已核实（且 bindingVerified=true、verifiedAt
     非空可解析且不晚于当前时刻、容差 300 秒，三者不一致按未核实）
     且 onboarded=true。未核实/未上岗/真相源缺席/真相源读不到或损坏/过期
     一律 fail-closed 拦截并点名席位与状态，不静默放行。双席泛称
     （工部/兵部/中书）靠固定注入节内的注入块 slug 定席（一块只满足
     一名声明，与检查 9 同口径二分匹配）；泛称无注入块定席、或注入
     候选两席一好一坏无法确定派哪席，拦截须具名声明。合规降级出口：
     逐席一行「- 席位降级: <slug或具名席位> <理由>，证据: <真路径>」
     （一行只降一席，泛称降级不计数；围栏/注释/标题行内不计数），
     理由须正向谓词白名单全覆盖（分段每段被白名单词元完全覆盖且
     至少含一真谓词：未上岗试用/未核实试用/候选试用/候选明标/
     未上岗明标/未核实明标/候选未上岗试用/候选未上岗明标；连接词
     额度0(%)/额度为0(%)/额度是0(%)/额度耗尽/无额度/没有额度/
     未重置/待重置/未恢复/真测不可用/通道不可用/但/了），
     证据具路径形态，合规明标 warn 放行。并非未上岗试用/已上岗
     试用/特殊情况需要用人等白名单外冒充、空话、标题冒充一律拦截。
     降级只覆盖真相源中已知席位的未核实/未上岗；真相源缺席/读不到/
     损坏/指纹不符/过期不降级，修真相源（seat_bindings.py generate
     程序重生成）后再派。残余明标：降级证据只验路径形态不验存在/真伪
     （归独审）；实际执行席与声明/注入定席一致性本闸门不判（归登记
     心跳与独审）；统筹席不在本项范围（只核施工+审查声明）。
 12. 罗盘指纹（2026-12-20 指南落地13，指南v3 §4.1）——派活前读承诺
     账本 top-level compass_baseline 基准（--ledger 或环境变量
     CONSOLE_LEDGER 可覆，默认 backend/data/commitments.json）并复算
     当前罗盘五件（AGENTS.md/SOUL.md/IDENTITY.md/USER.md/MEMORY.md，
     --compass-dir 或环境变量 CONSOLE_COMPASS_DIR 可覆，默认 ~），
     逐文件比对（compass_fingerprint.check_compass 共用实现，账本
     指纹含基准，手改/删基准检出）。基准由 Muse 登记、尚书入账本，
     更新须 Muse 确认；比对由本闸执行，任务书自报指纹不计数。
     缺基准/账本读不到或损坏/罗盘缺文件/指纹不符一律 fail-closed
     拦截点名（不符只列文件名不回显内容），无降级出口——罗盘不符
     不许降级放行，当场上报 Muse 核对。SOUL 曾被外部改动，硬闸。

违规自动记账（2026-12-18）：任一拦截发生时，默认往回执目录
（$CONSOLE_DATA_DIR/receipts，默认 backend/data/receipts）落一份
gate_violation 回执 JSON，由 backend/collector/score_ledger.py 自动记分
（派活闸门违规 -2，记在统筹名下），实现「把活分出去」的程序闭环。
--no-record 关闭落盘，--record-dir 覆写目录，--selftest 不落盘。

退出码：0 放行 / 1 拦截 / 2 用法或解析错误。
用法：scripts/gate-dispatch.py <任务书.md> [--max-age-days N] [--today YYYY-MM-DD]
      [--roster 名册.json] [--seats-dir DIR] [--seat-bindings 真相源.json]
      [--ledger 账本.json] [--compass-dir DIR]
      [--record-dir DIR] [--no-record] [--selftest]
"""
import argparse
import json
import os
import posixpath
import re
import sys
import tempfile
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from seat_payload import (  # noqa: E402  载荷口径唯一实现，与注入程序共用
    FIXED_SECTIONS, build_payload, expected_source, fingerprint,
    instruction_problems, memory_is_placeholder, normalize,
    parse_date_strict, today_local)
from seat_payload import SECTION_TITLE as INJECT_SECTION  # noqa: E402
from seat_bindings import bindings_fingerprint  # noqa: E402  真相源指纹唯一实现
from compass_fingerprint import check_compass  # noqa: E402  罗盘比对唯一实现

FOUR = ["目标", "原文输入", "边界禁区", "验收回执"]
PLACEHOLDER_RE = re.compile(r"<[^<>\n]*>|<!--[\s\S]*?-->")
EMPTY_CELL_RE = re.compile(r"^(?:—|-|未核|无|待核|n/?a|tbd|\?)$", re.I)
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
TRUNKS = {"main", "master", "develop", "trunk", "主干", "线上主干"}
# 内置角色不下场施工（AGENTS.md：外部 Agent 承担绝大部分实际施工）。
BUILTIN_NOT_BUILDERS = {"Muse", "muse", "太子", "中书", "中书省", "门下", "门下省", "尚书", "尚书省"}
ROUTE_RE = re.compile(r"^\s*(?:[-*]\s*)?施工路\s*(\d+)\s*[:：]\s*(.+?)\s*$", re.M)
FIELD_RE = re.compile(r"(工作区|分支|产出)\s*[:：]\s*(.+?)(?=\s+(?:工作区|分支|产出)\s*[:：]|$)")
BACKEND = Path(__file__).resolve().parent.parent / "backend"

# ---- 检查 9：常驻指令注入（载荷口径见 scripts/seat_payload.py）----
ALL_SLUGS = ["muse", "taizi", "zhongshu-1", "zhongshu-2", "menxia", "shangshu",
             "libu-li", "hubu", "libu-li2", "bingbu-1", "bingbu-2", "xingbu",
             "gongbu-1", "gongbu-2"]
# 席位中文名 -> slug 候选。双席部门写泛称（工部/兵部/中书）时任一席注入块
# 满足；写明一席/二席或档案名时必须对应该席。映射不到一律拦截不放行。
SEAT_NAME_TO_SLUGS = {
    "Muse": ["muse"], "muse": ["muse"], "太子": ["taizi"],
    "星辰": ["zhongshu-1"], "中书一席": ["zhongshu-1"], "中书省一席": ["zhongshu-1"],
    "大地": ["zhongshu-2"], "中书二席": ["zhongshu-2"], "中书省二席": ["zhongshu-2"],
    "中书": ["zhongshu-1", "zhongshu-2"], "中书省": ["zhongshu-1", "zhongshu-2"],
    "门下": ["menxia"], "门下省": ["menxia"], "Opus": ["menxia"],
    "尚书": ["shangshu"], "尚书省": ["shangshu"],
    "吏部": ["libu-li"], "礼部": ["libu-li2"], "户部": ["hubu"],
    "反重力": ["bingbu-1"], "兵部一席": ["bingbu-1"],
    "深求": ["bingbu-2"], "兵部二席": ["bingbu-2"],
    "兵部": ["bingbu-1", "bingbu-2"],
    "刑部": ["xingbu"], "Kimi": ["xingbu"],
    "审美把关": ["gongbu-1"], "工部一席": ["gongbu-1"],
    "Sonnet": ["gongbu-2"], "工部二席": ["gongbu-2"],
    "工部": ["gongbu-1", "gongbu-2"],
}


_fingerprint = fingerprint
_normalize = normalize
_memory_is_placeholder = memory_is_placeholder


def _instruction_problems(slug, text):
    return instruction_problems(slug, text, where="注入指令")


def parse_injection_blocks(text):
    """全部注入块 -> [{seat, sha256, date, meta, payload, pos}]（含节外块）。"""
    blocks = []
    pat = re.compile(
        r"<!-- seat-instruction:begin seat=(\S+) sha256=([0-9a-f]{64}) "
        r"date=(\S+) -->\n(.*?)<!-- seat-instruction:end seat=\1 -->", re.S)
    for m in pat.finditer(text):
        body = m.group(4)
        fence = re.search(r"```markdown\n(.*?)\n```", body, re.S)
        # 机器字段只认围栏前块头：载荷（INSTRUCTION/BOT/MEMORY 原文）
        # 里同形「- 来源：…」等行是席位记忆内容（如学习条目来源行），
        # 全文扫会让载荷行覆盖块头真值误拦好任务书（稳定收口7根因）。
        # 块头内同字段重复出现同样拦截（手改冒充），不取后值放行。
        header = body[:fence.start()] if fence else body
        meta, dup_fields = {}, []
        for field, value in re.findall(
                r"^- (seat|来源|sha256|注入日期|记忆状态|截断)"
                r"\s*[:：]\s*(.+)$", header, re.M):
            if field in meta:
                dup_fields.append(field)
            else:
                meta[field] = value
        blocks.append({"seat": m.group(1), "sha256": m.group(2),
                       "date": m.group(3), "meta": meta, "pos": m.start(),
                       "dup_fields": dup_fields,
                       "payload": (fence.group(1) + "\n") if fence else ""})
    return blocks


def _fence_intervals_and_headings(text):
    """围栏感知扫描：返回 (围栏内区间列表, [(行首偏移, 行尾偏移, 标题)])。

    标题只认围栏外的 ## 行（注入载荷在围栏内含 ## 节名，不算标题）；
    围栏内区间用于判注入块 begin 标记是否被引用在代码围栏里冒充。
    """
    intervals, headings = [], []
    in_fence, fence_start, pos = False, None, 0
    for ln in text.splitlines(keepends=True):
        stripped = ln.strip()
        if stripped.startswith("```"):
            if in_fence:
                intervals.append((fence_start, pos))
                in_fence = False
            else:
                in_fence, fence_start = True, pos + len(ln)
        elif not in_fence:
            m = re.match(r"^##\s+(.+?)\s*$", ln.rstrip("\n"))
            if m:
                headings.append((pos, pos + len(ln), m.group(1).strip()))
        pos += len(ln)
    if in_fence:  # 未闭合围栏：其后全算围栏内
        intervals.append((fence_start, len(text)))
    return intervals, headings


def injection_section_spans(text):
    """固定注入节的正文区间 [(start, end)]；标题须逐字精确匹配。"""
    _, headings = _fence_intervals_and_headings(text)
    spans = []
    for i, (hstart, hend, title) in enumerate(headings):
        if title != INJECT_SECTION:
            continue
        end = headings[i + 1][0] if i + 1 < len(headings) else len(text)
        spans.append((hend, end))
    return spans


def strip_injection_section(text):
    """去掉全部固定注入节再做其余检查，防载荷标题/名单行污染解析。"""
    spans = injection_section_spans(text)
    if not spans:
        return text
    _, headings = _fence_intervals_and_headings(text)
    cuts = []
    for (start, end) in spans:
        hstart = max(h[0] for h in headings if h[1] == start)
        cuts.append((hstart, end))
    out, prev = [], 0
    for a, b in sorted(cuts):
        out.append(text[prev:a])
        prev = b
    out.append(text[prev:])
    return "".join(out)


def check_injection(text, roster, seats_dir, errors, warns, today=None):
    """检查 9：每名施工与审查席位须有常驻指令注入块且指纹双向一致。

    绑核口径（刑部返工条件1/2）：一块只满足一名声明（泛称与具名并存
    须注两席、别名同席双声明合并为一名），已核计数按 distinct slug；
    块必须在固定注入节内且 begin 标记不在代码围栏内，节外/标题微改/
    多节一律拦截不计数；来源三段精确等值；注入日期真实、块头与字段
    一致、不得为未来。
    """
    today = today or today_local()
    declared = []
    for role in ("施工", "审查"):
        for name in roster[role]:
            if name not in declared:
                declared.append(name)
    spans = injection_section_spans(text)
    if len(spans) > 1:
        errors.append(f"常驻指令注入节出现 {len(spans)} 节：只许一节"
                      f"「## {INJECT_SECTION}」，重跑 seat-instruction.py 幂等替换")
    intervals, _ = _fence_intervals_and_headings(text)
    blocks = parse_injection_blocks(text)
    by_slug, bad_blocks = {}, set()
    for b in blocks:
        in_section = any(a <= b["pos"] < z for a, z in spans)
        in_fence = any(a <= b["pos"] < z for a, z in intervals)
        if not in_section or in_fence:
            errors.append(
                f"席位 {b['seat']} 注入块不在固定节「## {INJECT_SECTION}」内"
                f"{'（begin 标记在代码围栏内）' if in_fence else ''}："
                "节外块不计数，标题改名/附录/引用冒充一律拦截，"
                "重跑 seat-instruction.py 生成")
            continue
        if b["seat"] in by_slug:
            errors.append(f"常驻指令注入块重复：席位 {b['seat']} 有多块，"
                          "重跑 seat-instruction.py 幂等替换")
            bad_blocks.add(b["seat"])
        by_slug[b["seat"]] = b
        meta = b["meta"]
        if b.get("dup_fields"):
            errors.append(
                f"席位 {b['seat']} 注入块头机器字段重复："
                f"{'、'.join(b['dup_fields'])}（勿手改注入节，"
                "重跑 seat-instruction.py）")
            bad_blocks.add(b["seat"])
        for field in ("seat", "来源", "sha256", "注入日期", "记忆状态", "截断"):
            if field not in meta:
                errors.append(f"席位 {b['seat']} 注入块缺机器字段：{field}"
                              "（勿手改注入节，重跑 seat-instruction.py）")
                bad_blocks.add(b["seat"])
        if meta.get("seat") not in (None, b["seat"]):
            errors.append(f"席位 {b['seat']} 注入块 seat 字段对不上：{meta.get('seat')}")
            bad_blocks.add(b["seat"])
        if meta.get("sha256") not in (None, b["sha256"]):
            errors.append(f"席位 {b['seat']} 注入块 sha256 字段与块头不一致（手改）")
            bad_blocks.add(b["seat"])
        if f"### 席位注入：{b['seat']}" not in text[b["pos"]:b["pos"] + 400]:
            errors.append(f"席位 {b['seat']} 注入块缺「### 席位注入：{b['seat']}」标题行（手改）")
            bad_blocks.add(b["seat"])
        # 来源三段精确等值（evil/<slug>/…、缺段、多段全拦）
        want_src = expected_source(seats_dir, b["seat"])
        if meta.get("来源") is not None and meta["来源"].strip() != want_src:
            errors.append(f"席位 {b['seat']} 注入来源对不上：{meta['来源']}，"
                          f"应为 {want_src}（勿手改，重跑 seat-instruction.py）")
            bad_blocks.add(b["seat"])
        # 日期：真实 YYYY-MM-DD、块头与字段一致、不得为未来
        head_date = parse_date_strict(b["date"] or "")
        meta_date = parse_date_strict((meta.get("注入日期") or "").strip())
        if head_date is None:
            errors.append(f"席位 {b['seat']} 注入日期不是真实 YYYY-MM-DD：{b['date']!r}")
            bad_blocks.add(b["seat"])
        if "注入日期" in meta and meta_date is None:
            errors.append(f"席位 {b['seat']} 注入日期字段不是真实 YYYY-MM-DD："
                          f"{meta.get('注入日期')!r}")
            bad_blocks.add(b["seat"])
        if head_date and meta_date and head_date != meta_date:
            errors.append(f"席位 {b['seat']} 注入日期块头与字段不一致："
                          f"{b['date']} ≠ {meta.get('注入日期')}（手改）")
            bad_blocks.add(b["seat"])
        for d in {head_date, meta_date} - {None}:
            if d > today:
                errors.append(f"席位 {b['seat']} 注入日期在未来：{d}（今天 {today}），"
                              "未来日期不算已注入，重跑 seat-instruction.py")
                bad_blocks.add(b["seat"])
        if not b["payload"]:
            errors.append(f"席位 {b['seat']} 注入块没有载荷（只有占位/空块）")
            bad_blocks.add(b["seat"])
            continue
        if _fingerprint(b["payload"]) != b["sha256"]:
            bad_blocks.add(b["seat"])
            errors.append(f"席位 {b['seat']} 注入指纹失效：注入内容与 sha256 "
                          "不一致（手改或损坏），重跑 seat-instruction.py")
        if not b["payload"].startswith(f"seat: {b['seat']}\n"):
            errors.append(f"席位 {b['seat']} 注入载荷 seat 行对不上 slug")
            bad_blocks.add(b["seat"])
        m = re.search(r"--- INSTRUCTION\.md ---\n(.*?)\n--- BOT\.md ---",
                      b["payload"], re.S)
        if not m:
            errors.append(f"席位 {b['seat']} 注入载荷缺 INSTRUCTION.md 段")
            bad_blocks.add(b["seat"])
        else:
            probs = _instruction_problems(b["seat"], m.group(1))
            if probs:
                bad_blocks.add(b["seat"])
            errors.extend(probs)
        mem = b["payload"].split("--- MEMORY.md ---\n", 1)[-1]
        mem_core = mem.replace(
            "[记忆状态明标] 本席专业记忆未回填（占位），不得当作已有专业积累。", "")
        if _memory_is_placeholder(mem_core) and "[记忆状态明标]" not in mem:
            errors.append(f"席位 {b['seat']} 专业记忆是占位但注入块未明标未回填")
            bad_blocks.add(b["seat"])
        # 记忆状态/截断字段须与载荷内明标一致，手改字段冒充已回填拦截
        want_mem = "未回填（占位）" if "[记忆状态明标]" in mem else "已回填"
        if meta.get("记忆状态") not in (None, want_mem):
            errors.append(f"席位 {b['seat']} 记忆状态字段与载荷不一致："
                          f"{meta.get('记忆状态')} ≠ {want_mem}（手改）")
            bad_blocks.add(b["seat"])
        trunc_marked = "[截断明标]" in b["payload"]
        if meta.get("截断") is not None and (meta["截断"].strip() == "无") == trunc_marked:
            errors.append(f"席位 {b['seat']} 截断字段与载荷不一致："
                          f"{meta.get('截断')}（手改）")
            bad_blocks.add(b["seat"])
    # 一块只满足一名声明：声明名 -> 候选 slug 二分匹配（泛称自动让位具名，
    # 声明顺序不影响结果；同席别名双声明只能满足一名，须合并声明）。
    cands_map = {}
    for name in declared:
        cands = SEAT_NAME_TO_SLUGS.get(name) or ([name] if name in ALL_SLUGS else None)
        if cands is None:
            errors.append(f"席位「{name}」映射不到 slug：常驻指令注入无法核验，"
                          "改用 14 席正式席位名或 slug 声明，不放行")
        else:
            cands_map[name] = cands
    slug_owner = {}

    def try_assign(name, seen):
        for c in cands_map[name]:
            if c not in by_slug or c in seen:
                continue
            seen.add(c)
            if c not in slug_owner or try_assign(slug_owner[c], seen):
                slug_owner[c] = name
                return True
        return False

    for name in declared:
        if name in cands_map:
            try_assign(name, set())
    matched = {name: slug for slug, name in slug_owner.items()}
    ok_seats, placeholder_seats = [], []
    for name in declared:
        if name not in cands_map:
            continue
        hit = matched.get(name)
        if hit is None:
            cands = cands_map[name]
            errors.append(f"席位「{name}」（{'/'.join(cands)}）缺常驻指令注入块："
                          "一块只满足一名声明，泛称与具名并存须注两席、"
                          "同席别名双声明须合并；派活前跑 seat-instruction.py "
                          "注入该席 INSTRUCTION.md+BOT.md+MEMORY.md 再过闸")
            continue
        # 过期核验：指纹须与当前席位文件复算一致
        d = Path(seats_dir) / hit
        missing = [n for n in ("INSTRUCTION.md", "BOT.md", "MEMORY.md")
                   if not (d / n).is_file()]
        if missing:
            errors.append(f"席位「{name}」（{hit}）席位文件缺失："
                          f"{d}/{'、'.join(missing)}，无法核验注入是否过期")
            continue
        payload, mem_state, _ = build_payload(
            hit, *[(d / n).read_text(encoding="utf-8")
                   for n in ("INSTRUCTION.md", "BOT.md", "MEMORY.md")])
        if _fingerprint(payload) != by_slug[hit]["sha256"]:
            errors.append(f"席位「{name}」（{hit}）常驻指令注入已过期：指纹与"
                          "当前席位文件不一致，重跑 seat-instruction.py 再派活")
            continue
        if hit not in bad_blocks and hit not in ok_seats:
            ok_seats.append(hit)
        if mem_state.startswith("未回填") and hit not in placeholder_seats:
            placeholder_seats.append(hit)
    if ok_seats:
        warns.append(f"常驻指令注入已核 {len(set(ok_seats))} 席"
                     f"（{'、'.join(ok_seats)}）指纹与席位文件一致。")
    if placeholder_seats:
        warns.append(f"席位 {'、'.join(placeholder_seats)} 专业记忆未回填（占位），"
                     "注入已明标；不得当作已有专业积累。")


def sections(text):
    """返回 [(标题, 正文)]，正文不含标题行本身。围栏内的 # 行不算标题
    （常驻指令注入载荷在围栏内含 ## 节名）。"""
    heads, in_fence, pos = [], False, 0
    for ln in text.splitlines(keepends=True):
        if ln.strip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence:
            m = re.match(r"^(#{1,6})\s+(.+?)\s*$", ln.rstrip("\n"))
            if m:
                heads.append((pos, pos + len(ln), m.group(2).strip()))
        pos += len(ln)
    out = []
    for i, (start, end, title) in enumerate(heads):
        nxt = heads[i + 1][0] if i + 1 < len(heads) else len(text)
        out.append((title, text[end:nxt]))
    return out


def filled(body):
    """剥掉占位符与注释后是否仍有实际内容。"""
    stripped = PLACEHOLDER_RE.sub("", body)
    lines = [ln for ln in stripped.splitlines()
             if ln.strip() and not re.match(r"^[#|\-—=\s]*$", ln)]
    return len(lines) >= 1, lines


def parse_seat_rows(body):
    """解析席位通道行；返回 [(席位名, {键:值})]。支持行式 `- 席位 | 键: 值`
    与 markdown 表（首行为列名）。"""
    rows = []
    table_header = None
    for ln in body.splitlines():
        s = ln.strip()
        if not s or set(s) <= set("|-: "):
            continue
        if not s.startswith(("-", "*", "|")):
            continue
        cells = [c.strip() for c in s.lstrip("-* ").split("|") if c.strip()]
        if not cells:
            continue
        if s.startswith("|") and table_header is None:
            table_header = cells  # 表头行：按列名取值
            continue
        kv = {}
        if table_header and s.startswith("|"):
            for i, c in enumerate(cells):
                if i < len(table_header) and c:
                    kv[table_header[i]] = c
        else:
            for i, c in enumerate(cells):
                if ":" in c or "：" in c:
                    k, v = re.split(r"[:：]", c, maxsplit=1)
                    kv[k.strip()] = v.strip()
                elif i == 0:
                    kv["席位"] = c
        name = kv.pop("席位", None) or kv.pop("seat", None) or cells[0]
        rows.append((name, kv))
    return rows


def check_seats(body, today, max_age, errors, warns):
    rows = parse_seat_rows(body)

    if not rows:
        errors.append("席位通道节没有任何席位行（- 席位 | 通道: … 或表格）")
        return
    for name, kv in rows:
        for field in ("通道", "额度已核", "剩余", "重置"):
            val = next((v for k, v in kv.items() if field in k), None)
            if val is None:
                errors.append(f"席位「{name}」缺字段：{field}")
                continue
            if EMPTY_CELL_RE.match(val):
                errors.append(f"席位「{name}」字段 {field} 为空/未核：{val!r}")
                continue
            if field == "额度已核":
                m = DATE_RE.search(val)
                if not m:
                    errors.append(f"席位「{name}」额度已核不是日期：{val!r}")
                else:
                    checked = date.fromisoformat(m.group(0))
                    age = (today - checked).days
                    if age < 0:
                        errors.append(f"席位「{name}」额度核对日在未来：{checked}")
                    elif age > max_age:
                        errors.append(f"席位「{name}」额度核对已过期："
                                      f"{checked} 距今 {age} 天 > {max_age} 天（额度每日刷新，须重核）")
    if rows:
        warns.append(f"席位 {len(rows)} 行已核格式；「通道能真回复」属真测事实，台账外本闸门不判。")


def split_tokens(raw):
    """`工部@MiniMax M4, 兵部@GPT-6.3` → [("工部","MiniMax M4"), …]。"""
    out = []
    for tok in re.split(r"[,，、;；]+|\s{2,}", raw):
        tok = tok.strip(" 。|")
        if not tok or PLACEHOLDER_RE.fullmatch(tok):
            continue
        if "@" in tok:
            seat, model = tok.split("@", 1)
            out.append((seat.strip(" 。|"), model.strip(" 。|")))
        else:
            out.append((re.split(r"[@（(]", tok)[0].strip(), ""))
    return out


def parse_roster(text):
    """返回 {施工:[名], 审查:[名], 统筹:[名]}，名字取 @ 前席位段。
    施工路 N 的席位一并计入施工名单（旧审查独立检查不变）。"""
    roster = {"施工": [], "审查": [], "统筹": []}
    for m in re.finditer(r"^\s*(?:[-*]\s*)?(施工|审查|统筹)\s*[:：]\s*(.+)$", text, re.M):
        role, raw = m.group(1), m.group(2)
        for seat, _ in split_tokens(raw):
            if seat:
                roster[role].append(seat)
    for m in ROUTE_RE.finditer(text):
        for seat, _ in split_tokens(m.group(2).split("|")[0]):
            if seat:
                roster["施工"].append(seat)
    return roster


def parse_routes(text):
    """施工路声明 → [{"n","tokens":[(席位,模型)],"工作区","分支","产出"}]。"""
    routes = []
    for m in ROUTE_RE.finditer(text):
        n, rest = int(m.group(1)), m.group(2)
        head, _, tail = rest.partition("|")
        fields = {}
        for seg in tail.split("|"):
            for k, v in FIELD_RE.findall(seg):
                fields[k] = v.strip(" 。|")
        routes.append({"n": n, "tokens": split_tokens(head), "fields": fields})
    return routes


def load_agent_roster(path):
    """外部 Agent 名册 JSON → {name: {kind, models, family}}；读不到返回 None。"""
    if not path or not Path(path).is_file():
        return None
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    agents = {}
    for a in doc.get("agents", []):
        name = str(a.get("name", "")).strip()
        if not name:
            continue
        models, family = [], {}
        for m in a.get("models", []):
            if isinstance(m, dict):
                models.append(str(m.get("model", "")))
                if m.get("family"):
                    family[str(m.get("model", ""))] = str(m.get("family"))
            else:
                models.append(str(m))
        agents[name] = {"kind": str(a.get("kind", "")), "models": models, "family": family}
    return agents or None


def check_routes(level, routes, errors, warns):
    """检查 5+6：施工路非主干独占、每路模型数达级别门槛。"""
    if level not in ("L1", "L2"):
        if routes:
            warns.append("L0 出现施工路声明：L0 单人不称集群，请核对级别是否写低（不拦）。")
        return
    if not routes:
        errors.append("施工未分路：L1/L2 必须按「- 施工路N: 席位@模型, … | 工作区: … 分支: … 产出: …」"
                      "逐路声明；扁平 施工: 列单证明不了分路并行，活必须分出去")
        return
    if len(routes) < 2:
        errors.append(f"施工路仅 {len(routes)} 路：L1/L2 门槛至少 2 路并行")
    seen_branch, seen_ws, seen_out = {}, {}, {}
    for r in routes:
        tag = f"施工路{r['n']}"
        models = [m for _, m in r["tokens"] if m]
        if len(models) < len(r["tokens"]):
            errors.append(f"{tag} 有令牌未写 @模型 —— 门槛核验必须 席位@模型")
        uniq = sorted(set(models))
        if len(uniq) < 2:
            errors.append(f"{tag} 只有 {len(uniq)} 个不同模型（{uniq or '无'}）——"
                          "门槛：每路至少 2 个不同模型，同模型双开不凑数")
        ws = r["fields"].get("工作区", "")
        br = r["fields"].get("分支", "")
        out = r["fields"].get("产出", "")
        if not ws and not br:
            errors.append(f"{tag} 未声明工作区/分支 —— 未隔离即视为占主干施工，必须独立 worktree/分支")
        for label, val in (("分支", br), ("工作区", ws)):
            if val and val.strip().lower() in TRUNKS:
                errors.append(f"{tag} {label}「{val}」是主干 —— 施工路非主干独占：主干只由集成者合入")
        if br:
            if br.lower() in seen_branch:
                errors.append(f"{tag} 与施工路{seen_branch[br.lower()]} 共用分支「{br}」—— 分路隔离是假的")
            seen_branch[br.lower()] = r["n"]
        if ws:
            if ws in seen_ws:
                errors.append(f"{tag} 与施工路{seen_ws[ws]} 共用工作区「{ws}」—— 一路一独立会话/产出")
            seen_ws[ws] = r["n"]
        if not out:
            errors.append(f"{tag} 未声明产出路径 —— 一路一产出，验收回执必须指得到文件")
        elif out in seen_out:
            errors.append(f"{tag} 产出「{out}」与施工路{seen_out[out]} 相同 —— 产出必须独立")
        else:
            seen_out[out] = r["n"]


def check_external(level, routes, roster, agents, errors, warns):
    """检查 7：外部 Agent 承担施工（内置禁区 + 名册登记）。"""
    if routes:
        builders = [(s, m, r["n"]) for r in routes for s, m in r["tokens"]]
    else:  # L0 或旧格式：退回扁平施工名单，仍按内置禁区拦
        builders = [(s, "", 0) for s in roster["施工"]]
    names = sorted({s for s, _, _ in builders})
    if not names:
        return
    builtin = [s for s in names if s in BUILTIN_NOT_BUILDERS]
    if builtin:
        errors.append(f"内置角色承担施工：{'、'.join(builtin)} —— 施工必须由外部 Agent 承担"
                      "（统筹/审查线不下场）")
    if agents is None:
        warns.append("外部Agent名册未接通（backend/data/agent-roster.json 或 --roster）："
                     "只按内置禁区拦，席位外部登记核验标未接通，不算通过")
        return
    for s in names:
        a = agents.get(s)
        if a is None:
            errors.append(f"施工席位「{s}」未登记在外部Agent名册 —— 不许用没登记的人头派活")
        elif a["kind"] != "external":
            errors.append(f"施工席位「{s}」名册 kind={a['kind'] or '未标'} ≠ external —— "
                          "Muse 原生子代理/程序不计入施工席位")
    for s, m, n in builders:
        a = agents.get(s)
        if a and m and a["models"] and m not in a["models"]:
            warns.append(f"施工席位「{s}」@「{m}」不在名册绑定模型里（路{n}）——"
                         "可能是额度自动换绑，派活前核实/更新名册，本闸门不拦")
    # 家族门槛只在名册给全家族映射时机械判。
    tokens = [(s, m) for s, m, _ in builders if m]

    def route_fams(pairs):
        out = set()
        for s, m in pairs:
            f = agents.get(s, {}).get("family", {}).get(m)
            if not f:
                return None
            out.add(f)
        return out
    if tokens:
        if route_fams(tokens) is None:
            warns.append("名册家族映射不全，家族门槛转人工核验（门下）。")
        elif level == "L1":
            for r in routes:
                f = route_fams([(s, m) for s, m in r["tokens"] if m])
                if f is not None and len(f) < 2:
                    errors.append(f"施工路{r['n']} 模型家族 {len(f)} 个 < 2（名册家族口径）—— L1 每路至少 2 家族")
        elif level == "L2":
            f = route_fams(tokens)
            if f is not None and len(f) < 3:
                errors.append(f"全任务施工模型家族 {len(f)} 个 < 3（名册家族口径）—— L2 门槛全任务至少 3 家族")
    else:
        warns.append("施工令牌未写模型或名册缺失，家族门槛转人工核验（门下）。")
    inst = len(roster["施工"]) + len(roster["审查"])
    if level == "L2" and inst < 6:
        errors.append(f"L2 全任务施工+审查 {inst} 实例 < 6 —— 门槛：全任务至少 6 实例")


def record_violation(path, level, roster, errors, record_dir):
    """拦截即落 gate_violation 回执，供 score_ledger.py 自动记分（-2 记统筹）。"""
    owner = (roster.get("统筹") or ["尚书"])[0]
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", path.stem)[:40] or "task"
    doc = {
        "schema": "console-receipt/v1", "kind": "gate_violation",
        "gate": "gate-dispatch", "task_id": path.name, "level": level,
        "who": owner, "seat": owner, "builders": sorted(set(roster["施工"])),
        "reviewers": sorted(set(roster["审查"])), "errors": errors,
        "points_basis": "派活闸门拦截：任务书违规退回，不得开跑",
        "at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime()),
    }
    d = Path(record_dir)
    d.mkdir(parents=True, exist_ok=True)
    out = d / f"gate-violation-{time.strftime('%Y%m%d-%H%M%S')}-{slug}.json"
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, out)
    return out


_MD_TITLE_RE = re.compile(
    r"^MiniMax\+DeepSeek\s+大量真派(?:\s*[（(][^（）()]*[）)])?\s*$")
_MD_PLACEHOLDER_WORDS = re.compile(
    r"待定|待填|占位|编码或审查任务|落盘路径|todo|tbd|placeholder|example|sample",
    re.I)


def _md_is_placeholder(value):
    """占位判定（复用 PLACEHOLDER 口径）：<…>、待定、TODO、模板字面。"""
    return bool(PLACEHOLDER_RE.search(value)
                or _MD_PLACEHOLDER_WORDS.search(value))


def _md_path_like(value):
    """路径形态底线：至少含 / 或文件扩展名，且非纯扩展名/纯符号。

    产出 x、待定、TODO、证据: .md、证据: / 均不成立；out/a.md、
    out/产物、产物.md 成立。文件存在性归独审（残余明标）。
    """
    v = value.strip().strip("`\"'，。；;、)）]】")
    if not v or _md_is_placeholder(v) or "<" in v or ">" in v:
        return False
    if not re.search(r"[\w\u4e00-\u9fff]", v):
        return False
    base = v.rsplit("/", 1)[-1]
    stem = base.rsplit(".", 1)[0] if "." in base else base
    if not stem or not re.search(r"[\w\u4e00-\u9fff]", stem):
        return False  # 纯扩展名（.md、out/.md）或空 basename（/、out/）
    return "/" in v or bool(re.search(r"\.[A-Za-z0-9]{1,10}$", v))


def _md_value_token(rest):
    """产出/证据值取首个令牌（到空白或 | 或中文分句符为止）。"""
    m = re.match(r"\s*([^\s|，。；;]+)", rest)
    return m.group(1) if m else ""


def _md_strip_fences_comments(body):
    """剥围栏块与 HTML 注释后再计数（与 sections 围栏口径一致）。

    围栏/注释内的路行与降级行不计数；未闭合围栏/注释其后全剥。
    围栏记标记种类与长度（返工2 残洞1、返工3 残洞1）：开围栏记
    (标记字符, 长度)，闭合须同种、长度 ≥ 开围栏、且闭合行除标记
    外仅空白（Markdown 语义，闭合行不得带 info string）。异种标记
    （``` 内 ~~~ 或反之）、短于开围栏（```` 内 ```、~~~~ 内 ~~~）、
    带 info string（``` 内 ```python）均不闭合、按围栏内内容一并
    剥除，防混围栏/短围栏/伪闭合把围栏内路行放出来计数；长于开
    围栏的同种纯标记行（如 ``` 开 ```` 关、尾随空白）正常闭合。
    """
    out, fence = [], None  # fence = (标记字符, 开围栏长度)
    for ln in body.splitlines():
        s = ln.strip()
        m = re.match(r"(`{3,}|~{3,})", s)
        if fence is None:
            if m:
                fence = (m.group(1)[0], len(m.group(1)))
                continue
            out.append(ln)
        elif (m and m.group(1)[0] == fence[0]
              and len(m.group(1)) >= fence[1]
              and not s[len(m.group(1)):].strip()):
            fence = None
        # 围栏内（含异种/短标记/带 info string 行）一律剥除
    text = "\n".join(out)
    text = re.sub(r"<!--[\s\S]*?-->", "", text)
    text = re.sub(r"<!--[\s\S]*$", "", text)  # 未闭合注释
    return text.splitlines()


def _md_norm_path(value):
    """产出路径规范化后入去重集合（返工2 残洞2）。

    合并连续 /（含行首 //）后 posixpath.normpath：去 ./ 前缀、
    消内部 ./ 与可消的 .. 段，out/m1.md 与 ./out/m1.md、out//m1.md、
    out/sub/../m1.md 判同一文件；../out/m1.md 与 out/m1.md、/out/m1.md
    与 out/m1.md 规范化后仍不同，真不同路径不误伤。
    """
    v = value.strip("`\"'，。；;、)）]】")
    return posixpath.normpath(re.sub(r"/+", "/", v))


def _md_count_routes(lines, channel):
    """计一路数：任务非空非占位、产出具路径形态；路号与产出双去重。

    同路号重复只算一路、同通道同产出（规范化后）只算一路——按
    路号↔产出二分最大匹配计数（同号多产出/同产出多号都不凑数）。
    """
    edges = {}  # 路号 -> {产出路径}
    for ln in lines:
        m = re.match(rf"^\s*(?:[-*]\s*)?{channel}路(\d+)\s*[:：](.*)$", ln)
        if not m:
            continue
        rest = m.group(2)
        om = re.search(r"产出\s*[:：](.*)$", rest)
        if not om:
            continue
        task = rest[:om.start()].strip(" |")
        out = _md_value_token(om.group(1))
        task_core = re.sub(r"[\s|，。；;、:：·\-—]", "", task)
        if len(task_core) < 2 or _md_is_placeholder(task):
            continue  # 空任务/模板占位任务不计数
        if not _md_path_like(out):
            continue  # 占位/假产出不计数
        edges.setdefault(int(m.group(1)), set()).add(_md_norm_path(out))
    owner = {}  # 产出 -> 路号

    def assign(num, seen):
        for out in edges[num]:
            if out in seen:
                continue
            seen.add(out)
            if out not in owner or assign(owner[out], seen):
                owner[out] = num
                return True
        return False

    return sum(1 for num in edges if assign(num, set()))


# 正向降级谓词白名单（机制2，2026-12-19 刑部终复核残余改进）：
# 不再靠否定词表/邻近否定判定。理由（通道名后、证据: 前）去空白后
# 按标点分段，每段须被白名单词元完全覆盖、且至少含一个真谓词才
# 成立；段内任一未覆盖残余字即该段不成立。于是额度依然/依旧/仍旧/
# 照样充足、额度毫无问题/完全够用/还剩很多、429并不存在/根本没
# 发生/压根不存在/一次都没发生/从来没有发生过、不见429踪影、并非
# 真测不可用、429未发生、额度未耗尽等同义变体无须逐词入表即全
# 拦截（残余字留渣）；真降级靠正向锚定结构放行（见 selftest）。
# 不保留否定守卫：否定形态本身不在白名单内，覆盖不全自然拦截。
# 机制2返工（刑部首审封驳两洞）：①段内保留上一词元身份——429 否定
# 连接词（没有出现429/没有429/未出现429/没出现429/未发生429/无429）
# 紧跟裸「报错」时否定覆盖报错（没有429报错=无报错），该段不成立；
# 中间有「但」（没有429但报错）、报错单独成段、429报错/真测报错
# （词元整体非裸报错）不受影响；「了」透明（没有429了报错同拦，
# DeepSeek返工审查采纳，改写没有429但报错）。②数字间 . / 不分段：
# 429.5/0.429/1/429/额度还剩0.5% 不再切出谓词段冒充，真测不可用/429
# 等非数字间分段不受影响。
# 机制3残余硬化（2026-12-19，统筹定范围）：①误拦修复——否定+裸报错
# 毒化前缀后紧跟「但」（了透明）时，但后子段独立判定（须完全覆盖
# 且含真谓词）：没有429报错但真测不可用/无429报错但额度耗尽放行；
# 没有429报错但额度充足/但没有429报错仍拦截。不按「但」全拆段：
# 真测不可用但额度充足现行拦截口径保持（selftest 守）。②逗号小数
# 冒充——数字间中文/英文逗号不分段（与 ./ 同口径）：额度还剩0，5%/
# 429，5/额度为0，5 留渣拦截；不是没额度，是429/429，额度耗尽等
# 非数字间逗号分段不受影响。其余残余（插入实义连接词、标点隔开、
# 额度充足+真测不可用矛盾分段）语义成立，明确不修（见证据件）。
_MD_PREDICATE_RES = [re.compile(p) for p in (
    r"真测不可用|真测失败|通道不可用|真测报错|连接超时|请求超时|报错|不可用",
    r"(?:是|返回了?|出现了?|发生了?|触发了?|收到|遇到了?)?429"
    r"(?:事件|硬停|限流中|限流|错误|报错)?",
    r"(?:周|月|日)?额度(?:已)?(?:耗尽|用尽|用完)",
    r"(?:无|没有|没)(?:可用)?额度",
    r"(?:周|月|日)?额度(?:为|是)?0%?",
    r"(?:周|月|日)?额度(?:还)?(?:剩|剩余)0%?",
    r"额度(?:不足|不够用|不够|没了|没有了)",
)]
_MD_CONNECTIVE_RES = [re.compile(p) for p in (
    r"并非额度问题|不是额度问题|并非额度|不是没额度|不是没有额度|不是无额度",
    r"没有出现429|没有429|未出现429|没出现429|未发生429|无429",
    r"未重置|待重置|未恢复|硬停|但|了",
)]
_MD_NEG429_CONNECTIVES = frozenset((
    "没有出现429", "没有429", "未出现429", "没出现429", "未发生429", "无429"))
# 分段符：. / 与中英文逗号位于两数字之间时不分段（429.5/0.429/1/429/
# 额度还剩0，5%/429，5 不切出谓词段；四符同类成串判定，
# [./，,]+(?![\d./，,]) 防 429，，5/429.，5 回溯切出裸 429 段）
_MD_SEGMENT_SPLIT_RE = re.compile(
    r"[。；;：:、|（）()【】\[\]「」]+|(?<!\d)[./，,]+|[./，,]+(?![\d./，,])")


def _md_segment_ok(seg):
    """单段白名单判定：词元完全覆盖且含真谓词才成立。

    429 否定连接词紧跟裸「报错」（「了」透明）为毒化：毒化前缀后
    紧跟「但」（报错后「了」透明）时但后子段独立递归判定（机制3
    误拦修复，没有429报错但真测不可用放行）；无「但」或但后子段
    不成立（但额度充足/但没有429报错）该段不成立。不按「但」全
    拆段，真测不可用但额度充足仍不成立。
    """
    i, has_pred, prev = 0, False, None
    while i < len(seg):
        hit = None
        for is_pred, res in ((True, _MD_PREDICATE_RES),
                             (False, _MD_CONNECTIVE_RES)):
            for rx in res:
                m = rx.match(seg, i)
                if m and (hit is None or m.end() > hit[0]):
                    hit = (m.end(), is_pred, seg[i:m.end()])
        if hit is None:
            return False  # 未覆盖残余字，该段不成立
        if hit[2] == "报错" and prev in _MD_NEG429_CONNECTIVES:
            # 否定覆盖裸报错（没有429报错=无报错）：仅毒化前缀后紧跟
            # 「但」时重置，但后独立谓词成立才放行，不连带误拦
            m = re.match(r"了*但", seg[hit[0]:])
            return bool(m) and _md_segment_ok(seg[hit[0] + m.end():])
        has_pred = has_pred or hit[1]
        if hit[2] != "了":
            prev = hit[2]
        i = hit[0]
    return has_pred


def _md_degrade_whitelist(reason):
    """降级理由正向谓词白名单判定（机制2，机制3残余硬化）。

    任一段被白名单词元（真谓词+非计数连接词）完全覆盖且含真谓词
    即成立；连接词单独成段（如无429、未重置、并非额度问题）不
    成立。段内保留上一词元身份：429 否定连接词紧跟裸「报错」
    （中间无「但」，「了」透明）时该段不成立（没有429报错=无报错，
    不冒充降级）；没有429但报错/报错单独成段/429报错/真测报错
    不受影响。机制3：毒化前缀后紧跟「但」时但后子段独立判定
    （没有429报错但真测不可用放行、但额度充足/但没有429报错
    拦截，真测不可用但额度充足口径不变）；数字间 . / 与中英文
    逗号不分段（429.5/额度还剩0.5%/额度还剩0，5%/429，5 留渣
    拦截，不是没额度，是429/429，额度耗尽不误伤）。
    证据路径不参与判定（调用方只传证据: 前的理由），证据文件名
    含 429/额度耗尽字样不能冒充降级理由。
    """
    text = re.sub(r"\s+", "", reason)
    return any(_md_segment_ok(seg)
               for seg in _MD_SEGMENT_SPLIT_RE.split(text) if seg)


def _md_degraded(lines, channel):
    """明标降级判定：降级行锚定、正向谓词白名单、证据形态、一行一通道。"""
    for ln in lines:
        m = re.match(r"^\s*(?:[-*]\s*)?降级\s*[:：]\s*(MiniMax|DeepSeek)"
                     r"(?![A-Za-z])(.*)$", ln)
        if not m or m.group(1) != channel:
            continue  # 通道名须为降级: 后第一个通道词，一行只降一通道
        em = re.search(r"证据\s*[:：](.*)$", m.group(2))
        if not em:
            continue
        if not _md_degrade_whitelist(m.group(2)[:em.start()]):
            continue  # 理由无正向谓词白名单段（冒充/否定句）不认
        if _md_path_like(_md_value_token(em.group(1))):
            return True
    return False


def check_minimax_deepseek(secs, errors, warns):
    """检查 10：MiniMax+DeepSeek 大量真派节（2026-12-19 绽定）。

    标题锚定（附录/缺通道名不冒充）；计数前剥围栏与 HTML 注释
    （围栏记种类与长度，闭合须同种长度 ≥ 开围栏且闭合行仅空白），
    表格/围栏/注释内不计数；占位/空任务/假产出不计数，路号与同
    通道产出（路径规范化后）双去重；降级行锚定、理由正向谓词
    白名单判定（机制2：分段完全覆盖、429 否定连接词紧跟裸报错
    该段不成立；机制3：毒化前缀后紧跟但时但后子段独立判定、
    数字间 . / 与中英文逗号不分段）、证据具路径形态、一行一通道。
    证据文件存在性与产物真实性归独审（残余明标）。
    """
    hit = [b for t, b in secs if _MD_TITLE_RE.match(t.strip())]
    if not hit:
        errors.append("缺 ## MiniMax+DeepSeek 大量真派 节：每批 MiniMax 与 "
                      "DeepSeek 各至少 2 路真派（编码/审查都可计、须真产物），"
                      "订阅不许闲置、只核额度不派活；标题须精确锚定"
                      "（附录说明/缺通道名不算必填节），通道真测不可用须"
                      "在节内明标降级附证据")
        return
    if len(hit) > 1:
        errors.append(f"MiniMax+DeepSeek 大量真派节出现 {len(hit)} 节：只许一节，"
                      "重复节拼路数不计数")
        return
    lines = _md_strip_fences_comments(hit[0])
    for channel in ("MiniMax", "DeepSeek"):
        n = _md_count_routes(lines, channel)
        if n >= 2:
            warns.append(f"{channel} 大量真派已声明 {n} 路（路号与产出双去重、"
                         "任务与产出非占位）；model/usage/落盘/测试证据四样"
                         "归回执与独审核。")
            continue
        if _md_degraded(lines, channel):
            warns.append(f"{channel} 真派仅 {n} 路 <2，已明标降级"
                         "（真测不可用+证据路径），warn 放行；降级证据真实性"
                         "归独审，本闸门不判。")
        else:
            errors.append(f"{channel} 大量真派仅 {n} 路 <2 且无明标降级："
                          f"节内逐行声明 {channel}路N（真任务 | 产出: 真路径，"
                          "占位/空任务/假产出/同产出/围栏注释表格内不计数）"
                          "补满 2 路，或逐通道写明标降级行（- 降级: "
                          f"{channel} 真测不可用/429事件/额度耗尽/无额度/额度为0，证据: 真路径）；"
                          "订阅不闲置，只核额度不派活拦截")


# ---- 检查 11：席位核验（指南落地10）----
# 降级理由正向谓词白名单（参考检查 10 机制2，但更严：分段每段须被
# 白名单词元完全覆盖、且至少一段含真谓词——连接词单独成段可、残余
# 字一段即全不成立。并非未上岗试用/已上岗试用/未上岗试用但额度充足/
# 特殊情况需要用人均留残余字拦截，不靠否定词表逐词堵。）
_SV_PREDICATE_RE = re.compile(
    r"候选未上岗试用|候选未上岗明标|未上岗试用|未核实试用|候选试用|"
    r"候选明标|未上岗明标|未核实明标")
_SV_CONNECTIVE_RE = re.compile(
    r"额度为0%?|额度是0%?|额度0%?|额度耗尽|没有额度|无额度|"
    r"未重置|待重置|未恢复|真测不可用|通道不可用|但|了")


def _sv_degrade_reason_ok(reason):
    text = re.sub(r"\s+", "", reason)
    segs = [s for s in _MD_SEGMENT_SPLIT_RE.split(text) if s]
    if not segs:
        return False
    has_pred = False
    for seg in segs:
        i = 0
        while i < len(seg):
            hit = None
            for is_pred, rx in ((True, _SV_PREDICATE_RE),
                                (False, _SV_CONNECTIVE_RE)):
                m = rx.match(seg, i)
                if m and (hit is None or m.end() > hit[0]):
                    hit = (m.end(), is_pred)
            if hit is None:
                return False  # 未覆盖残余字：冒充/空话/否定句不认
            has_pred = has_pred or hit[1]
            i = hit[0]
    return has_pred


def _sv_degraded_slugs(text):
    """合规席位降级行 -> {slug}。锚定行首「席位降级:」，标题/围栏/
    注释内不计数（标题冒充：## 席位降级: … 行首 # 不匹配锚定）；
    席位须为 slug 或具名（单候选）且为降级: 后第一个令牌，一行只
    降一席（理由/证据前再出现另一席 slug/席位名不计数）；理由正向
    谓词白名单全覆盖、证据具路径形态才成立。"""
    out = set()
    seat_words = sorted(set(ALL_SLUGS) | set(SEAT_NAME_TO_SLUGS),
                        key=len, reverse=True)
    lines = _md_strip_fences_comments(text)
    for i, ln in enumerate(lines):
        # 缩进代码块（≥4 空格/Tab 起行）与 setext 下划线标题
        # （下行 ===/---）是 Markdown 冒充形态，不计数（免费池审查采纳）
        if re.match(r"^(?: {4,}|\t)", ln):
            continue
        if i + 1 < len(lines) and re.match(r"^\s*(?:=+|-{3,})\s*$",
                                           lines[i + 1]):
            continue
        m = re.match(r"^ {0,3}(?:[-*]\s*)?席位降级\s*[:：]\s*(\S+)\s+(.*)$", ln)
        if not m:
            continue
        token, rest = m.group(1), m.group(2)
        if token in ALL_SLUGS:
            slug = token
        elif len(SEAT_NAME_TO_SLUGS.get(token) or []) == 1:
            slug = SEAT_NAME_TO_SLUGS[token][0]
        else:
            continue  # 泛称/未知席降级不计数，须具名到席
        em = re.search(r"证据\s*[:：](.*)$", rest)
        if not em:
            continue
        reason = rest[:em.start()]
        if any(w != token and w in reason for w in seat_words):
            continue  # 一行只降一席，捎带他席不计数
        if not _sv_degrade_reason_ok(reason):
            continue
        if _md_path_like(_md_value_token(em.group(1))):
            out.add(slug)
    return out


# 时效口径与 execution_loop 预检对齐（指南落地10刑部审条件1）：
# QUOTA_MAX_AGE_SEC 同值 26 小时；未来容差 300 秒同其 age < -300。
_SV_MAX_AGE_SEC = 26 * 3600
_SV_FUTURE_TOLERANCE_SEC = 300


def _sv_parse_time(value):
    """ISO 时刻/日期 -> aware datetime；解析不了返回 None。
    与 execution_loop.parse_time 同口径：无时区按 +08、纯日期按
    当日 00:00+08、Z 按 UTC。非字符串一律 None（不 str() 冒充）。"""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    tz8 = timezone(timedelta(hours=8))
    try:
        if len(text) == 10:
            return datetime.fromisoformat(text).replace(tzinfo=tz8)
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=tz8)
    except ValueError:
        return None


def _sv_load_truth(bindings_path, now=None):
    """读真相源（只读）。返回 ({slug: seat}, 错误文案或 None)。
    缺失/损坏/schema 不对/seats 形状坏/重复 slug/指纹缺失或不符/
    generatedAt 缺失或不可解析或在未来或年龄 >26 小时，一律
    fail-closed 点名，不降级、不静默当空。"""
    p = Path(bindings_path).expanduser()
    if not p.is_file():
        return None, (f"席位绑定真相源读不到：{p} 不存在——检查 11 "
                      "fail-closed 拦截，先跑 seat_bindings.py generate "
                      "程序生成真相源再派活（降级不覆盖真相源缺失）")
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, (f"席位绑定真相源损坏：{p} 读不出 JSON"
                      f"（{type(e).__name__}）——fail-closed 拦截，"
                      "程序重生成真相源再派活（降级不覆盖损坏）")
    if not isinstance(doc, dict) or doc.get("schema") != "seat-bindings/v1" \
            or not isinstance(doc.get("seats"), list):
        return None, (f"席位绑定真相源损坏：{p} schema/seats 形状不对"
                      "（须 seat-bindings/v1 + seats 列表）——"
                      "fail-closed 拦截，程序重生成再派活")
    fp = doc.get("fingerprint")
    if not fp or fp != bindings_fingerprint(doc):
        return None, (f"席位绑定真相源指纹缺失/不符：{p} 疑手改——"
                      "fail-closed 拦截，程序重生成真相源再派活"
                      "（降级不覆盖指纹不符）")
    now = now or datetime.now(timezone.utc)
    generated = _sv_parse_time(doc.get("generatedAt"))
    if generated is None:
        return None, (f"席位绑定真相源 generatedAt 缺失/不可解析：{p} "
                      f"generatedAt={doc.get('generatedAt')!r}，绑定年龄"
                      "不可判定——fail-closed 拦截，程序重生成真相源"
                      "再派活（降级不覆盖时效问题）")
    age = (now - generated).total_seconds()
    if age < -_SV_FUTURE_TOLERANCE_SEC:
        return None, (f"席位绑定真相源 generatedAt 在未来：{p} "
                      f"generatedAt={doc.get('generatedAt')!r}，超前当前"
                      f" {-age / 3600:.1f} 小时（容差 "
                      f"{_SV_FUTURE_TOLERANCE_SEC} 秒）——fail-closed "
                      "拦截，程序重生成真相源再派活"
                      "（降级不覆盖时效问题）")
    if age > _SV_MAX_AGE_SEC:
        return None, (f"席位绑定真相源已过期：{p} generatedAt="
                      f"{doc.get('generatedAt')!r}，年龄 {age / 3600:.1f} "
                      f"小时（>{_SV_MAX_AGE_SEC // 3600} 小时，时效口径"
                      "与 execution_loop 预检一致），旧绑定不装现状——"
                      "fail-closed 拦截，程序重生成真相源再派活"
                      "（降级不覆盖过期）")
    by_slug = {}
    for s in doc["seats"]:
        if not isinstance(s, dict) or not s.get("slug"):
            return None, (f"席位绑定真相源损坏：{p} seats 有无 slug 条目"
                          "——fail-closed 拦截，程序重生成再派活")
        if s["slug"] in by_slug:
            return None, (f"席位绑定真相源损坏：{p} 席位 {s['slug']} 重复"
                          "——fail-closed 拦截，程序重生成再派活")
        by_slug[s["slug"]] = s
    return by_slug, None


def check_seat_verification(full_text, text, roster, bindings_path,
                            errors, warns, now=None):
    """检查 11：施工+审查声明逐席核真相源已核实且已上岗。

    泛称靠固定注入节注入块 slug 定席（二分匹配与检查 9 同口径）；
    具名无注入块仍按具名 slug 核（检查 9 另拦缺注入）。合规席位
    降级行覆盖已知席未核实/未上岗 warn 放行；缺席/真相源问题不降级。
    """
    declared = []
    for role in ("施工", "审查"):
        for name in roster[role]:
            if name not in declared:
                declared.append(name)
    if not declared:
        return  # 施工名单为空已由检查 4 拦截，本项无席可核
    now = now or datetime.now(timezone.utc)
    by_slug, err = _sv_load_truth(bindings_path, now=now)
    if err:
        errors.append(err)
        return
    # 固定注入节内、围栏外的注入块 slug（与检查 9 位置口径一致）
    spans = injection_section_spans(full_text)
    intervals, _ = _fence_intervals_and_headings(full_text)
    injected = []
    for b in parse_injection_blocks(full_text):
        if any(a <= b["pos"] < z for a, z in spans) \
                and not any(a <= b["pos"] < z for a, z in intervals) \
                and b["seat"] not in injected:
            injected.append(b["seat"])
    cands_map = {}
    for name in declared:
        cands = SEAT_NAME_TO_SLUGS.get(name) \
            or ([name] if name in ALL_SLUGS else None)
        if cands is None:
            errors.append(f"席位「{name}」映射不到 slug：席位核验无法核"
                          "真相源，改用 14 席正式席位名或 slug 声明，"
                          "fail-closed 不放行")
        else:
            cands_map[name] = cands
    slug_owner = {}

    def try_assign(name, seen):
        for c in cands_map[name]:
            if c not in injected or c in seen:
                continue
            seen.add(c)
            if c not in slug_owner or try_assign(slug_owner[c], seen):
                slug_owner[c] = name
                return True
        return False

    for name in declared:
        if name in cands_map:
            try_assign(name, set())
    matched = {name: slug for slug, name in slug_owner.items()}
    degraded = _sv_degraded_slugs(text)
    ok_seats, degraded_seats = [], []
    checked = set()
    for name in declared:
        if name not in cands_map:
            continue
        cands = cands_map[name]
        slugs = []
        if name in matched:
            slugs.append(matched[name])
            if len(cands) > 1:
                # 泛称注入候选两席都在包里：一好一坏无法确定派哪席，
                # 坏席一并核（降级可覆盖），不许拿好席顶坏席冒充
                slugs += [c for c in cands
                          if c in injected and c not in slugs]
        elif len(cands) == 1:
            slugs.append(cands[0])
        else:
            errors.append(
                f"席位「{name}」是双席泛称（{'/'.join(cands)}）且无注入块"
                "定席：席位核验无法确定派哪一席，fail-closed 拦截——"
                "具名声明一席/二席或 slug，并注入该席常驻指令再派活")
            continue
        for slug in slugs:
            if (name, slug) in checked:
                continue
            checked.add((name, slug))
            seat = by_slug.get(slug)
            if seat is None:
                errors.append(
                    f"席位「{name}」（{slug}）真相源缺席：seat-bindings.json "
                    "无此席记录，fail-closed 拦截（降级不覆盖缺席）——"
                    "程序重生成真相源核对席位再派活")
                continue
            verified_at = _sv_parse_time(seat.get("verifiedAt"))
            verified = seat.get("verificationStatus") == "已核实" \
                and seat.get("bindingVerified") is True \
                and verified_at is not None \
                and (verified_at - now).total_seconds() \
                <= _SV_FUTURE_TOLERANCE_SEC
            onboarded = seat.get("onboarded") is True
            if verified and onboarded:
                if slug not in ok_seats:
                    ok_seats.append(slug)
                continue
            state = (f"verificationStatus={seat.get('verificationStatus')!r}"
                     f"/bindingVerified={seat.get('bindingVerified')!r}"
                     f"/verifiedAt={seat.get('verifiedAt')!r}"
                     f"/onboarded={seat.get('onboarded')!r}"
                     f"/status={seat.get('status')!r}")
            if slug in degraded:
                if slug not in degraded_seats:
                    degraded_seats.append(slug)
                warns.append(
                    f"席位「{name}」（{slug}）未核实/未上岗（{state}），"
                    "已合规明标席位降级（正向谓词白名单+证据路径），"
                    "warn 放行；降级证据真实性归独审，本闸门不判。")
            else:
                errors.append(
                    f"席位「{name}」（{slug}）未核实/未上岗：真相源 {state}"
                    "——派未上岗席拦截。换已核实已上岗席，或逐席明标降级"
                    f"（- 席位降级: {slug} 未上岗试用，证据: 真路径；"
                    "理由须正向谓词白名单、证据须真路径形态）再派活")
    if ok_seats:
        warns.append(f"席位核验已核 {len(ok_seats)} 席"
                     f"（{'、'.join(ok_seats)}）真相源已核实且已上岗。")
    if degraded_seats:
        warns.append(f"席位降级放行 {len(degraded_seats)} 席"
                     f"（{'、'.join(degraded_seats)}），明标候选/试用，"
                     "不冒充已上岗。")


def check_compass_fingerprint(ledger_path, compass_dir, errors, warns):
    """检查 12：罗盘指纹对账本基准（指南落地13）。

    派发闸复算比对，任务书自报指纹不计数；缺基准/读不到/不符
    fail-closed 拦截点名，无降级出口（罗盘不符不许降级放行）。
    """
    ok, probs, baseline = check_compass(ledger_path, compass_dir)
    if ok:
        warns.append(
            f"罗盘指纹已核：基准版本 {baseline.get('version')} 与账本"
            "基准一致（派发闸复算逐文件比对，非任务书自报）。")
    else:
        errors.extend(f"罗盘指纹闸（检查12）：{p}" for p in probs)


def run_check(path: Path, max_age, today, agents=None, record_dir=None,
              seats_dir=None, seat_bindings_path=None,
              ledger_path=None, compass_dir=None):
    errors, warns = [], []
    full_text = path.read_text(encoding="utf-8")
    text = strip_injection_section(full_text)
    secs = sections(text)

    # 1. 四要素（按标题开头匹配，避免「任务书 — <一句话目标>」这类大标题串扰）
    for want in FOUR:
        hit = [(t, b) for t, b in secs if t.strip().startswith(want)]
        if not hit:
            errors.append(f"缺四要素章节：## {want}")
            continue
        ok, _ = filled("\n".join(b for _, b in hit))
        if not ok:
            errors.append(f"四要素章节「{want}」只有占位符/空内容，未填实")

    # 2. 级别 —— 必须写明唯一 L0/L1/L2（门下审查 D3：候选原样、待定、
    # 缺失、多候选并存都=未裁决即拦；不得静默按 L1 口径放行）。
    lm = re.search(r"级别\s*[:：]\s*(.+)", text)
    level = "L1"
    cands = set(re.findall(r"L([012])", lm.group(1))) if lm else set()
    if not lm:
        errors.append("级别未选定：任务书没有「级别：L0/L1/L2」行")
    elif len(cands) != 1:
        why = ("没有任何级别值（如「待定」按未裁决处理）" if not cands
               else "同时出现多个候选值（未裁决）")
        errors.append(f"级别未选定：级别行必须写明唯一 L0/L1/L2，{why}；"
                      "拿不准就升一级，不许留白放行")
    else:
        level = f"L{next(iter(cands))}"

    # 3. 席位通道额度
    seat_secs = [b for t, b in secs if t.strip().startswith("席位通道")]
    if not seat_secs:
        errors.append("缺 ## 席位通道 节：派活前每席通道额度必须已核并写日期")
    else:
        check_seats("\n".join(seat_secs), today, max_age, errors, warns)

    # 4. 审查独立
    roster = parse_roster(text)
    if not roster["施工"]:
        errors.append("施工名单为空（任务书必须写明施工席位）")
    if not roster["审查"]:
        if level in ("L1", "L2"):
            errors.append(f"{level} 任务缺独立审查名单（审查: 行）")
        else:
            warns.append("L0 单人无独立审查，回执须由门下抽验")
    overlap = set(roster["施工"]) & set(roster["审查"])
    if overlap:
        errors.append(f"审查人参与施工：{'、'.join(sorted(overlap))}")
    if level in ("L1", "L2"):
        ctrl = set(roster["统筹"]) & set(roster["审查"])
        if ctrl:
            errors.append(f"统筹兼任审查（L1/L2 审查须独立）：{'、'.join(sorted(ctrl))}")
    if level == "L2" and 0 < len(roster["审查"]) < 2:
        errors.append("L2 审查至少 2 人（现行集群门槛，不许凑数降级）")
    if roster["审查"]:
        warns.append("家族交叉门槛（审查至少 1 人与全部施工不同家族）由门下人工核验，本闸门不判。")

    # 5+6. 施工路非主干独占 + 每路模型数达门槛（2026-12-18 强化）
    routes = parse_routes(text)
    check_routes(level, routes, errors, warns)

    # 7. 外部 Agent 承担施工（2026-12-18 强化）
    check_external(level, routes, roster, agents, errors, warns)

    # 8. 每路登记行齐全（2026-12-19 干活零人急修，刑部条件2/5 返工）：
    # 没登记工程台就显示零人在干，登记命令必须写进任务书编成/登记节、
    # 开工第一步执行，不靠派活方记性。只在编成/登记节内计数（正文
    # 否定句提及登记命令不算）；id 占位形态/非法字符不计数并点名拦截
    # （抄模板不填 <路1id>、或照抄 AGENTS/README 模板字面真路id/
    # placeholder 等都过不了闸，L0 单路同拦）；多行续行与引号包 id 不误拦；
    # 审查人也要登记（审查路此前靠统筹补令才登记，漏登记静默）。
    reg_secs = [b for t, b in secs if "编成" in t or "登记" in t]
    # 多行续行拼回单行：行尾反斜杠、或以 -- 开头的参数续行。
    joined = []
    for ln in "\n".join(reg_secs).splitlines():
        s = ln.rstrip()
        if joined and (joined[-1].endswith("\\")
                       or (s.strip().startswith("--")
                           and "workers.py" in joined[-1])):
            joined[-1] = joined[-1].rstrip("\\").rstrip() + " " + s.strip()
        else:
            joined.append(s)
    reg_text = "\n".join(joined)
    raw_ids = re.findall(
        r"workers\.py\s+(?:register|run)\b[^\n]*?--id[=\s]+[\"'`]?([^\s\"'`]+)",
        reg_text)
    placeholder_re = re.compile(
        r"^(?:路\d*id|真.*id|.*占位.*|.*(?:placeholder|example|sample).*"
        r"|x{2,}|todo|tbd|your[-_].*|.*[-_]here)$", re.I)
    reg_ids, bad_ids = [], []
    for rid in raw_ids:
        if not re.fullmatch(r"[\w.\-]+", rid) or placeholder_re.match(rid):
            bad_ids.append(rid)  # 含 <> 等非法字符或占位词：不计数
        else:
            reg_ids.append(rid)
    if bad_ids:
        errors.append(f"登记 id 是占位符/非法字符：{'、'.join(bad_ids)}——"
                      "抄模板必须把 <路1id>/真路id/placeholder 等模板字面"
                      "换成真 id 再派活，占位不计数")
    need_routes = max(1, len(routes))
    need = need_routes + len(roster["审查"])
    if len(reg_ids) < need:
        errors.append(f"登记行不足：施工路 {need_routes} 路+审查 "
                      f"{len(roster['审查'])} 人共需 {need} 条，只在编成/登记节"
                      f"写了 {len(reg_ids)} 条 workers.py register/run 登记命令"
                      "——每路与审查人开工必须先登记（外部CLI用 run 包装/"
                      "已有进程 register --watch-pid/无句柄 "
                      "register+heartbeat），没登记工程台显示零人在干")
    elif len(set(reg_ids)) != len(reg_ids):
        errors.append(f"登记路 id 重复：{'、'.join(reg_ids)}——每路一个固定 id，"
                      "重 id 会互相覆盖心跳与收工")

    # 10. MiniMax+DeepSeek 大量真派（2026-12-19 绽定）
    check_minimax_deepseek(secs, errors, warns)

    # 9. 常驻指令注入齐全（2026-12-19 礼部施工）
    check_injection(full_text, roster,
                    seats_dir or (BACKEND.parent / "bots"), errors, warns,
                    today=today)

    # 11. 席位核验（2026-12-19 指南落地10）：施工+审查逐席读真相源
    check_seat_verification(
        full_text, text, roster,
        seat_bindings_path or os.environ.get(
            "CONSOLE_SEAT_BINDINGS",
            str(BACKEND / "data" / "seat-bindings.json")),
        errors, warns)

    # 12. 罗盘指纹（2026-12-20 指南落地13）：对账本基准复算比对
    check_compass_fingerprint(
        ledger_path or os.environ.get(
            "CONSOLE_LEDGER", str(BACKEND / "data" / "commitments.json")),
        compass_dir or os.environ.get(
            "CONSOLE_COMPASS_DIR", str(Path.home())),
        errors, warns)

    print(f"任务书 {path.name}（级别 {level}，施工路 {len(routes)} 路）")
    for e in errors:
        print(f"  ✗ {e}")
    for w in warns:
        print(f"  ⚠ {w}")
    if errors:
        conclusion = "拦截，退回补全"
    elif any("名册未接通" in w for w in warns):
        # 未接通项不算通过，结论行不得写达标（刑部条件6）
        conclusion = ("放行（外部名册未接通项除外）：四要素/额度已核/审查独立/"
                      "分路/常驻指令注入/席位核验/罗盘指纹已核；外部Agent登记核验未接通，不算通过")
    else:
        conclusion = "四要素/额度已核/审查独立/分路与外部Agent/MiniMax+DeepSeek大量真派/常驻指令注入/席位核验/罗盘指纹达标，放行"
    print("结论：", conclusion)
    if errors and record_dir:
        p = record_violation(path, level, roster, errors, record_dir)
        print(f"  ↳ 违规回执已落盘：{p}（score_ledger.py 将自动记分）")
    return 1 if errors else 0


# ---------------------------------------------------------------- 自测
GOOD = """# 任务书 — 三闸门程序
- 级别：L1

## 目标
交付 scripts/gate-*.py 三个闸门并真测，报告落盘工部施工.md。

## 原文输入
用户原话全文在：workspace 内 任务原话.md，执行者先回执确认收到全文。

## 边界禁区
- 只动 repo/scripts；backend 与页面不动；禁止 push 仓库。

## 席位通道
- 工部 | 通道: MiniMax M4 | 额度已核: {today} | 剩余: 78% | 重置: 白天/夜晚各一次
- 兵部 | 通道: GPT-6.3 | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期
- 礼部 | 通道: Gemini | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期
- 刑部 | 通道: Kimi K3.1 | 额度已核: {today} | 剩余: 待注册 | 重置: 订阅周期
- 户部 | 通道: GLM-5.3 | 额度已核: {today} | 剩余: 81% | 重置: 白天/夜晚各一次

## 编成
- 施工路1: 工部@MiniMax M4, 兵部@GPT-6.3 | 工作区: wt/路1 分支: feat/gate-a 产出: out/路1.md
- 施工路2: 礼部@Gemini, 刑部@Kimi K3.1, 户部@GLM-5.3 | 工作区: wt/路2 分支: feat/gate-b 产出: out/路2.md
- 审查: 门下@Claude Opus
- 统筹: Muse
- 登记路1: python3 backend/collector/workers.py run --id gate-a --name 工部路1 --fn 工部 --task 三闸门施工 -- <执行命令>
- 登记路2: python3 backend/collector/workers.py register --id gate-b --name 礼部路2 --fn 礼部 --task 三闸门施工 --watch-pid <执行进程pid>
- 登记审查: python3 backend/collector/workers.py register --id gate-review --name 门下审查 --fn 门下 --task 三闸门独立审查

## MiniMax+DeepSeek 大量真派
- MiniMax路1: 编码闸门检查 | 产出: out/minimax-1.md
- MiniMax路2: 审查闸门逻辑 | 产出: out/minimax-2.md
- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md
- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md

## 验收回执
产物 scripts/gate-push-scan.py 等三件；证据为自测输出与真仓扫描记录。
"""

ROSTER_JSON = json.dumps({
    "schema": "console-agent-roster/v1", "updated": "2026-12-18",
    "agents": [
        {"name": "工部", "kind": "external", "seat": "gong.1",
         "models": [{"model": "MiniMax M4", "family": "MiniMax"}, {"model": "Qwen4 Max", "family": "Qwen"}]},
        {"name": "兵部", "kind": "external", "seat": "bing.1",
         "models": [{"model": "GPT-6.3", "family": "OpenAI"}]},
        {"name": "礼部", "kind": "external", "seat": "li-ritual.1",
         "models": [{"model": "Gemini", "family": "Google"}]},
        {"name": "刑部", "kind": "external", "seat": "xing.1",
         "models": [{"model": "Kimi K3.1", "family": "Moonshot"}]},
        {"name": "户部", "kind": "external", "seat": "hu.1",
         "models": [{"model": "GLM-5.3", "family": "Zhipu"}]},
        {"name": "门下", "kind": "external", "seat": "menxia.1",
         "models": [{"model": "Claude Opus", "family": "Anthropic"}]},
        {"name": "工部一席", "kind": "external", "seat": "gong.1",
         "models": [{"model": "MiniMax M4", "family": "MiniMax"}]},
        {"name": "工部二席", "kind": "external", "seat": "gong.2",
         "models": [{"model": "GLM-5.3", "family": "Zhipu"}]},
        {"name": "Sonnet", "kind": "external", "seat": "gong.2",
         "models": [{"model": "GLM-5.3", "family": "Zhipu"}]},
        {"name": "Muse", "kind": "native", "seat": "muse.1", "models": []},
    ],
}, ensure_ascii=False)

CASES = [
    ("完整任务书放行", GOOD, 0, ["放行"]),
    ("模板占位未填拦截", GOOD.replace("## 目标\n交付 scripts/gate-*.py 三个闸门并真测，报告落盘工部施工.md。",
                                      "## 目标\n<做成什么样，验收标准>"), 1, ["只有占位符"]),
    ("级别未选拦截", GOOD.replace("- 级别：L1", "- 级别：L0/L1/L2"), 1, ["级别未选定"]),
    ("级别待定静默放行拦截(D3)", GOOD.replace("- 级别：L1", "- 级别：待定"), 1, ["级别未选定"]),
    ("级别多候选未裁决拦截(D3)", GOOD.replace("- 级别：L1", "- 级别：L1 或 L2 还没定"), 1, ["级别未选定"]),
    ("缺原文输入节拦截", GOOD.replace("## 原文输入", "## 参考资料"), 1, ["缺四要素章节：## 原文输入"]),
    ("额度未核拦截", GOOD.replace("额度已核: {today}", "额度已核: —"), 1, ["为空/未核"]),
    ("额度核对过期拦截", GOOD, 1, ["已过期"]),  # 用 today=+5天 触发，见下
    ("审查参与施工拦截", GOOD.replace("- 审查: 门下@Claude Opus", "- 审查: 工部@MiniMax M4"),
     1, ["审查人参与施工"]),
    ("L2审查不足拦截", GOOD.replace("- 级别：L1", "- 级别：L2"), 1, ["L2 审查至少 2 人"]),
    ("L0单人告警放行", GOOD.replace("- 级别：L1", "- 级别：L0")
                           .replace("- 审查: 门下@Claude Opus\n", ""), 0, ["L0 单人"]),
    # ---- 2026-12-18 强化项 ----
    ("L1未分路拦截(扁平施工列单)",
     GOOD.replace("- 施工路1: 工部@MiniMax M4, 兵部@GPT-6.3 | 工作区: wt/路1 分支: feat/gate-a 产出: out/路1.md\n"
                  "- 施工路2: 礼部@Gemini, 刑部@Kimi K3.1, 户部@GLM-5.3 | 工作区: wt/路2 分支: feat/gate-b 产出: out/路2.md",
                  "- 施工: 工部@MiniMax M4, 兵部@GPT-6.3, 礼部@Gemini"), 1, ["施工未分路"]),
    ("主干独占拦截",
     GOOD.replace("分支: feat/gate-a", "分支: main"), 1, ["是主干"]),
    ("两路共用分支拦截",
     GOOD.replace("分支: feat/gate-b", "分支: feat/gate-a"), 1, ["共用分支"]),
    ("每路模型数不足拦截",
     GOOD.replace("- 施工路1: 工部@MiniMax M4, 兵部@GPT-6.3 |", "- 施工路1: 工部@MiniMax M4 |"),
     1, ["每路至少 2 个不同模型"]),
    ("同模型双开凑数拦截",
     GOOD.replace("兵部@GPT-6.3", "工部@MiniMax M4"), 1, ["每路至少 2 个不同模型"]),
    ("缺工作区声明拦截",
     GOOD.replace("| 工作区: wt/路1 分支: feat/gate-a 产出: out/路1.md", "| 产出: out/路1.md"),
     1, ["未声明工作区"]),
    ("内置角色施工拦截",
     GOOD.replace("工部@MiniMax M4", "Muse@子代理"), 1, ["内置角色承担施工"]),
    ("名册未登记席位拦截", GOOD.replace("刑部@Kimi K3.1", "散修@Kimi K3.1"),
     1, ["未登记在外部Agent名册"]),
    ("原生子代理施工拦截",
     GOOD, 1, ["≠ external"]),  # 用 kind=native 名册变体跑，见 _selftest
    ("缺登记行拦截(干活零人)",
     GOOD.replace("- 登记路1: python3 backend/collector/workers.py run --id gate-a --name 工部路1 --fn 工部 --task 三闸门施工 -- <执行命令>\n"
                  "- 登记路2: python3 backend/collector/workers.py register --id gate-b --name 礼部路2 --fn 礼部 --task 三闸门施工 --watch-pid <执行进程pid>\n", ""),
     1, ["登记行不足"]),
    ("登记行少于施工路拦截",
     GOOD.replace("- 登记路2: python3 backend/collector/workers.py register --id gate-b --name 礼部路2 --fn 礼部 --task 三闸门施工 --watch-pid <执行进程pid>\n", ""),
     1, ["登记行不足"]),
    ("登记id重复拦截", GOOD.replace("--id gate-b", "--id gate-a"), 1, ["登记路 id 重复"]),
    # ---- 2026-12-19 刑部条件2/5 返工 ----
    ("登记id占位符拦截(抄模板不填)",
     GOOD.replace("--id gate-a", "--id <路1id>")
         .replace("--id gate-b", "--id <路2id>"), 1, ["占位符"]),
    # ---- 2026-12-19 刑部复审有条件项1 小修：模板字面 ----
    ("L0抄模板字面真路id拦截(复审条件1)",
     GOOD.replace("- 级别：L1", "- 级别：L0")
         .replace("- 施工路2: 礼部@Gemini, 刑部@Kimi K3.1, 户部@GLM-5.3 | 工作区: wt/路2 分支: feat/gate-b 产出: out/路2.md\n", "")
         .replace("- 审查: 门下@Claude Opus\n", "")
         .replace("- 登记路2: python3 backend/collector/workers.py register --id gate-b --name 礼部路2 --fn 礼部 --task 三闸门施工 --watch-pid <执行进程pid>\n", "")
         .replace("- 登记审查: python3 backend/collector/workers.py register --id gate-review --name 门下审查 --fn 门下 --task 三闸门独立审查\n", "")
         .replace("--id gate-a --name 工部路1", "--id 真路id --name 中文名"),
     1, ["占位符", "真路id"]),
    ("登记id模板字面placeholder拦截(复审条件1)",
     GOOD.replace("--id gate-a", "--id placeholder"), 1, ["占位符", "placeholder"]),
    ("登记id模板字面example/sample拦截(复审条件1)",
     GOOD.replace("--id gate-a", "--id example")
         .replace("--id gate-b", "--id sample"), 1, ["占位符", "example", "sample"]),
    ("登记命令只在正文提及不计数",
     GOOD.replace("- 登记路1: python3 backend/collector/workers.py run --id gate-a --name 工部路1 --fn 工部 --task 三闸门施工 -- <执行命令>\n"
                  "- 登记路2: python3 backend/collector/workers.py register --id gate-b --name 礼部路2 --fn 礼部 --task 三闸门施工 --watch-pid <执行进程pid>\n"
                  "- 登记审查: python3 backend/collector/workers.py register --id gate-review --name 门下审查 --fn 门下 --task 三闸门独立审查\n",
                  "")
         .replace("- 只动 repo/scripts；backend 与页面不动；禁止 push 仓库。",
                  "- 只动 repo/scripts；不要忘了 workers.py register --id fake-a、"
                  "workers.py run --id fake-b、workers.py register --id fake-c 三条登记。"),
     1, ["登记行不足"]),
    ("审查人缺登记行拦截(条件5)",
     GOOD.replace("- 登记审查: python3 backend/collector/workers.py register --id gate-review --name 门下审查 --fn 门下 --task 三闸门独立审查\n", ""),
     1, ["登记行不足", "审查 1 人"]),
    ("多行续行与引号id不误拦",
     GOOD.replace("- 登记路1: python3 backend/collector/workers.py run --id gate-a --name 工部路1 --fn 工部 --task 三闸门施工 -- <执行命令>",
                  "- 登记路1: python3 backend/collector/workers.py run \\\n"
                  "  --id \"gate-a\" --name 工部路1 --fn 工部 --task 三闸门施工 -- <执行命令>")
         .replace("- 登记路2: python3 backend/collector/workers.py register --id gate-b --name 礼部路2 --fn 礼部 --task 三闸门施工 --watch-pid <执行进程pid>",
                  "- 登记路2: python3 backend/collector/workers.py register\n"
                  "  --id 'gate-b' --name 礼部路2 --fn 礼部 --task 三闸门施工"),
     0, ["放行"]),
    ("L2实例不足拦截", GOOD.replace("- 级别：L1", "- 级别：L2")
                        .replace("- 施工路2: 礼部@Gemini, 刑部@Kimi K3.1, 户部@GLM-5.3 | 工作区: wt/路2 分支: feat/gate-b 产出: out/路2.md",
                                 "- 施工路2: 礼部@Gemini, 刑部@Kimi K3.1 | 工作区: wt/路2 分支: feat/gate-b 产出: out/路2.md"),
     1, ["实例 < 6"]),
    # ---- 2026-12-19 MiniMax+DeepSeek 大量真派（检查10）----
    ("大量真派缺节拦截",
     GOOD.replace("## MiniMax+DeepSeek 大量真派", "## 通道安排"), 1,
     ["缺 ## MiniMax+DeepSeek 大量真派 节"]),
    ("大量真派路数不足拦截",
     GOOD.replace("- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md\n", ""), 1,
     ["DeepSeek 大量真派仅 1 路"]),
    ("大量真派同路号重复不凑数拦截",
     GOOD.replace("- MiniMax路2: 审查闸门逻辑", "- MiniMax路1: 审查闸门逻辑"), 1,
     ["MiniMax 大量真派仅 1 路"]),
    ("大量真派缺产出不计数拦截",
     GOOD.replace("- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- DeepSeek路2: 审查用例"), 1,
     ["DeepSeek 大量真派仅 1 路"]),
    ("大量真派明标降级warn放行",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 真测不可用（429），证据: out/deepseek-429.txt"),
     0, ["放行", "已明标降级"]),
    ("大量真派降级无证据仍拦截",
     GOOD.replace("- MiniMax路2: 审查闸门逻辑 | 产出: out/minimax-2.md",
                  "- 降级: MiniMax 真测不可用"), 1,
     ["MiniMax 大量真派仅 1 路"]),
    # ---- 2026-12-19 刑部审 3 条件返工（探针 09-20/23/25 要点）----
    ("大量真派抄模板占位不计数拦截(条件1/探针09)",
     GOOD.replace("- MiniMax路1: 编码闸门检查 | 产出: out/minimax-1.md",
                  "- MiniMax路1: <编码或审查任务> | 产出: <落盘路径>")
         .replace("- MiniMax路2: 审查闸门逻辑 | 产出: out/minimax-2.md",
                  "- MiniMax路2: <编码或审查任务> | 产出: <落盘路径>")
         .replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md",
                  "- DeepSeek路1: <编码或审查任务> | 产出: <落盘路径>")
         .replace("- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- DeepSeek路2: <编码或审查任务> | 产出: <落盘路径>"), 1,
     ["MiniMax 大量真派仅 0 路", "DeepSeek 大量真派仅 0 路"]),
    ("大量真派任务占位产出真不计数拦截(条件1)",
     GOOD.replace("- MiniMax路2: 审查闸门逻辑", "- MiniMax路2: <编码或审查任务>"), 1,
     ["MiniMax 大量真派仅 1 路"]),
    ("大量真派同产出凑路拦截(条件1/探针10)",
     GOOD.replace("产出: out/minimax-2.md", "产出: out/minimax-1.md")
         .replace("产出: out/deepseek-2.md", "产出: out/deepseek-1.md"), 1,
     ["MiniMax 大量真派仅 1 路", "DeepSeek 大量真派仅 1 路"]),
    ("大量真派空任务不计数拦截(条件1/探针11)",
     GOOD.replace("- MiniMax路1: 编码闸门检查 |", "- MiniMax路1: |")
         .replace("- DeepSeek路1: 编码计数函数 |", "- DeepSeek路1:  |"), 1,
     ["MiniMax 大量真派仅 1 路", "DeepSeek 大量真派仅 1 路"]),
    ("大量真派产出单字不计数拦截(条件1/探针12)",
     GOOD.replace("产出: out/minimax-2.md", "产出: x")
         .replace("产出: out/deepseek-2.md", "产出: y"), 1,
     ["MiniMax 大量真派仅 1 路", "DeepSeek 大量真派仅 1 路"]),
    ("大量真派产出待定TODO不计数拦截(条件1/探针25)",
     GOOD.replace("产出: out/minimax-2.md", "产出: 待定")
         .replace("产出: out/deepseek-2.md", "产出: TODO"), 1,
     ["MiniMax 大量真派仅 1 路", "DeepSeek 大量真派仅 1 路"]),
    ("大量真派围栏路行不计数拦截(条件2/探针13)",
     GOOD.replace("- MiniMax路1:", "```\n- MiniMax路1:")
         .replace("- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md\n```"), 1,
     ["MiniMax 大量真派仅 0 路", "DeepSeek 大量真派仅 0 路"]),
    ("大量真派注释路行不计数拦截(条件2/探针14)",
     GOOD.replace("- MiniMax路1:", "<!--\n- MiniMax路1:")
         .replace("- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md\n-->"), 1,
     ["MiniMax 大量真派仅 0 路", "DeepSeek 大量真派仅 0 路"]),
    ("大量真派否定降级冒充拦截(条件2/探针15)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 不降级: DeepSeek 额度充足，证据: out/quota.md"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派锚定行内否定降级拦截(条件2)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 不降级，额度充足，证据: out/quota.md"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派伪证据纯扩展名拦截(条件2/探针16)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 真测不可用（429），证据: .md"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派伪证据纯斜杠拦截(条件2/探针17)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 真测不可用（429），证据: /"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派降级证据占位拦截(条件2)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 真测不可用（429），证据: <落盘路径>"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派一行双降只降一通道拦截(条件2/探针18)",
     GOOD.replace("- MiniMax路1: 编码闸门检查 | 产出: out/minimax-1.md\n"
                  "- MiniMax路2: 审查闸门逻辑 | 产出: out/minimax-2.md\n"
                  "- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: MiniMax DeepSeek 真测不可用（429），证据: out/both-429.txt"), 1,
     ["DeepSeek 大量真派仅 0 路", "MiniMax 真派仅 0 路 <2，已明标降级"]),
    ("大量真派围栏降级行不计数拦截(条件2/探针23)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "```\n- 降级: DeepSeek 真测不可用（429），证据: out/deepseek-429.txt\n```"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派注释降级行不计数拦截(条件2)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "<!-- - 降级: DeepSeek 真测不可用（429），证据: out/deepseek-429.txt -->"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派标题缺DeepSeek拦截(条件3/探针19)",
     GOOD.replace("## MiniMax+DeepSeek 大量真派", "## MiniMax 大量真派"), 1,
     ["缺 ## MiniMax+DeepSeek 大量真派 节"]),
    ("大量真派附录标题冒充拦截(条件3/探针20)",
     GOOD.replace("## MiniMax+DeepSeek 大量真派",
                  "## 附录 MiniMax 大量真派说明（非必填节）"), 1,
     ["缺 ## MiniMax+DeepSeek 大量真派 节"]),
    ("大量真派附录双通道标题冒充拦截(条件3)",
     GOOD.replace("## MiniMax+DeepSeek 大量真派",
                  "## 附录 MiniMax+DeepSeek 大量真派说明（非必填节）"), 1,
     ["缺 ## MiniMax+DeepSeek 大量真派 节"]),
    ("大量真派模板原标题括号注记放行(条件3)",
     GOOD.replace("## MiniMax+DeepSeek 大量真派",
                  "## MiniMax+DeepSeek 大量真派（必填，2026-12-19 绽定）"), 0,
     ["放行", "MiniMax 大量真派已声明 2 路"]),
    ("大量真派全角冒号放行(条件1)",
     GOOD.replace("- MiniMax路1: 编码闸门检查 | 产出: out/minimax-1.md",
                  "- MiniMax路1：编码闸门检查 | 产出：out/minimax-1.md")
         .replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md",
                  "- DeepSeek路1：编码计数函数 | 产出：out/deepseek-1.md"), 0,
     ["放行"]),
    ("大量真派表格写法不计数拦截(条件3)",
     GOOD.replace("- MiniMax路1: 编码闸门检查 | 产出: out/minimax-1.md\n"
                  "- MiniMax路2: 审查闸门逻辑 | 产出: out/minimax-2.md\n"
                  "- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "| 通道 | 任务 | 产出 |\n| --- | --- | --- |\n"
                  "| MiniMax路1 | 编码 | out/minimax-1.md |\n"
                  "| MiniMax路2 | 审查 | out/minimax-2.md |\n"
                  "| DeepSeek路1 | 编码 | out/deepseek-1.md |\n"
                  "| DeepSeek路2 | 审查 | out/deepseek-2.md |"), 1,
     ["MiniMax 大量真派仅 0 路", "DeepSeek 大量真派仅 0 路"]),
    # ---- 2026-12-19 刑部复核 1 条件返工2（残洞1-3 六例+基准不误拦）----
    ("大量真派混围栏反引号内波浪不闭合拦截(返工2/残洞1)",
     GOOD.replace("- MiniMax路1:", "```\n~~~\n- MiniMax路1:")
         .replace("- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md\n```"), 1,
     ["MiniMax 大量真派仅 0 路", "DeepSeek 大量真派仅 0 路"]),
    ("大量真派混围栏波浪内反引号不闭合拦截(返工2/残洞1)",
     GOOD.replace("- MiniMax路1:", "~~~\n```\n- MiniMax路1:")
         .replace("- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md\n~~~"), 1,
     ["MiniMax 大量真派仅 0 路", "DeepSeek 大量真派仅 0 路"]),
    ("大量真派同产出点斜杠别名凑路拦截(返工2/残洞2)",
     GOOD.replace("产出: out/minimax-2.md", "产出: ./out/minimax-1.md"), 1,
     ["MiniMax 大量真派仅 1 路"]),
    ("大量真派同产出双斜杠别名凑路拦截(返工2/残洞2)",
     GOOD.replace("产出: out/deepseek-2.md", "产出: out//deepseek-1.md"), 1,
     ["DeepSeek 大量真派仅 1 路"]),
    ("大量真派降级并非不可用未发生冒充拦截(返工2/残洞3)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 并非真测不可用，429未发生，证据: out/q.md"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派降级无429未耗尽冒充拦截(返工2/残洞3)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 无429，额度未耗尽，证据: out/q.md"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派同种围栏闭合后路行放行不误拦(返工2基准)",
     GOOD.replace("- MiniMax路1:",
                  "```\n- MiniMax路9: 示例写法 | 产出: out/example-9.md\n```\n"
                  "- MiniMax路1:"), 0,
     ["放行", "MiniMax 大量真派已声明 2 路"]),
    ("大量真派产出上级目录真不同路径放行不误拦(返工2基准)",
     GOOD.replace("产出: out/minimax-2.md", "产出: ../out/minimax-1.md"), 0,
     ["放行", "MiniMax 大量真派已声明 2 路"]),
    ("大量真派降级并非额度问题真不可用放行不误拦(返工2基准)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 并非额度问题，真测不可用（429），证据: out/q.md"),
     0, ["放行", "已明标降级"]),
    # ---- 2026-12-19 刑部再复核 1 条件返工3（残洞1-2 七例+真降级不误伤）----
    ("大量真派四反引号开三反引号不闭合拦截(返工3/残洞1)",
     GOOD.replace("- MiniMax路1:", "````\n```\n- MiniMax路1:")
         .replace("- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md\n````"), 1,
     ["MiniMax 大量真派仅 0 路", "DeepSeek 大量真派仅 0 路"]),
    ("大量真派四波浪开三波浪不闭合拦截(返工3/残洞1)",
     GOOD.replace("- MiniMax路1:", "~~~~\n~~~\n- MiniMax路1:")
         .replace("- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md\n~~~~"), 1,
     ["MiniMax 大量真派仅 0 路", "DeepSeek 大量真派仅 0 路"]),
    ("大量真派围栏内带info串不闭合拦截(返工3/残洞1)",
     GOOD.replace("- MiniMax路1:", "```\n```python\n- MiniMax路1:")
         .replace("- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md\n```"), 1,
     ["MiniMax 大量真派仅 0 路", "DeepSeek 大量真派仅 0 路"]),
    ("大量真派长于开围栏纯标记闭合后路行放行不误拦(返工3基准)",
     GOOD.replace("- MiniMax路1:",
                  "```\n- MiniMax路9: 示例写法 | 产出: out/example-9.md\n"
                  "````   \n- MiniMax路1:"), 0,
     ["放行", "MiniMax 大量真派已声明 2 路"]),
    ("大量真派降级没有出现任何的429冒充拦截(返工3/残洞2)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 没有出现任何的429，证据: out/q.md"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派降级429从未发生冒充拦截(返工3/残洞2)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 429从未发生，证据: out/q.md"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派降级429不曾出现冒充拦截(返工3/残洞2)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 429不曾出现，证据: out/q.md"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    ("大量真派降级额度还很充足冒充拦截(返工3/残洞2)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 额度还很充足，证据: out/q.md"), 1,
     ["DeepSeek 大量真派仅 0 路"]),
    # 真降级 9 例不误伤：429 与并非额度问题真不可用已有上例覆盖，
    # 以下 7 例补齐无额度/没有额度了/额度耗尽/真不可用无429/
    # 不是没额度是429/额度为0未重置/全角冒号。
    ("大量真派降级无额度放行不误伤(返工3真降级)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 无额度，证据: out/q.md"),
     0, ["放行", "已明标降级"]),
    ("大量真派降级没有额度了放行不误伤(返工3真降级)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 没有额度了，证据: out/q.md"),
     0, ["放行", "已明标降级"]),
    ("大量真派降级额度耗尽放行不误伤(返工3真降级)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 额度耗尽，证据: out/q.md"),
     0, ["放行", "已明标降级"]),
    ("大量真派降级真不可用无429放行不误伤(返工3真降级)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 真测不可用（连接超时，无429），证据: out/q.md"),
     0, ["放行", "已明标降级"]),
    ("大量真派降级不是没额度是429放行不误伤(返工3真降级)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 不是没额度，是429，证据: out/q.md"),
     0, ["放行", "已明标降级"]),
    ("大量真派降级额度为0未重置放行不误伤(返工3真降级)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级: DeepSeek 额度为0未重置，证据: out/q.md"),
     0, ["放行", "已明标降级"]),
    ("大量真派降级全角冒号放行不误伤(返工3真降级)",
     GOOD.replace("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                  "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md",
                  "- 降级：DeepSeek 真测不可用（429），证据：out/q.md"),
     0, ["放行", "已明标降级"]),
]


# ---- 2026-12-19 机制2 正向谓词白名单（刑部终复核残余13例全拦截）----
_MD_DS_ROUTES = ("- DeepSeek路1: 编码计数函数 | 产出: out/deepseek-1.md\n"
                 "- DeepSeek路2: 审查用例 | 产出: out/deepseek-2.md")
for _fake in ("额度依然充足", "额度依旧充足", "额度仍旧充足", "额度照样充足",
              "额度毫无问题", "额度完全够用", "额度还剩很多",
              "429并不存在", "429根本没发生", "429压根不存在",
              "429一次都没发生", "429从来没有发生过", "不见429踪影",
              "真测不可用是假的", "额度非常紧张", "HTTP 4290",
              "无429了", "未重置了"):
    CASES.append((f"大量真派降级白名单外冒充拦截(机制2/{_fake})",
                  GOOD.replace(_MD_DS_ROUTES,
                               f"- 降级: DeepSeek {_fake}，证据: out/q.md"),
                  1, ["DeepSeek 大量真派仅 0 路"]))
CASES.append(("大量真派降级证据路径含429冒充拦截(机制2)",
              GOOD.replace(_MD_DS_ROUTES,
                           "- 降级: DeepSeek 额度充足，证据: out/429-额度耗尽.txt"),
              1, ["DeepSeek 大量真派仅 0 路"]))
for _real in ("429", "额度0%", "周额度0", "额度还剩0", "额度已耗尽未重置",
              "429限流中", "没有出现429但真测不可用", "并非额度问题真测不可用",
              "真测不可用无429"):
    CASES.append((f"大量真派降级白名单真降级放行(机制2/{_real})",
                  GOOD.replace(_MD_DS_ROUTES,
                               f"- 降级: DeepSeek {_real}，证据: out/q.md"),
                  0, ["放行", "已明标降级"]))

# ---- 2026-12-19 机制2返工（刑部首审封驳：词元拼接两洞）----
# 洞1：429 否定连接词紧跟裸报错 7 形（+了透明 1 形，DeepSeek审查采纳）；
# 洞2：数字间 . / 分段切出谓词 4 例（含额度还剩0.5%）。
for _fake in ("没有429报错", "无429报错", "未出现429报错", "没出现429报错",
              "未发生429报错", "没有出现429报错", "没有429报错了",
              "没有429了报错",
              "429.5", "0.429", "1/429", "额度还剩0.5%"):
    CASES.append((f"大量真派降级拼接冒充拦截(机制2返工/{_fake})",
                  GOOD.replace(_MD_DS_ROUTES,
                               f"- 降级: DeepSeek {_fake}，证据: out/q.md"),
                  1, ["DeepSeek 大量真派仅 0 路"]))
for _real in ("报错", "429报错", "没有429但报错", "真测不可用/429"):
    CASES.append((f"大量真派降级拼接返工不误伤放行(机制2返工/{_real})",
                  GOOD.replace(_MD_DS_ROUTES,
                               f"- 降级: DeepSeek {_real}，证据: out/q.md"),
                  0, ["放行", "已明标降级"]))

# ---- 2026-12-19 机制3残余硬化（统筹定范围）----
# ①误拦修复：毒化前缀+但后独立谓词放行；但后无谓词/再毒化仍拦；
# 不按但全拆段（真测不可用但额度充足守现行拦截）。
for _real in ("没有429报错但真测不可用", "无429报错但额度耗尽",
              "没有429报错了但真测不可用", "没有429报错但报错"):
    CASES.append((f"大量真派降级毒化前缀但后谓词放行(机制3/{_real})",
                  GOOD.replace(_MD_DS_ROUTES,
                               f"- 降级: DeepSeek {_real}，证据: out/q.md"),
                  0, ["放行", "已明标降级"]))
for _fake in ("没有429报错但额度充足", "没有429报错但没有429报错",
              "真测不可用但额度充足",
              "没有429报错但额度充足但真测不可用",
              "额度充足没有429报错但真测不可用"):
    CASES.append((f"大量真派降级但后无独立谓词拦截(机制3/{_fake})",
                  GOOD.replace(_MD_DS_ROUTES,
                               f"- 降级: DeepSeek {_fake}，证据: out/q.md"),
                  1, ["DeepSeek 大量真派仅 0 路"]))
# ②逗号小数冒充：数字间中英文逗号不分段拦截；非数字间逗号不误伤。
for _fake in ("额度还剩0，5%", "429，5", "额度为0，5",
              "额度还剩0,5%", "429,5", "额度为0,5", "429，，5"):
    CASES.append((f"大量真派降级逗号小数冒充拦截(机制3/{_fake})",
                  GOOD.replace(_MD_DS_ROUTES,
                               f"- 降级: DeepSeek {_fake}，证据: out/q.md"),
                  1, ["DeepSeek 大量真派仅 0 路"]))
for _real in ("不是没额度，是429", "真测不可用（连接超时，无429）",
              "429，额度耗尽"):
    CASES.append((f"大量真派降级逗号分段不误伤放行(机制3/{_real})",
                  GOOD.replace(_MD_DS_ROUTES,
                               f"- 降级: DeepSeek {_real}，证据: out/q.md"),
                  0, ["放行", "已明标降级"]))


def _run_text(tpl, today, agents=None, record_dir=None, text_date=None,
              seats_dir=None, seat_bindings_path=None,
              ledger_path=None, compass_dir=None):
    import contextlib
    import io
    if isinstance(today, str):
        today = date.fromisoformat(today)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "任务书.md"
        p.write_text(tpl.format(today=text_date or today.isoformat()), encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = run_check(p, 1, today, agents=agents, record_dir=record_dir,
                           seats_dir=seats_dir,
                           seat_bindings_path=seat_bindings_path,
                           ledger_path=ledger_path, compass_dir=compass_dir)
        return rc, buf.getvalue()


def _selftest():
    ok = True
    today = date.today()
    roster = json.loads(ROSTER_JSON)
    td = Path(tempfile.mkdtemp())
    rp = td / "agent-roster.json"
    rp.write_text(ROSTER_JSON, encoding="utf-8")
    agents = load_agent_roster(rp)
    bad_doc = json.loads(ROSTER_JSON)
    bad_doc["agents"][0]["kind"] = "native"  # 工部标成 Muse 原生子代理
    bad_path = td / "roster-native.json"
    bad_path.write_text(json.dumps(bad_doc, ensure_ascii=False), encoding="utf-8")
    bad = load_agent_roster(bad_path)
    # 检查 9 自测席位：GOOD 声明的施工（工部/兵部/礼部/刑部/户部）+审查（门下）
    seats = td / "bots"
    for slug in ("gongbu-1", "gongbu-2", "bingbu-1", "libu-li2", "xingbu", "hubu", "menxia"):
        d = seats / slug
        d.mkdir(parents=True)
        (d / "INSTRUCTION.md").write_text(
            "# 常驻指令\n\n" + "\n\n".join(
                f"## {s}\n本席{s}的实质内容，逐项写实可核验。"
                for s in FIXED_SECTIONS) + "\n", encoding="utf-8")
        (d / "BOT.md").write_text(f"# {slug}\n\n- 职责：自测席\n", encoding="utf-8")
        (d / "MEMORY.md").write_text(
            f"# {slug} 专业记忆\n\n（随任务积累，只记本席专业事实与履历）\n",
            encoding="utf-8")

    def render_block(slug, instruction=None, memory=None):
        d = seats / slug
        payload, mem_state, trunc = build_payload(
            slug, instruction or (d / "INSTRUCTION.md").read_text(encoding="utf-8"),
            (d / "BOT.md").read_text(encoding="utf-8"),
            memory or (d / "MEMORY.md").read_text(encoding="utf-8"))
        sha = _fingerprint(payload)
        return (f"<!-- seat-instruction:begin seat={slug} sha256={sha} "
                f"date={today.isoformat()} -->\n### 席位注入：{slug}\n"
                f"- seat: {slug}\n- 来源: {expected_source(seats, slug)}\n"
                f"- sha256: {sha}\n- 注入日期: {today.isoformat()}\n"
                f"- 记忆状态: {mem_state}\n- 截断: {trunc or '无'}\n\n"
                f"```markdown\n{payload.rstrip(chr(10))}\n```\n"
                f"<!-- seat-instruction:end seat={slug} -->\n")

    def make_section(slugs):
        return ("\n## " + INJECT_SECTION + "\n\n" + "\n".join(
            render_block(s) for s in slugs))

    inject_section = make_section(
        ("gongbu-1", "bingbu-1", "libu-li2", "xingbu", "hubu", "menxia"))
    # 检查 11 自测真相源夹具：14 席全已核实已上岗（指纹按生成端口径焊），
    # 经环境变量注入全部既有用例；检查 11 正反例另传变体路径覆盖。
    def write_truth(name, mutate=None, resign=True):
        # generatedAt/verifiedAt 相对当前时刻生成：时效判定（26 小时）
        # 下固定日期夹具次日即过期误拦，自测须与真真相源隔离且不随
        # 日期腐烂。
        doc = {"schema": "seat-bindings/v1",
               "generatedAt": datetime.now(timezone.utc).isoformat(),
               "seats": [{"slug": s, "verificationStatus": "已核实",
                          "bindingVerified": True,
                          "verifiedAt": today_local().isoformat(),
                          "onboarded": True, "status": "已上岗"}
                         for s in ALL_SLUGS]}
        if mutate:
            mutate(doc)
        if resign:
            doc["fingerprint"] = bindings_fingerprint(doc)
        p = td / name
        p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        return p

    def seat_mut(slug, **kw):
        def f(doc):
            for s in doc["seats"]:
                if s["slug"] == slug:
                    s.update(kw)
        return f

    truth_good = write_truth("seat-bindings-good.json")
    _old_bindings_env = os.environ.get("CONSOLE_SEAT_BINDINGS")
    os.environ["CONSOLE_SEAT_BINDINGS"] = str(truth_good)
    # 检查 12 自测夹具：临时罗盘五件+临时账本登记基准，环境变量注入
    # 全部既有用例隔离真账本/真罗盘；检查 12 正反例另传变体覆盖。
    from compass_fingerprint import COMPASS_FILES, register_baseline
    compass_dir = td / "compass"
    compass_dir.mkdir()
    for _name in COMPASS_FILES:
        (compass_dir / _name).write_text(
            f"# {_name}\n自测罗盘内容-{_name}\n", encoding="utf-8")
    compass_ledger = td / "compass-ledger.json"
    compass_baseline = register_baseline(
        compass_ledger, compass_dir, version="selftest",
        rulings=["每项必审"], registrar="尚书", confirmed_by="Muse")
    _old_ledger_env = os.environ.get("CONSOLE_LEDGER")
    _old_compass_env = os.environ.get("CONSOLE_COMPASS_DIR")
    os.environ["CONSOLE_LEDGER"] = str(compass_ledger)
    os.environ["CONSOLE_COMPASS_DIR"] = str(compass_dir)
    for name, tpl, want, subs in CASES:
        d = (today - (__import__("datetime").timedelta(days=5)
                      if "过期" in name else __import__("datetime").timedelta(0))).isoformat()
        use = bad if "原生子代理" in name else agents
        rec = td / ("rec-" + re.sub(r"\W+", "", name))
        # 文本里的核对日用 d，判定日始终是今天——过期用例靠这个差值触发。
        if INJECT_SECTION not in tpl:
            tpl = tpl + inject_section
        rc, out = _run_text(tpl, today, agents=use, record_dir=rec if want == 1 else None,
                            text_date=d, seats_dir=seats)
        good = rc == want and all(s in out for s in subs)
        if want == 1 and rec.is_dir():
            good = good and any(f.name.startswith("gate-violation-") for f in rec.iterdir())
        print(f"[自测] {name}: 期望 {want} 实得 {rc} → {'PASS' if good else 'FAIL'}")
        ok = ok and good
    # 席位表格式写法（| 列名 | 表）应与行式等价放行。
    tbl = GOOD.replace(
        "- 工部 | 通道: MiniMax M4 | 额度已核: {today} | 剩余: 78% | 重置: 白天/夜晚各一次\n"
        "- 兵部 | 通道: GPT-6.3 | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期\n"
        "- 礼部 | 通道: Gemini | 额度已核: {today} | 剩余: 订阅内 | 重置: 订阅周期\n"
        "- 刑部 | 通道: Kimi K3.1 | 额度已核: {today} | 剩余: 待注册 | 重置: 订阅周期\n"
        "- 户部 | 通道: GLM-5.3 | 额度已核: {today} | 剩余: 81% | 重置: 白天/夜晚各一次",
        "| 席位 | 通道 | 额度已核 | 剩余 | 重置 |\n"
        "| --- | --- | --- | --- | --- |\n"
        "| 工部 | MiniMax M4 | {today} | 78% | 12:00/00:00 |\n"
        "| 兵部 | GPT-6.3 | {today} | 订阅内 | 订阅周期 |\n"
        "| 礼部 | Gemini | {today} | 订阅内 | 订阅周期 |\n"
        "| 刑部 | Kimi K3.1 | {today} | 待注册 | 订阅周期 |\n"
        "| 户部 | GLM-5.3 | {today} | 81% | 12:00/00:00 |")
    rc, out = _run_text(tbl + inject_section, today.isoformat(), agents=agents,
                        seats_dir=seats)
    good = rc == 0 and "放行" in out
    print(f"[自测] 席位表格式写法解析: 期望 0 实得 {rc} → {'PASS' if good else 'FAIL'}")
    ok = ok and good
    # 名册缺失 → 降级：放行但明标未接通（内置禁区仍生效）。
    rc, out = _run_text(GOOD + inject_section, today.isoformat(), agents=None,
                        seats_dir=seats)
    good = (rc == 0 and "名册未接通" in out
            and "放行（外部名册未接通项除外）" in out and "达标" not in out)
    print(f"[自测] 名册缺失降级明标未接通+结论行不写达标(条件6): 期望 0 实得 {rc} → {'PASS' if good else 'FAIL'}")
    ok = ok and good
    # ---- 检查 9 正反例（2026-12-19 礼部施工）----
    def case9(name, tpl, want, subs, seats_dir=None):
        nonlocal ok
        rc, out = _run_text(tpl, today.isoformat(), agents=agents,
                            seats_dir=seats_dir or seats)
        good = rc == want and all(x in out for x in subs)
        print(f"[自测] {name}: 期望 {want} 实得 {rc} → {'PASS' if good else 'FAIL'}")
        ok = ok and good

    case9("常驻指令注入合格放行(第9项)", GOOD + inject_section, 0,
          ["放行", "常驻指令注入已核"])
    case9("缺常驻指令注入拦截(第9项)", GOOD, 1, ["缺常驻指令注入块"])
    case9("注入改一字指纹失效拦截(第9项)",
          (GOOD + inject_section).replace("逐项写实可核验", "逐项写实可核验改", 1),
          1, ["指纹失效"])
    case9("席位名映射不到slug拦截(第9项)",
          GOOD.replace("- 审查: 门下@Claude Opus", "- 审查: 散修@Claude Opus")
          + inject_section, 1, ["映射不到 slug"])
    placeholder_section = ("\n## " + INJECT_SECTION + "\n\n" + "\n".join(
        render_block(s, instruction="# 指令\n\n" + "\n\n".join(
            f"## {x}\n<待填>" for x in FIXED_SECTIONS) + "\n")
        if s == "menxia" else render_block(s)
        for s in ("gongbu-1", "bingbu-1", "libu-li2", "xingbu", "hubu", "menxia")))
    case9("注入块只有占位拦截(第9项)", GOOD + placeholder_section, 1,
          ["只有占位"])
    stale = td / "bots-stale"
    import shutil
    shutil.copytree(seats, stale)
    ip = stale / "gongbu-1" / "INSTRUCTION.md"
    ip.write_text(ip.read_text(encoding="utf-8").replace("实质内容", "实质内容改", 1),
                  encoding="utf-8")
    case9("注入过期拦截(第9项)", GOOD + inject_section, 1,
          ["注入已过期"], seats_dir=stale)
    # ---- 刑部返工条件1：一块只满足一名声明 ----
    dual = GOOD.replace("户部@GLM-5.3", "工部二席@GLM-5.3")
    case9("双席泛称一席顶两名拦截(条件1/探针06)",
          dual + make_section(("gongbu-2", "bingbu-1", "libu-li2", "xingbu", "menxia")),
          1, ["缺常驻指令注入块", "一块只满足一名声明"])
    case9("双席泛称注两席放行(条件1)",
          dual + make_section(("gongbu-1", "gongbu-2", "bingbu-1", "libu-li2", "xingbu", "menxia")),
          0, ["放行", "已核 6 席"])
    case9("单泛称注任一席放行(条件1)",
          GOOD + make_section(("gongbu-2", "bingbu-1", "libu-li2", "xingbu", "hubu", "menxia")),
          0, ["放行"])
    case9("泛称加具名一席注两席不误拦(匹配让位)",
          GOOD.replace("户部@GLM-5.3", "工部一席@GLM-5.3")
          + make_section(("gongbu-1", "gongbu-2", "bingbu-1", "libu-li2", "xingbu", "menxia")),
          0, ["放行"])
    case9("同席别名双声明一席顶两名拦截(全量自查)",
          GOOD.replace("工部@MiniMax M4", "工部二席@MiniMax M4")
              .replace("户部@GLM-5.3", "Sonnet@GLM-5.3")
          + make_section(("gongbu-2", "bingbu-1", "libu-li2", "xingbu", "menxia")),
          1, ["缺常驻指令注入块"])
    # ---- 刑部返工条件2：位置/来源/日期绑核 ----
    case9("注入节标题改附录拦截(条件2/探针13)",
          GOOD + inject_section.replace("## " + INJECT_SECTION, "## 附录"),
          1, ["不在固定节"])
    case9("注入节标题微改拦截(全量自查)",
          GOOD + inject_section.replace("## " + INJECT_SECTION,
                                        "## " + INJECT_SECTION + "（副本）"),
          1, ["不在固定节"])
    case9("注入节多节拦截(全量自查)",
          GOOD + inject_section + inject_section, 1, ["只许一节"])
    case9("注入块引用在围栏内拦截(全量自查)",
          GOOD + "\n## " + INJECT_SECTION + "\n\n```text\n"
          + "\n".join(render_block(x) for x in
                       ("gongbu-1", "bingbu-1", "libu-li2", "xingbu", "hubu", "menxia"))
          + "\n```\n",
          1, ["不在固定节"])
    case9("来源evil前缀拦截(条件2/探针15)",
          (GOOD + inject_section).replace("bots/xingbu/INSTRUCTION.md",
                                          "evil/xingbu/INSTRUCTION.md"),
          1, ["注入来源对不上"])
    case9("来源缺一段拦截(全量自查)",
          (GOOD + inject_section).replace("; bots/xingbu/MEMORY.md", ""),
          1, ["注入来源对不上"])
    case9("来源多一段拦截(全量自查)",
          (GOOD + inject_section).replace(
              "bots/xingbu/MEMORY.md",
              "bots/xingbu/MEMORY.md; bots/xingbu/EXTRA.md"),
          1, ["注入来源对不上"])
    future = (GOOD + inject_section).replace(
        f"date={today.isoformat()}", "date=2099-01-01", 1).replace(
        f"- 注入日期: {today.isoformat()}", "- 注入日期: 2099-01-01", 1)
    case9("注入日期未来拦截(条件2/探针14)", future, 1, ["注入日期在未来"])
    baddate = (GOOD + inject_section).replace(
        f"date={today.isoformat()}", "date=2026/12/19", 1).replace(
        f"- 注入日期: {today.isoformat()}", "- 注入日期: 2026/12/19", 1)
    case9("注入日期格式坏拦截(全量自查)", baddate, 1, ["不是真实 YYYY-MM-DD"])
    nodate = (GOOD + inject_section).replace(
        f"date={today.isoformat()}", "date=2026-02-30", 1).replace(
        f"- 注入日期: {today.isoformat()}", "- 注入日期: 2026-02-30", 1)
    case9("注入日期不存在拦截(全量自查)", nodate, 1, ["不是真实 YYYY-MM-DD"])
    mismatch = (GOOD + inject_section).replace(
        f"- 注入日期: {today.isoformat()}", "- 注入日期: 2020-01-01", 1)
    case9("注入日期块头字段不一致拦截(全量自查)", mismatch, 1, ["块头与字段不一致"])
    case9("记忆状态字段手改已回填拦截(全量自查)",
          (GOOD + inject_section).replace("- 记忆状态: 未回填（占位）",
                                          "- 记忆状态: 已回填", 1),
          1, ["记忆状态字段与载荷不一致"])
    # 稳定收口7根因：MEMORY 学习条目含「- 来源：…」同形行，载荷行
    # 不许覆盖块头机器字段误拦；块头内重复字段仍拦截不放宽。
    mem_with_source = (
        "# gongbu-1 专业记忆\n\n## 学习条目 2026-12-19\n"
        "- 教训：宣称须有可核验证据\n"
        "- 来源：虚报入册；作者席 learning-scan；审查席 xingbu（pass）；"
        "证据 docs/虚报册.md\n- 注入日期: 2020-01-01\n")
    # 席位文件过期复算同读真 MEMORY：自测席位目录同步写同一记忆，
    # 否则按过期拦截（那是另一口径）；用后恢复占位记忆。
    mem_path = seats / "gongbu-1" / "MEMORY.md"
    mem_orig = mem_path.read_text(encoding="utf-8")
    mem_path.write_text(mem_with_source, encoding="utf-8")
    try:
        source_section = "\n## " + INJECT_SECTION + "\n\n" + "\n".join(
            render_block(s, memory=mem_with_source if s == "gongbu-1" else None)
            for s in ("gongbu-1", "bingbu-1", "libu-li2", "xingbu",
                      "hubu", "menxia"))
        case9("载荷记忆来源行不覆盖块头放行(稳定收口7)",
              GOOD + source_section, 0, ["放行", "常驻指令注入已核"])
    finally:
        mem_path.write_text(mem_orig, encoding="utf-8")
    case9("块头机器字段重复拦截(稳定收口7)",
          (GOOD + inject_section).replace(
              "- 来源: bots/gongbu-1/INSTRUCTION.md",
              "- 来源: evil/gongbu-1/INSTRUCTION.md\n"
              "- 来源: bots/gongbu-1/INSTRUCTION.md", 1),
          1, ["注入块头机器字段重复"])
    # ---- 检查 11 正反例（2026-12-19 指南落地10）----
    def case11(name, tpl, truth, want, subs):
        nonlocal ok
        rc, out = _run_text(tpl, today.isoformat(), agents=agents,
                            seats_dir=seats, seat_bindings_path=truth)
        good = rc == want and all(x in out for x in subs)
        print(f"[自测] {name}: 期望 {want} 实得 {rc} → {'PASS' if good else 'FAIL'}")
        if not good:
            print(out)
        ok = ok and good

    hubu_bad = write_truth("truth-hubu-bad.json", seat_mut(
        "hubu", verificationStatus="未核实", bindingVerified=False,
        verifiedAt=None, onboarded=False, status="候选未上岗"))
    degrade = ("\n- 席位降级: hubu 额度0未上岗试用，"
               "证据: out/hubu-degrade.md\n")
    case11("席位核验已上岗席放行(第11项)", GOOD + inject_section,
           truth_good, 0, ["放行", "席位核验已核 6 席"])
    case11("席位核验未核实未上岗拦截(第11项)", GOOD + inject_section,
           hubu_bad, 1, ["户部", "hubu", "未核实/未上岗"])
    case11("席位核验已核实未上岗拦截(第11项)", GOOD + inject_section,
           write_truth("truth-hubu-half.json", seat_mut(
               "hubu", onboarded=False, status="候选未上岗")),
           1, ["hubu", "onboarded=False"])
    case11("席位核验状态不一致按未核实拦截(第11项)", GOOD + inject_section,
           write_truth("truth-hubu-incons.json", seat_mut(
               "hubu", bindingVerified=False)),
           1, ["hubu", "bindingVerified=False"])
    case11("席位核验真相源缺席拦截(第11项)", GOOD + inject_section,
           write_truth("truth-no-menxia.json", lambda d: d.update(
               seats=[s for s in d["seats"] if s["slug"] != "menxia"])),
           1, ["menxia", "真相源缺席"])
    corrupt = td / "truth-corrupt.json"
    corrupt.write_text("{不是JSON", encoding="utf-8")
    case11("席位核验真相源损坏拦截(第11项)", GOOD + inject_section,
           corrupt, 1, ["真相源损坏", "fail-closed"])
    case11("席位核验真相源读不到拦截(第11项)", GOOD + inject_section,
           td / "truth-missing.json", 1, ["真相源读不到", "fail-closed"])
    case11("席位核验真相源指纹手改拦截(第11项)", GOOD + inject_section,
           write_truth("truth-tampered.json", seat_mut(
               "hubu", onboarded=False), resign=False),
           1, ["指纹缺失/不符"])
    case11("席位核验合规降级warn放行(第11项)",
           GOOD + degrade + inject_section, hubu_bad, 0,
           ["放行", "席位降级放行 1 席", "hubu"])
    case11("席位核验具名降级warn放行(第11项)",
           GOOD + degrade.replace("hubu", "户部") + inject_section,
           hubu_bad, 0, ["放行", "席位降级放行"])
    for label, line in (
            ("空话冒充", "- 席位降级: hubu 特殊情况需要用人，证据: out/x.md"),
            ("否定冒充", "- 席位降级: hubu 并非未上岗试用，证据: out/x.md"),
            ("已上岗冒充", "- 席位降级: hubu 已上岗试用，证据: out/x.md"),
            ("矛盾冒充", "- 席位降级: hubu 未上岗试用但额度充足，证据: out/x.md"),
            ("无证据", "- 席位降级: hubu 未上岗试用"),
            ("证据占位", "- 席位降级: hubu 未上岗试用，证据: <落盘路径>"),
            ("一行两席", "- 席位降级: hubu menxia 未上岗试用，证据: out/x.md"),
            ("泛称降级", "- 席位降级: 工部 未上岗试用，证据: out/x.md"),
            ("错席降级", "- 席位降级: menxia 未上岗试用，证据: out/x.md")):
        case11(f"席位核验降级{label}拦截(第11项)",
               GOOD + "\n" + line + "\n" + inject_section,
               hubu_bad, 1, ["hubu", "未核实/未上岗"])
    case11("席位核验降级标题冒充拦截(第11项)",
           GOOD + "\n## 席位降级: hubu 未上岗试用，证据: out/x.md\n"
           + inject_section, hubu_bad, 1, ["hubu", "未核实/未上岗"])
    case11("席位核验降级围栏冒充拦截(第11项)",
           GOOD + "\n```\n- 席位降级: hubu 未上岗试用，证据: out/x.md\n```\n"
           + inject_section, hubu_bad, 1, ["hubu", "未核实/未上岗"])
    case11("席位核验降级不覆盖缺席拦截(第11项)",
           GOOD + "\n- 席位降级: menxia 未上岗试用，证据: out/x.md\n"
           + inject_section,
           write_truth("truth-no-menxia2.json", lambda d: d.update(
               seats=[s for s in d["seats"] if s["slug"] != "menxia"])),
           1, ["menxia", "真相源缺席"])
    # 泛称定席：工部注入 gongbu-1，gongbu-1 坏拦、仅 gongbu-2 坏不误拦；
    # 泛称注两席一好一坏无法确定派哪席拦截。
    case11("席位核验泛称注入席坏拦截(第11项)", GOOD + inject_section,
           write_truth("truth-g1-bad.json", seat_mut(
               "gongbu-1", verificationStatus="未核实",
               bindingVerified=False, verifiedAt=None, onboarded=False,
               status="候选未上岗")),
           1, ["gongbu-1", "未核实/未上岗"])
    case11("席位核验泛称未注入席坏不误拦(第11项)", GOOD + inject_section,
           write_truth("truth-g2-bad.json", seat_mut(
               "gongbu-2", verificationStatus="未核实",
               bindingVerified=False, verifiedAt=None, onboarded=False,
               status="候选未上岗")),
           0, ["放行", "席位核验已核"])
    case11("席位核验泛称注两席一坏拦截(第11项)",
           GOOD + make_section(("gongbu-1", "gongbu-2", "bingbu-1",
                                "libu-li2", "xingbu", "hubu", "menxia")),
           write_truth("truth-g2-bad2.json", seat_mut(
               "gongbu-2", verificationStatus="未核实",
               bindingVerified=False, verifiedAt=None, onboarded=False,
               status="候选未上岗")),
           1, ["gongbu-2", "未核实/未上岗"])
    case11("席位核验降级注释冒充拦截(第11项)",
           GOOD + "\n<!-- - 席位降级: hubu 未上岗试用，证据: out/x.md -->\n"
           + inject_section, hubu_bad, 1, ["hubu", "未核实/未上岗"])
    case11("席位核验候选明标降级warn放行(第11项)",
           GOOD + "\n- 席位降级: hubu 候选明标，证据: out/hubu-candidate.md\n"
           + inject_section, hubu_bad, 0, ["放行", "席位降级放行"])
    case11("席位核验泛称无注入定席拦截(第11项)", GOOD, truth_good, 1,
           ["双席泛称", "无法确定派哪一席"])
    case11("席位核验降级缩进代码块冒充拦截(第11项)",
           GOOD + "\n    - 席位降级: hubu 未上岗试用，证据: out/x.md\n"
           + inject_section, hubu_bad, 1, ["hubu", "未核实/未上岗"])
    case11("席位核验降级setext标题冒充拦截(第11项)",
           GOOD + "\n- 席位降级: hubu 未上岗试用，证据: out/x.md\n---\n"
           + inject_section, hubu_bad, 1, ["hubu", "未核实/未上岗"])
    # ---- 刑部审条件1：时效与 verifiedAt 严格口径（与 execution_loop
    # 预检对齐：generatedAt 缺失/不可解析/未来/>26h fail-closed 且
    # 降级不覆盖；verifiedAt 须可解析且不晚于当前，容差 300 秒）----
    def gen_mut(value):
        def f(doc):
            if value is None:
                doc.pop("generatedAt", None)
            else:
                doc["generatedAt"] = value
        return f
    _now_utc = datetime.now(timezone.utc)
    case11("席位核验真相源过期拦截(条件1/探针③)",
           GOOD + inject_section,
           write_truth("truth-stale-2020.json",
                       gen_mut("2020-01-01T00:00:00+08:00")),
           1, ["真相源已过期", "26 小时", "降级不覆盖过期"])
    case11("席位核验真相源过期降级不覆盖拦截(条件1)",
           GOOD + degrade + inject_section,
           write_truth("truth-stale-degrade.json",
                       gen_mut((_now_utc - timedelta(hours=27)).isoformat())),
           1, ["真相源已过期", "降级不覆盖过期"])
    case11("席位核验generatedAt缺失拦截(条件1)",
           GOOD + inject_section,
           write_truth("truth-no-generated.json", gen_mut(None)),
           1, ["generatedAt 缺失/不可解析", "fail-closed"])
    case11("席位核验generatedAt不可解析拦截(条件1)",
           GOOD + inject_section,
           write_truth("truth-garbage-generated.json", gen_mut("garbage")),
           1, ["generatedAt 缺失/不可解析", "garbage"])
    case11("席位核验generatedAt未来拦截(条件1)",
           GOOD + inject_section,
           write_truth("truth-future-generated.json",
                       gen_mut("2999-01-01T00:00:00+08:00")),
           1, ["generatedAt 在未来", "fail-closed"])
    case11("席位核验26小时内真相源不误伤放行(条件1)",
           GOOD + inject_section,
           write_truth("truth-fresh-25h.json",
                       gen_mut((_now_utc - timedelta(hours=25)).isoformat())),
           0, ["放行", "席位核验已核 6 席"])
    case11("席位核验verifiedAt垃圾拦截(条件1/探针①)",
           GOOD + inject_section,
           write_truth("truth-verified-garbage.json",
                       seat_mut("hubu", verifiedAt="garbage")),
           1, ["hubu", "未核实/未上岗", "verifiedAt='garbage'"])
    case11("席位核验verifiedAt未来拦截(条件1/探针②)",
           GOOD + inject_section,
           write_truth("truth-verified-future.json",
                       seat_mut("hubu",
                                verifiedAt="2999-01-01T00:00:00+08:00")),
           1, ["hubu", "未核实/未上岗", "2999"])
    # ---- 检查 12 正反例（2026-12-20 指南落地13）----
    def case12(name, tpl, want, subs, ledger=None, compass=None):
        nonlocal ok
        rc, out = _run_text(tpl, today.isoformat(), agents=agents,
                            seats_dir=seats, ledger_path=ledger,
                            compass_dir=compass)
        good = rc == want and all(x in out for x in subs)
        print(f"[自测] {name}: 期望 {want} 实得 {rc} → {'PASS' if good else 'FAIL'}")
        if not good:
            print(out)
        ok = ok and good

    case12("罗盘指纹一致放行(第12项)", GOOD + inject_section, 0,
           ["放行", "罗盘指纹已核"])
    compass_changed = td / "compass-changed"
    shutil.copytree(compass_dir, compass_changed)
    _soul = compass_changed / "SOUL.md"
    _soul.write_text(_soul.read_text(encoding="utf-8") + "外部改动\n",
                     encoding="utf-8")
    case12("罗盘改文件拦截点名(第12项)", GOOD + inject_section, 1,
           ["罗盘指纹闸（检查12）", "SOUL.md", "指纹不符不领取"],
           compass=compass_changed)
    case12("罗盘降级行不放行拦截(第12项)",
           GOOD + "\n- 罗盘降级: 罗盘不符试用，证据: out/compass.md\n"
           + inject_section, 1, ["SOUL.md", "无降级放行"],
           compass=compass_changed)
    _self_report = (f"\n- 罗盘指纹: {compass_baseline['fingerprint']} "
                    "自报与基准一致\n")
    case12("任务书自报指纹冒充拦截(第12项)",
           GOOD + _self_report + inject_section, 1,
           ["SOUL.md", "指纹不符不领取"], compass=compass_changed)
    from execution_loop import empty_ledger as _empty_ledger
    no_baseline = td / "ledger-no-baseline.json"
    no_baseline.write_text(json.dumps(_empty_ledger(), ensure_ascii=False),
                           encoding="utf-8")
    case12("账本缺罗盘基准拦截(第12项)", GOOD + inject_section, 1,
           ["未登记罗盘基准", "fail-closed"], ledger=no_baseline)
    case12("自报指纹不抵缺基准拦截(第12项)",
           GOOD + _self_report + inject_section, 1,
           ["未登记罗盘基准"], ledger=no_baseline)
    case12("账本读不到罗盘拦截(第12项)", GOOD + inject_section, 1,
           ["承诺账本读不到", "fail-closed"],
           ledger=td / "ledger-missing.json")
    if _old_bindings_env is None:
        os.environ.pop("CONSOLE_SEAT_BINDINGS", None)
    else:
        os.environ["CONSOLE_SEAT_BINDINGS"] = _old_bindings_env
    for _k, _v in (("CONSOLE_LEDGER", _old_ledger_env),
                   ("CONSOLE_COMPASS_DIR", _old_compass_env)):
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v
    print("自测结果：", "全部通过" if ok else "有失败")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description="派活前任务书闸门", add_help=False)
    ap.add_argument("task", nargs="?")
    ap.add_argument("--max-age-days", type=int, default=1)
    ap.add_argument("--today")
    ap.add_argument("--roster", default=os.environ.get("CONSOLE_AGENT_ROSTER",
                      str(BACKEND / "data" / "agent-roster.json")))
    ap.add_argument("--record-dir", default=os.environ.get("CONSOLE_DATA_DIR",
                      str(BACKEND / "data")) + "/receipts")
    ap.add_argument("--seats-dir", default=os.environ.get(
        "CONSOLE_SEATS_DIR", str(BACKEND.parent / "bots")))
    ap.add_argument("--seat-bindings", default=os.environ.get(
        "CONSOLE_SEAT_BINDINGS", str(BACKEND / "data" / "seat-bindings.json")),
        help="席位绑定真相源（检查11只读；缺省 backend/data/seat-bindings.json）")
    ap.add_argument("--ledger", default=os.environ.get(
        "CONSOLE_LEDGER", str(BACKEND / "data" / "commitments.json")),
        help="承诺账本（检查12只读罗盘基准；缺省 backend/data/commitments.json）")
    ap.add_argument("--compass-dir", default=os.environ.get(
        "CONSOLE_COMPASS_DIR", str(Path.home())),
        help="罗盘目录（检查12复算五件；缺省 ~）")
    ap.add_argument("--no-record", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("-h", "--help", action="store_true")
    args = ap.parse_args(argv)
    if args.help:
        print(__doc__)
        return 0
    if args.selftest:
        return _selftest()
    if not args.task:
        print("缺参数：任务书路径（或 --selftest）", file=sys.stderr)
        return 2
    p = Path(args.task).expanduser()
    if not p.is_file():
        print(f"任务书不存在: {p}", file=sys.stderr)
        return 2
    # 默认今天按用户时区 Asia/Shanghai（宿主 VM 可能是 UTC，差一天会误判
    # 额度核对日/注入日期在未来）；--today 可覆写供复现。
    today = date.fromisoformat(args.today) if args.today else today_local()
    agents = load_agent_roster(args.roster)
    return run_check(p, args.max_age_days, today, agents=agents,
                     record_dir=None if args.no_record else args.record_dir,
                     seats_dir=Path(args.seats_dir).expanduser(),
                     seat_bindings_path=args.seat_bindings,
                     ledger_path=args.ledger,
                     compass_dir=Path(args.compass_dir).expanduser())


if __name__ == "__main__":
    sys.exit(main())
