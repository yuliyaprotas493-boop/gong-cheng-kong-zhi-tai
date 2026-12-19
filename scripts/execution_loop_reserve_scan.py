"""execution_loop_reserve_scan.py — execution_loop.py 第四刀抽出的储备扫描簇（外审修复11）。

自 scripts/execution_loop.py 逐字搬移（行为零变化，拆前特征化测试
scripts/test_execution_loop_reserve_scan.py 先锁定现行为）：家族/厂商
规范化、外部条件动作扫描、规范模板白名单判定、建议子项类型。
仅依赖 re、unicodedata 与簇内互调，不反向 import execution_loop，
无循环导入，import 时无副作用。execution_loop import re-export 全部
54 名，原入口与外部 import 路径不变。
已知边界：monkeypatch execution_loop 旧模块名不会影响本模块内部互调
（同前三刀口径）；日后打桩须打本模块路径。
"""
import re
import unicodedata

__all__ = ['_norm_family', '_PROVIDER_ALIASES', '_norm_provider', '_FAMILY_KEY_ALIASES', '_family_key', '_EXT_STRONG_ROOT', '_EXT_WINDOW', '_EXT_SUFFIX', '_EXT_RESULT', '_EXT_INSERT', '_EXTERNAL_PATTERNS', '_EXT_CLAUSE_SEPS', '_EXT_NEGATIONS', '_NEGATION_STATE_WORDS', '_NEGATION_SEMANTIC_RE', '_strip_declaration_spans', '_negation_semantic_after', '_VENDOR_FAMILY_GROUPS', '_SHELL_CHANNELS_UNVERIFIED', '_vendor_family_group', '_NON_GLM_SUBTASK_TYPES', '_RESERVE_SCAN_FIELDS', '_reserve_normalize', '_reserve_scan_text', '_external_action_hit', '_SAFE_SUBTASK_PATTERNS', '_EXTERNAL_DOMAIN_WORDS', '_EXTERNAL_DOMAIN_RE', '_FORBIDDEN_MENTION_RE', '_forbidden_mention_spans', '_semantic_tail_hit', '_DECLARATION_OBJECTS', '_INDEPENDENT_DECLARATION_RE', '_DECLARATION_VETO_MORPHEMES', '_DECLARATION_QUALIFIER_WORDS', '_clause_bounds', '_adjacent_clause_texts', '_qualifier_hit', '_qualifier_around', '_valid_declaration_spans', '_DEPENDENCY_MARKERS', '_DOMAIN_NEGATION_RE', '_domain_mention_negated', '_CANONICAL_TEMPLATE_RE', '_canonical_template_type', '_COMPACT_STRIP_RE', '_reserve_compact_text', '_compact_word', '_COMPACT_QUALIFIER_WORDS', '_COMPACT_DEPENDENCY_MARKERS', '_COMPACT_NEGATION_SEMANTIC_RE', '_compact_scan_reason', '_splittable_whitelist', '_suggested_subtask_types']


def _norm_family(v):
    t = "".join(ch for ch in str(v or "").strip().lower()
                if not ch.isspace() and ch not in "-_/")
    for suf in ("连接", "family", "家族"):
        if t.endswith(suf):
            t = t[: -len(suf)]
    return t


_PROVIDER_ALIASES = {
    "minimax": "minimax", "minimaxcode": "minimax", "minimaxm4": "minimax",
    "glm": "glm", "glm53": "glm", "zai": "glm", "zaiglm": "glm",
    "kimi": "kimi", "kimicode": "kimi",
    "opencodego": "opencode-go", "opencode": "opencode-go",
    "qoder": "qoder", "qodercn": "qoder-cn",
    "zcode": "zcode", "codex": "codex", "codexcli": "codex",
    "antigravity": "antigravity", "agy": "antigravity",
    "geminicli": "gemini-cli", "claudecode": "claude-code",
}


def _norm_provider(v):
    return _PROVIDER_ALIASES.get(_norm_family(v), _norm_family(v))


_FAMILY_KEY_ALIASES = {
    "glm": "glm", "minimax": "minimax", "kimi": "kimi", "codex": "codex",
    "antigravity": "antigravity", "反重力": "antigravity",
    "gemini": "antigravity", "googlegemini": "antigravity",
    "googlegemini（反重力）": "antigravity", "agy": "antigravity",
    "muse": "muse-host", "muse本体": "muse-host", "musehost": "muse-host",
    "claudecode": "claude-code", "geminicli": "gemini-cli",
}


def _family_key(v):
    t = _norm_family(v)
    return _FAMILY_KEY_ALIASES.get(t, _norm_provider(v))


# 目标/下一动作/阻塞原因/验收明示须外部条件才成立的动作：拆
# 子项不得绕过。只扫目标+下一动作+阻塞原因+验收（范围/保留项
# 常写「未推云端」等禁区，扫它会把禁区误判成待办；阻塞原因/
# 验收写明外部条件与目标同义，必须扫）。判定三层（指南落地2
# 返工4，刑部终复核封驳第四次同面后共现收口，不再逐词补表）：
# ①外部模式：强词根后 0–4 字窗口（不跨分句）内出现后/以后/
# 之后/完成/完毕/结束/成功/通过/生效/就绪即命中，任意短插入
# （成功/通过/PR/进去/完等）不再逐个枚举；等/待/须/收到/拿到
# +强词根同判；目的地/人称/英文/额度重置/通道恢复补齐。弱词
# 根（同意/确认）不放窗口、只认人称或等/待/须语境，防误伤。
# ②共现默认不可拆（_splittable_whitelist）：安全子项类型与外
# 部域提及（强词根裸用+状态/决策词+外部域名词+英文域词）在扫
# 描字段中共现即默认不可拆点名共现词——依赖换才/时/一旦/如果
# /拍板/到手等任何说法都不再逐词追。
# ③规范模板唯一 generated 路径（指南落地2返工10收口明示、
# 返工11刑部终复核8后取消否定禁区自由文本 generated 路径、
# 返工12刑部终复核9后规范化扩 C*/M*+compact 第二扫描）：
# 明示只认下一动作经 _reserve_normalize（NFKC+剔 Unicode 类
# 别 C* 全部与 M* 全部，三处扫描与模板判定共用同一函数）后
# 严格全等规范模板「现在可独立做：只读核查/清单重冻/390核
# 验/文档脱敏」且其它字段无未覆盖外部域提及/限定/否定语义/
# 依赖标记（原分句文本与 compact 第二文本双扫，compact 只留
# [a-z0-9\u4e00-\u9fff] 再跑四类检查、只加挡不加豁免，空白
# 字形/分隔符/标点拆已知脏词同判）；自由
# 文本声明与否定禁区自由文本（未推云端只读核查等）一律不算
# 明示默认不可拆明标「非规范模板」，否定禁区提及仅作模板正
# 例其它字段豁免。限定扩全文、尾扫补莫/甭/非/毋与分句末语
# 素及状态子类保留。生成率下降属预期保守代价（一条一模板类
# 型）；候选仍建议-only 派活核对模板属实。
_EXT_STRONG_ROOT = (
    r"(?:部署|上线|发布|发版|上架|切流|灰度|合并|并入|批准|审批|"
    r"审核|授权|点头|登录|上传|推送|同步|付款|支付|充值|续费|"
    r"开通|回复)")
_EXT_WINDOW = r"[^；。，、：:/\n|,;.!?]{0,4}?"
_EXT_SUFFIX = r"(?:以后|之后|后)"
_EXT_RESULT = r"(?:完成|完毕|结束|成功|通过|生效|就绪)"
_EXT_INSERT = (r"(?:了|完|结束|完毕|完成|好|同意|确认|过|上|"
               r"看过|试过|验收|主干|主分支|main|到云端|到远程|"
               r"到线上|到生产|云端|远程|线上|生产|仓库)*")
_EXTERNAL_PATTERNS = tuple(re.compile(pat) for pat in (
    # 强词根+0–4字窗口+后/以后/之后/完成/完毕/结束/成功/通过/
    # 生效/就绪（部署成功后/审批通过后/合并PR后/登录进去以后/
    # 支付完成以后/她回复后/账号开通后/上架后/切流后/灰度后）
    _EXT_STRONG_ROOT + _EXT_WINDOW
    + r"(?:以后|之后|后|完成|完毕|结束|成功|通过|生效|就绪)",
    # 强词根+完/好了（部署完/上线好了，无后缀亦算）
    _EXT_STRONG_ROOT + r"(?:完|好了)(?:了)?" + _EXT_SUFFIX + r"?",
    # 上完线以后（上线词根被插入拆开）/上生产以后
    r"上(?:完|好|了)?(?:线|生产)" + _EXT_INSERT + _EXT_SUFFIX,
    # 等/待/须/收到/拿到(+她/用户/绽)+强词根（等授权/待批准/
    # 须批准/等回复/收到回复后/拿到授权）
    r"(?:等|待|须|收到|拿到)(?:她|用户|绽)?" + _EXT_STRONG_ROOT
    + _EXT_WINDOW + _EXT_SUFFIX + r"?",
    # 弱词根只认等/待/须语境（等同意/等确认；清单确认后不误判）
    r"(?:等|待|须)(?:她|用户|绽)?(?:同意|确认)",
    # 等/待/须+真机（等真机）
    r"(?:等|待|须)(?:她|用户|绽)?真机",
    # 额度重置/通道恢复算外部条件（返工3裁定）：等额度重置后/
    # 通道恢复后/等额度/等通道恢复
    r"额度[^；。，、：:/\n|,;.!?]{0,2}?重置|通道[^；。，、：:/\n|,;.!?]{0,2}?恢复",
    r"(?:等|待|须)(?:额度|通道)(?:重置|恢复)?",
    # 目的地：动作+(到/入/至)+云端/远程/线上/生产/正式环境/
    # 生产环境/服务器/GitHub/仓库/主分支/分支/PR/main（推到
    # GitHub后/上传到服务器以后/发布到生产环境后/更新到云端
    # 以后/发到线上以后/传到云端以后/合并分支后）
    r"(?:同步|推送|推|上传|部署|合并|并入|发布|更新|发|传)"
    r"(?:到|入|至)"
    r"(?:云端|远程|线上|生产环境|正式环境|生产|正式|服务器|"
    r"github|仓库|主分支|分支|pr|main)"
    + _EXT_INSERT + _EXT_SUFFIX + r"?",
    # 无「到」目的地（推云端/同步到云端以后/合并主分支/推仓库）
    r"(?:同步|推送|推|上传|部署|合并|并入)(?:到|入|至)?"
    r"(?:云端|远程|线上|生产|服务器|github|主分支|分支|pr|"
    r"主干|main|仓库)"
    + _EXT_INSERT + _EXT_SUFFIX + r"?",
    # 部署到（裸「部署到」亦为外部动作）
    r"部署到",
    # 正式上线/发布上线/部署上线
    r"(?:正式|发布|部署)上线",
    # 正式版/线上/空间/空间版/云端/正式环境/生产环境+更新
    # （正式版更新后/线上更新后/空间更新后/云端更新后）
    r"(?:正式版|线上|空间版|空间|云端|正式环境|生产环境)更新"
    + _EXT_SUFFIX + r"?",
    # 她/用户/绽+看过/试过/验收/回复/同意/确认/点头/批准/授权/
    # 真机（她回复后/绽看过以后/用户看过后/她试过后/她同意以后）
    r"(?:她|用户|绽)(?:看过|试过|验收|回复|同意|确认|点头|批准|"
    r"授权|真机)" + _EXT_INSERT + _EXT_SUFFIX + r"?",
    # 真机/手机(上)+看完/试完/看过/试过/验收/确认/后（真机看完
    # 以后/真机上看过以后/手机上验收后/真机后）
    r"(?:真机|手机)上?(?:看完|试完|看过|试过|验收|确认)?(?:了)?"
    + _EXT_SUFFIX,
    r"真机(?:验收|看过|试过|确认|看完|试完)",
    # 登录账号/重新登录/用户登录/登进去以后/登上账号以后
    r"登录账号|重新登录|用户登录|登上账号",
    r"登(?:进去|入|上)" + _EXT_INSERT + _EXT_SUFFIX,
    # 换(新/了新/好/了)钥匙/密钥（换新钥匙以后/换了新密钥后）
    r"换(?:了新|新|好|了)?(?:钥匙|密钥)(?:了)?" + _EXT_SUFFIX + r"?",
    # 付(完)款（付完款以后）；裸付款/充值亦为外部动作（原88词）
    r"付(?:完|了)?款(?:了)?" + _EXT_SUFFIX + r"?|充值|付款",
    # 真发后/真回复
    r"真发" + _EXT_SUFFIX + r"|真回复",
    # 英文 deploy/push/merge+0–4字窗口+后/以后（deploy完以后/
    # deploy成功后/push到远程以后）；deployed/merged/pushed/
    # released+后/以后
    r"(?:deploy|push|merge)" + _EXT_WINDOW + _EXT_SUFFIX,
    r"(?:deployed|merged|pushed|released)" + _EXT_SUFFIX,
))
# 分句分隔符：否定不跨分句（；。，、：:/换行| 全认，指南落地2
# 返工2刑部复审封驳：换分隔符不得吞外部条件）。
_EXT_CLAUSE_SEPS = "；。，、：:/\n|,;.!?"
# 否定只认紧邻命中词前（未推云端/禁止推云端/不得推云端/不推
# 云端）；不只是/不难等非紧邻否定不吞；不得不/不能不为双重
# 否定不吞命中（不得不等部署后/不能不等授权后仍为外部条件）。
_EXT_NEGATIONS = ("禁止", "不得", "不能", "不", "未", "勿", "禁")
# 否定语义例外（返工9尾扫补齐，刑部终复核6封驳项2）：提及/
# 命中/声明之后出现否定语义形态任一，否定不覆盖/声明不算明示
# ——「未推云端只读核查，难搞/未上线只读核查，未能进行/不部
# 署只读核查，不通/现在可独立做只读核查，别做/与部署无关只
# 读核查，禁止进行/现在可独立做只读核查，有困难/先搁置/暂
# 停/受阻/卡住了/暂缓进行/有障碍/推迟进行/条件欠缺/
# impossible」语义恰是做不了，不得被否定禁区豁免或明示放行。
# 语义判定结构化为形态类+状态闭类词，不再逐说法补表：任意汉
# 字+不+任意汉字（X不Z，行不通/做不来同判）+分句起头（分隔
# 符后/扫描尾起头）不+任意汉字（，不通/，不成同判）+没/无/
# 未/难/别/勿/禁+任意汉字（没戏/无力/未能/难搞/别做/勿推
# 进/禁止进行同判，与没/无同构泛化）+状态类闭类词（搁置/暂
# 停/停滞/受阻/遇阻/卡住/暂缓/推迟/障碍/阻碍/僵局/瓶颈/欠
# 缺/尚缺/困难等+英文 impossible/cannot/stuck 等）。扫描前剔
# 除有效明示声明片段与否定禁区提及片段（不依赖上线内「不」/
# 与部署无关内「无」/双禁区未推云端，未上线内后一禁区的
# 「未」不自伤，剔除处以分句分隔符占位防跨界拼形；伪明示不
# 剔除、不作盾），跨分句分隔符（；。，、：:/换行|）续看至扫
# 描文本尾，不以安全子项为停点（语义在安全子项之后照判，安
# 全子项写法不作盾）。三处判定（_external_action_hit 外部模
# 式/_domain_mention_negated 共现否定覆盖/_valid_declaration
# _spans 声明后否决）共用同一形态与尾扫；真禁区（未推云端只
# 读核查/禁止推云端清单重冻/不部署只读核查现状/未上线/不登
# 录）尾部无此形态仍豁免。保守误挡明标接受：尾部带未定/难
# 得/别名/禁区/查不改/无误类字样亦挡，生成率下降属预期保守
# 代价，与甲保守口径一致。不宣称状态同义全覆盖。
_NEGATION_STATE_WORDS = (
    "搁置", "暂停", "停滞", "停摆", "受阻", "遇阻", "卡住",
    "卡壳", "暂缓", "推迟", "延后", "延期", "障碍", "阻碍",
    "僵局", "瓶颈", "欠缺", "尚缺", "困难", "难题", "困境",
    "受限", "中断", "中止", "悬置", "挂起", "待定", "堵塞",
    "堵住", "悬着", "黄了", "泡汤", "告吹", "瘫痪", "趴窝",
    "冻住", "停工", "崩了", "挂了", "举步维艰", "干瞪眼",
    "爱莫能助", "是假的", "纯属虚构", "空谈",
    "impossible", "cannot", "can't", "unable", "stuck",
    "postponed", "delayed", "suspended", "onhold", "failed",
    "broken", "unavailable", "notpossible")
_NEGATION_SEMANTIC_RE = re.compile(
    r"[\u4e00-\u9fff]不[\u4e00-\u9fff]"
    r"|(?:^|[；。，、：:/\n|,;.!?])不[\u4e00-\u9fff]"
    r"|[没无未难别勿禁莫甭非毋][\u4e00-\u9fff]"
    r"|[不没未难别勿禁莫甭非毋无](?=[；。，、：:/\n|,;.!?]|$)"
    r"|" + "|".join(re.escape(w) for w in _NEGATION_STATE_WORDS))


def _strip_declaration_spans(text, spans, start=0):
    """text[start:] 剔除 spans 片段（以；占位防跨界拼形）后返回。"""
    parts, prev = [], start
    for s, e in sorted(spans):
        if e <= start or e <= prev:
            continue
        s = max(s, start)
        if s < prev:
            prev = e
            continue
        parts.append(text[prev:s])
        parts.append("；")
        prev = e
    parts.append(text[prev:])
    return "".join(parts)


def _negation_semantic_after(text, end):
    """end 之后（跨分句至文本尾）有无泛化否定语义。

    扫描前剔除有效明示声明片段与否定禁区提及片段
    （_valid_declaration_spans/_semantic_tail_hit 定义在下方，
    调用时已加载；伪明示不剔除、不作盾，双禁区后一禁区的未/
    禁不自伤），不以安全子项为停点（语义在安全子项之后照
    判），保真禁区正例（未推云端只读核查后文处置/验收字样无
    语义形态不误挡）。声明后否决在 _valid_declaration_spans
    内以同一尾扫只查声明之后（右至左逐命中剔除其后有效声明
    片段），不经本函数防递归。"""
    return _semantic_tail_hit(text, end, _valid_declaration_spans(text))
# 厂商家族组键（指南落地2返工，刑部封驳2）：家族按厂商模型线计，
# 同厂商不同通道同组不得配对。只用于候选建议配对判定，不改
# 预检/Rust 判定口径。余通道各组（组键=通道键）。
_VENDOR_FAMILY_GROUPS = {
    "antigravity": "google-gemini", "gemini-cli": "google-gemini",
    "claude-code": "anthropic-claude", "muse-host": "anthropic-claude",
    "qoder": "qoder", "qoder-cn": "qoder",
}
# 壳通道（指南落地2返工2附带项）：zcode 跑 GLM 模型线、
# opencode-go 为多模型壳，背后模型线未核实前不列可用、不参与
# 配对（配对独立性与「不依赖 GLM」均无据），明标原因；绑定
# 真相源带已核模型线后再按模型线组键判，不在此猜。
_SHELL_CHANNELS_UNVERIFIED = {"zcode", "opencode-go"}


def _vendor_family_group(chan):
    key = _family_key(chan) if chan else ""
    return _VENDOR_FAMILY_GROUPS.get(key, key)


_NON_GLM_SUBTASK_TYPES = {
    "只读核查": "只读核对现状/证据/入口并落盘结论，不改生产、不编码",
    "清单重冻": "重冻清单/对账口径并逐项标注差异，不改账本真相",
    "390核验": "390px 视口只读核验布局/溢出/触控并留截图证据",
    "文档脱敏": "文档/仓库文本脱敏核查（路径/密钥/私人信息扫描）",
}


_RESERVE_SCAN_FIELDS = ("目标", "下一动作", "阻塞原因", "验收")


def _reserve_normalize(raw, strip_only=False):
    """储备判定规范化唯一函数（返工11 NFKC+类别剔除、返工12
    刑部终复核9封驳项1扩类别全收）：unicodedata.normalize
    ("NFKC", raw) 后小写，再按 Unicode 类别剔除 C* 全部
    （Cc/Cf/Co/Cn/Cs）与 M* 全部（Mn/Mc/Me）（保守剔除明
    标：扫描判定文本中控制/格式/私用/未赋值/代理与组合记号
    一律剔除，按类别收口不逐字符补表；模板被 C/M 类字符拆
    字/尾随经剔除后认模板，与原 Cf/Mn 同口径明标），分句分
    隔符保留（全角；，：？经 NFKC 折半角同认；换行属 Cc 剔
    除）。外部模式/共现否定覆盖/规范模板其它字段三处扫描文
    本与模板判定同源共用本函数：扫描文本去全部空白
    （strip_only=False，推 云端/deploy 以后同判）；模板判定
    只剔首尾空白、保留内部空白（strip_only=True，内部空格仍
    为近似模板不可拆）。全角/圈字/数学粗体 maybe、零宽与未
    列格式字符（U+2064/U+200E/U+2061 等 Cf）、Mc U+093E/
    Cc U+0000/U+0001/Co U+E000/Cn U+0378/Me 等拆可能/暂
    停/未能/部署/maybe、组合记号 U+0301 拆可能，规范化后
    与已知脏词同判；空白字形（Lo U+3164/U+115F、So
    U+2800）与分隔符/标点拆词由 compact 第二扫描收口（见
    _compact_scan_reason）；全角数字３９０/全角冒号经 NFKC
    折半角照认模板。"""
    text = unicodedata.normalize("NFKC", str(raw or "")).lower()
    text = "".join(ch for ch in text
                   if unicodedata.category(ch)[0] not in ("C", "M"))
    if strip_only:
        return text.strip()
    return "".join(text.split())


def _reserve_scan_text(item):
    raw = "；".join(str(item.get(k) or "")
                    for k in _RESERVE_SCAN_FIELDS)
    return _reserve_normalize(raw)


def _external_action_hit(item):
    """目标/下一动作/阻塞原因/验收含外部条件模式时返回命中文本。

    匹配前去空格并小写（推 云端/部署 后/deploy 以后同判）；
    字段间以分句分隔符拼接，否定不跨字段/分句。否定只认同
    分句内紧邻命中词前的未/不/勿/禁止/不得/不能/禁，且
    不得不/不能不双重否定不吞命中。逐个命中判定：前一命中
    被否定吞掉时继续看后一命中（未等授权…等授权后登记）。
    范围/保留项不扫（禁区表述不误判成待办）。"""
    text = _reserve_scan_text(item)
    hits = []
    for pat in _EXTERNAL_PATTERNS:
        for m in pat.finditer(text):
            hits.append((m.start(), m.end(), m.group()))
    # 左most优先；同起点长命中优先（等授权后胜等授权），原因点名更准
    hits.sort(key=lambda h: (h[0], -(h[1] - h[0])))
    for start, end, word in hits:
        clause_start = max(text.rfind(sep, 0, start)
                           for sep in _EXT_CLAUSE_SEPS) + 1
        before = text[clause_start:start]
        if before.endswith(("不得不", "不能不")):
            return word
        if not any(before.endswith(n) for n in _EXT_NEGATIONS):
            return word
        # 否定语义/限定例外（返工9，刑部终复核6）：命中后跨分
        # 句尾扫（至文本尾，剔除有效声明与禁区提及片段后扫，
        # 不以安全子项为停点）出现泛化语义形态（X不Z/分句起
        # 头不Z/没无未难别勿禁+汉字/状态闭类词），或命中分句
        # 及紧邻前后分句有限定闭类词（疑问/推测/传闻假设/程
        # 度/非现在意愿/英文，与声明同口径）时否定不吞——
        # 「未推云端只读核查，难搞/未上线只读核查，未能进行/
        # 可能未推云端只读核查」语义恰是必须做外部动作或禁区
        # 未明示。真禁区尾部干净且无限定照吞。
        if _negation_semantic_after(text, end):
            return word
        if _qualifier_around(text, start, end):
            return word
        continue
    return None


# 保守白名单+共现默认不可拆+规范模板唯一路径（指南落地2返
# 工11）：generated 只认规范模板一条路（下一动作严格全等且其
# 它字段干净），否定禁区自由文本 generated 路径已取消、禁区
# 提及仅作其它字段豁免（全部提及均在否定禁区内才豁免，限定
# 全文/尾扫语素状态三处共用）；自由文本声明与否定自由文本均
# 不算明示，任一提及未被否定覆盖即共现不可拆点名共现词。依
# 赖标记表为第二层。模式不宣称同义变体全覆盖，候选仍建议-
# only 派活核对。
_SAFE_SUBTASK_PATTERNS = (
    ("只读核查", re.compile(r"只读(?:核查|核对|盘点|采样|核验|验证)")),
    ("清单重冻", re.compile(
        r"清单(?:重冻|核查|核对|盘点|对账)|重冻清单|"
        r"(?:账本|名册)对账")),
    ("390核验", re.compile(r"390(?:px)?(?:核验|核查|验证|检查)")),
    ("文档脱敏", re.compile(r"文档脱敏|脱敏(?:核查|扫描|检查)|隐私扫描")),
)
# 外部域提及：强词根裸用（不再要求后/完成/成功等后缀）+状态/
# 决策词+外部域名词+英文域词。长词在前防短词先吞（空间版先于
# 空间类、推送先于推类、deployment 先于 deploy）。
_EXTERNAL_DOMAIN_WORDS = (
    # 强词根裸用
    "部署", "上线", "发布", "发版", "上架", "切流", "灰度", "合并",
    "并入", "批准", "审批", "审核", "授权", "点头", "登录", "上传",
    "推送", "同步", "付款", "支付", "充值", "续费", "开通", "回复",
    # 状态/决策词
    "拍板", "定夺", "批复", "看完", "试完", "到手", "到位", "切过去",
    "弄好", "能登", "回来", "通了", "发出去", "定下来", "到账",
    # 外部域名词
    "正式环境", "生产环境", "空间版", "正式版", "真机", "手机",
    "云端", "服务器", "新版", "额度", "通道", "钥匙", "密钥",
    "账号", "名单",
    # 英文域词
    "deployment", "deployed", "deploy", "approval", "approved",
    "approve", "pending", "awaiting", "blocked", "released",
    "release", "merged", "merge", "pushed", "push",
)
_EXTERNAL_DOMAIN_RE = re.compile("|".join(
    re.escape(w) for w in sorted(_EXTERNAL_DOMAIN_WORDS,
                                 key=len, reverse=True)))
# 否定禁区提及片段（返工9尾扫防自伤）：否定+可选动作动词+外
# 部域词（未推云端/禁止推云端/不部署/未上线/不登录）。尾扫
# 前剔除之，双禁区（未推云端，未上线只读核查）后一禁区的
# 未/禁不误伤前一提及/声明；未能上线（未后非域词）/禁止进
# 行（进行非域词）不剔除，照被尾扫语素判。剔除只防自伤，不
# 作盾：片段外语义（行不通/难搞/暂停等）照判。
_FORBIDDEN_MENTION_RE = re.compile(
    r"(?:禁止|不得|不能|不|未|勿|禁)"
    r"(?:推送|推|上传|同步|部署|发布|上线|发|传)?(?:"
    + "|".join(re.escape(w) for w in sorted(
        _EXTERNAL_DOMAIN_WORDS, key=len, reverse=True)) + r")")


def _forbidden_mention_spans(text):
    return [(m.start(), m.end())
            for m in _FORBIDDEN_MENTION_RE.finditer(text)]


def _semantic_tail_hit(text, start, valid_spans):
    """start 后尾扫共用判定（三处共用，返工9）：剔除有效声明
    与否定禁区提及片段（；占位防跨界拼形）后查泛化语义形态
    +状态闭类词，跨分句至文本尾、不以安全子项为停点。"""
    tail = _strip_declaration_spans(
        text, list(valid_spans) + _forbidden_mention_spans(text),
        start)
    return bool(_NEGATION_SEMANTIC_RE.search(tail))


# 明示独立声明：有效命中片段从共现/依赖扫描中剔除后，余文仍
# 有外部域提及或依赖标记照样不可拆（与部署无关+上线时只读核查
# 仍挡）；声明本身含的依赖字样（不依赖上线）不自挡。一票否决
# 守卫（返工9，刑部终复核6封驳项1）：逐命中判定（右至左，保
# 逐命中不吞真明示与双声明），任一成立即该命中不算明示且不得
# 从余文剔除——①限定检查扩到声明分句+紧邻前/后非空分句任
# 一处出现限定闭类词（前分句不再要求独占：可能吧/情况也许会
# 变，与部署无关照挡；后分句不确定照挡：与部署无关只读核查，
# 未必/可能有变照挡；同分句照挡：是否与部署无关/与部署无关
# 吗/现在可独立做只读核查？/据称可独立做/理论上可独立做/将
# 来可独立做/maybe可独立做照挡）。限定闭类词按词类补齐非逐
# 说法补表：疑问（是否/能否/可否/是不是/会不会/吗/？/?）、
# 推测情态（可能/也许/或许/兴许/大概/恐怕/疑似/应该+未必/
# 不见得/不好说/难以/难说/难讲/说不准/存疑/谁知道/似乎/好
# 像/看似/貌似/仿佛/想必/估计/多半/八成/怕是等）、传闻假设
# （据称/号称/自称/声称/宣称/所谓/听说/据说/假设/假定/设想
# 等）、程度限定（理论上/原则上/名义上/表面上/基本/大体/几
# 乎/算是/姑且等）、非现在/意愿（将来/曾经/以前/原先/迟早/
# 终将/预计/预期/有望/争取/打算/希望/但愿等）、英文（maybe/
# perhaps/probably/possibly/likely/seem 等）。只查限定词类、
# 不查否定语素全表于紧邻分句，保逐命中正例（现在不可独立
# 做，但与部署无关只读核查现状：前分句无限定词照认）与双声
# 明正例（同分句/紧邻分句声明片段剔除后无限定照认）。否定
# 禁区路径同口径：提及分句/紧邻分句有限定词时禁区不算全覆
# 盖（可能未推云端类照挡），真禁区无限定照豁免。②声明同分
# 句余文（剔除声明片段与安全子项类型词）含否定语素（不/没/
# 未/非/难/别/勿/禁/无）；③声明后紧跟不/没/未/难/别/勿/禁
# 起头；④声明后跨分句至扫描文本尾尾扫（剔除其后有效声明与
# 禁区提及片段，与两处否定判定共用泛化语义形态+状态闭类
# 词）出现否定语义（现在可独立做只读核查，未能进行/难搞/不
# 通/别做/禁止进行/有困难/先搁置/暂停/受阻/impossible 照
# 挡）——只查声明之后不查之前，保逐命中与双声明正例（现在
# 可独立做不依赖上线只读核查：其后有效声明剔除后无语义照
# 认）。不依赖上线内「不」/与部署无关内「无」随片段剔除不误
# 伤；真明示三处分句无限定、余文干净、声明后无语义照认。同
# 分句真禁区+明示（不推云端现在可独立做）声明被否决时靠否
# 定禁区全覆盖路径判，保守误挡（紧邻分句带希望/基本、尾部
# 带未定/难得/别名类字样）明标接受、生成率下降属预期。不宣
# 称限定/状态同义全覆盖。
_DECLARATION_OBJECTS = (
    r"(?:部署|上线|发布|发版|上架|合并|推送|同步|登录|云端|"
    r"线上|生产|正式服|正式版|空间版|服务器|真机|手机|授权|"
    r"批准|审批|外部条件|额度|通道|账号|密钥|钥匙|名单|合同)")
_INDEPENDENT_DECLARATION_RE = re.compile(
    r"与" + _DECLARATION_OBJECTS + r"无关"
    + r"|不依赖" + _DECLARATION_OBJECTS
    + r"|(?:部署|上线|发布|发版|推云端|上传云端|上生产|授权|"
      r"批准|登录|合并|真机|云端)前可独立(?:做|进行|完成)?"
    + r"|(?:现在|现|当前|此刻)(?:就)?可独立(?:做|进行|完成)?"
    + r"|可独立(?:做|进行|完成)|独立(?:可做|进行|完成)")
_DECLARATION_VETO_MORPHEMES = "不没未非难别勿禁无"
# 限定闭类词（返工9）：声明/提及分句+紧邻前后分句任一含任一
# 即否决明示/禁区全覆盖。按词类分组，非逐说法补表。
_DECLARATION_QUALIFIER_WORDS = (
    # 疑问
    "是否", "能否", "可否", "是不是", "会不会", "吗", "？", "?",
    # 推测情态
    "可能", "也许", "或许", "兴许", "大概", "恐怕", "疑似",
    "应该", "未必", "不见得", "不好说", "难以", "难说", "难讲",
    "说不准", "说不好", "说不定", "不一定", "存疑", "谁知道",
    "似乎", "好像", "看似", "貌似", "仿佛", "想必", "估计",
    "多半", "八成", "怕是", "莫非", "难道", "大约", "差不多",
    "怀疑", "猜测", "推测", "说不上", "算不上", "不能说",
    # 传闻假设
    "据称", "号称", "自称", "声称", "宣称", "所谓", "听说",
    "据说", "据传", "传闻", "假设", "假定", "设想", "假如",
    "如果", "若是", "倘若", "万一",
    # 程度限定
    "理论上", "原则上", "名义上", "表面上", "形式上", "基本",
    "大体", "大抵", "几乎", "算是", "姑且", "勉强", "大致",
    "某种程度上", "一定程度上",
    # 非现在/意愿
    "将来", "未来", "今后", "曾经", "以前", "原先", "过去",
    "以往", "从前", "迟早", "终将", "预计", "预期", "有望",
    "争取", "打算", "希望", "但愿", "想要", "愿意", "力争",
    "计划", "预定",
    # 推测/传闻/假设/情态/临时/非现在补齐（返工10，终复核7）
    "十有八九", "没准", "指不定", "保不齐", "大概率", "据悉",
    "传言", "他说", "有人说", "要是", "假使", "假若", "设若",
    "应当", "按理", "看来", "感觉", "暂时", "暂且", "改天",
    "此前", "当初", "总体上", "某种意义上", "口头上", "日后",
    "吧", "呢",
    # 英文（扫描文本已规范化小写去空格，子串判）
    "maybe", "perhaps", "probably", "possibly", "likely",
    "tentatively", "conditionally", "unclear", "assuming",
    "seem", "apparently", "presumably", "supposedly",
    "allegedly", "reportedly", "hypothetically",
    "theoretically", "basically", "almost", "nearly",
    "hopefully", "eventually")


def _clause_bounds(text, start, end):
    clause_start = max(text.rfind(sep, 0, start)
                       for sep in _EXT_CLAUSE_SEPS) + 1
    ends = [i for i in (text.find(sep, end)
                        for sep in _EXT_CLAUSE_SEPS) if i != -1]
    return clause_start, (min(ends) if ends else len(text))


def _adjacent_clause_texts(text, clause_start, clause_end):
    """紧邻前/后非空分句文本（跳过空分句/字段占位）。"""
    out = []
    end = clause_start - 1
    while end >= 0:
        start = max(text.rfind(sep, 0, end)
                    for sep in _EXT_CLAUSE_SEPS) + 1
        if text[start:end]:
            out.append(text[start:end])
            break
        end = start - 1
    start = clause_end + 1
    while start <= len(text):
        ends = [i for i in (text.find(sep, start)
                            for sep in _EXT_CLAUSE_SEPS) if i != -1]
        end = min(ends) if ends else len(text)
        if text[start:end]:
            out.append(text[start:end])
            break
        if end >= len(text):
            break
        start = end + 1
    return out


def _qualifier_hit(segment):
    """分句片段（剔除声明片段与安全子项类型词后）有限定词否。

    剔除声明片段保双声明（紧邻分句是另一声明时不自伤）；限
    定词在声明外（可能与部署无关剔除后剩可能）照判。"""
    rest = _INDEPENDENT_DECLARATION_RE.sub("", segment)
    for _t, pat in _SAFE_SUBTASK_PATTERNS:
        rest = pat.sub("", rest)
    return any(w in rest for w in _DECLARATION_QUALIFIER_WORDS)


def _qualifier_around(text, start, end):
    """扫描文本全文任一分句有限定词否（返工10，终复核7封驳项1：
    限定隔填充句/重复洗白照挡，不再只查紧邻分句）。

    否定禁区提及/外部命中/规范模板其它字段共用同口径；只查
    限定词类，声明/安全子项片段剔除后判（_qualifier_hit）。
    保守误挡明标接受：其它字段带希望/基本/吧/呢类字样亦挡，
    生成率下降属预期。start/end 保留签名兼容三处调用。"""
    return _qualifier_hit(text)


def _valid_declaration_spans(text):
    """逐命中过一票否决守卫的明示声明片段 [(start, end), …]。

    右至左逐命中判定（其后有效声明先定，声明后尾扫剔除之，
    双声明不互伤）：声明分句+紧邻前后分句有限定闭类词（前分
    句不要求独占、后分句照查）、同分句余文含否定语素、声明
    后紧跟否定语素起头、或声明后跨分句至文本尾尾扫（剔除其
    后有效声明与禁区提及片段）出现泛化否定语义/状态词，任一
    成立该命中不入列、不从余文剔除（是否与部署无关/可能吧，
    与部署无关/与部署无关只读核查，未必/将来可独立做/现在可
    独立做只读核查，未能进行等伪明示）；真明示三处分句无限
    定、余文干净且声明后无语义照常入列。尾扫只查声明之后不
    查之前，一处伪明示不吞另一分句真明示（前分句无限定词
    时）。"""
    matches = list(_INDEPENDENT_DECLARATION_RE.finditer(text))
    spans = []
    for m in reversed(matches):
        if text[m.end():].startswith(
                ("不", "没", "未", "难", "别", "勿", "禁")):
            continue
        if _qualifier_around(text, m.start(), m.end()):
            continue
        clause_start, clause_end = _clause_bounds(
            text, m.start(), m.end())
        parts, prev = [], clause_start
        for other in matches:
            if (clause_start <= other.start()
                    and other.end() <= clause_end
                    and other.start() >= prev):
                parts.append(text[prev:other.start()])
                prev = other.end()
        parts.append(text[prev:clause_end])
        remainder = "".join(parts)
        for _t, pat in _SAFE_SUBTASK_PATTERNS:
            remainder = pat.sub("", remainder)
        if any(ch in remainder for ch in _DECLARATION_VETO_MORPHEMES):
            continue
        if _semantic_tail_hit(text, m.end(), spans):
            continue
        spans.append((m.start(), m.end()))
    return sorted(spans)


# 依赖标记第二层：补齐才/届时/到时/一旦/如果/若/假如/前提/取
# 决于/卡在/阻塞在/尚未/还没/明日/今晚/下周/预定/计划/upon/
# when/pending/awaiting/post-（时/就/没单字不入表，靠共现）。
_DEPENDENCY_MARKERS = (
    "以后", "之后", "才能", "方可", "取决于", "阻塞在", "假如",
    "如果", "前提", "卡在", "尚未", "还没", "届时", "到时",
    "一旦", "明日", "明天", "今晚", "下周", "预定", "计划",
    "依赖", "前置", "完成", "完毕", "成功", "通过", "生效",
    "就绪", "收到", "拿到", "接着", "awaiting", "pending",
    "after", "once", "upon", "when", "post-",
    "后", "等", "待", "须", "需", "再", "才", "若")
# 否定禁区覆盖：提及紧邻前为否定（不部署/未上线），或否定+动
# 作动词（未推云端/禁止推云端/不得推云端/不推云端）；不得不/
# 不能不双重否定不覆盖，提及后跨分句尾扫（至文本尾，剔除有效
# 明示声明与禁区提及片段后扫，不以安全子项为停点）出现泛化否
# 定语义形态+状态闭类词（X不Z/分句起头不Z/没无未难别勿禁+
# 汉字/搁置暂停受阻卡住暂缓障碍推迟欠缺困难等）时否定不覆
# 盖（未推云端只读核查，难搞/未上线只读核查，未能进行/不部
# 署只读核查，不通/未推云端只读核查，暂停语义恰是必须做），
# 提及分句+紧邻前后分句有限定闭类词时亦不覆盖（可能未推云
# 端/未上线只读核查，也许类禁区未明示，与声明同口径返工9），
# 与外部模式判定、声明后否决三处共用同一尾扫与限定检查。真
# 禁区尾部干净且三处分句无限定照覆盖，双禁区后一禁区剔除防
# 自伤（未推云端，未上线只读核查照认）。
_DOMAIN_NEGATION_RE = re.compile(
    r"(?:禁止|不得|不能|不|未|勿|禁)"
    r"(?:推送|推|上传|同步|部署|发布|上线|发|传)?$")


def _domain_mention_negated(text, start, end):
    clause_start = max(text.rfind(sep, 0, start)
                       for sep in _EXT_CLAUSE_SEPS) + 1
    before = text[clause_start:start]
    if before.endswith(("不得不", "不能不")):
        return False
    if not _DOMAIN_NEGATION_RE.search(before):
        return False
    if _negation_semantic_after(text, end):
        return False
    if _qualifier_around(text, start, end):
        return False
    return True


# 规范模板唯一 generated 路径（指南落地2返工11，刑部终复核8
# 封驳项1按改法(a)取消否定禁区自由文本 generated 路径；返工
# 12刑部终复核9规范化扩 C*/M*+compact 第二扫描）：明示独立
# 声明只认下一动作字段经 _reserve_normalize（NFKC+剔 C* 全
# 部与 M* 全部、首尾空白剔除，内部多字/限定/重复一律不算，
# C/M 类拆模板字/尾随剔除后认模板明标）后与模板
# 严格全等 ^现在可独立做[:：](只读核查|清单重冻|390核验|文档
# 脱敏)$，且目标/阻塞原因/验收无未覆盖外部域提及（否定禁区内
# 提及除外，见下）/限定/否定语义/依赖标记。自由文本声明（与
# 部署无关/不依赖上线/部署前可独立做/现在可独立做只读核查等）
# 与否定禁区自由文本（未推云端只读核查/禁止推云端清单重冻/不
# 部署只读核查现状等）一律不算明示、默认不可拆明标「非规范模
# 板」——机器不再从自由文本猜独立性，限定/状态/伪装同义尾巴
# （凉了/已取消/假装/估摸着等）枚举循环在两条自由文本路径一
# 并终结，不再逐说法补表。否定禁区提及只保留其它字段豁免作
# 用：模板正例目标/阻塞写未推云端等禁区提及不误挡（全部提及
# 均在否定禁区内才豁免，任一未覆盖即共现不可拆），但禁区全
# 覆盖本身不再生成候选。生成率代价明标：一条只认一个模板子
# 项类型、旧自由文本明示与否定自由文本与多类型并写不再生成，
# 派活方须按模板填写下一动作（禁区信息可写目标，不影响模板
# 判定）；候选仍建议-only，模板属实须派活方核对。
_CANONICAL_TEMPLATE_RE = re.compile(
    r"^现在可独立做[:：](只读核查|清单重冻|390核验|文档脱敏)$")


def _canonical_template_type(item):
    """下一动作规范化后严格全等规范模板时返回子项类型，否则 None。

    与扫描文本共用 _reserve_normalize（NFKC+剔 C*/M* 全部类
    别），只剔首尾空白、不去内部空白、不容多字/限定/重复/尾
    随标点（近似模板不可拆）；全角冒号/数字经 NFKC 折半角照
    认、零宽与 C/M 类字符拆模板字/尾随剔除后照认明标。"""
    normalized = _reserve_normalize(item.get("下一动作"),
                                    strip_only=True)
    m = _CANONICAL_TEMPLATE_RE.match(normalized)
    return m.group(1) if m else None


# compact 第二扫描文本（指南落地2返工12，刑部终复核9封驳项1
# 改法②）：规范化后扫描文本只保留已知词脚本集
# [a-z0-9\u4e00-\u9fff]（限定/否定语义状态词/外部域词/依赖
# 标记的全部已知词均在此集内，含标点的已知词 can't/post-/
# ？按同一 compact 变换 cant/post/剔除后判），在 compact 文
# 本上再跑限定词/否定语义/外部域提及（含 compact 内否定禁
# 区覆盖判定，保未推云端等真禁区正例不误挡）/依赖标记检
# 查，任一命中即不可拆点名。原分句文本保留作外部模式/否定
# 作用域/分句语素判定，compact 只加挡不加豁免：compact 内
# 禁区覆盖只防 compact 误挡真禁区正例，原文本已挡者（未。推
# 云端等标点拆禁区）不因 compact 覆盖而放行。空白字形
# （Lo U+3164/U+115F、So U+2800）、分隔符、标点、符号插入
# 拆已知脏词（可。能/may-be/m.a.y.b.e/暂|停/部·署/未*能/
# 莫#推进）在 compact 中全部塌缩、已知词同判，不逐字符/逐
# 标点补表。compact 守规范模板唯一 generated 出口
# （_splittable_whitelist 放行前最后一查；非模板/共现/依赖
# 等既有挡不经 compact 解除），故全部 generated 均过双扫。
# 跨字段/跨分句拼形（如阻塞末「可」+验收首「能」）保守误挡
# 明标接受、生成率代价同既有口径。不宣称表外同义全覆盖。
_COMPACT_STRIP_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]")


def _reserve_compact_text(text):
    return _COMPACT_STRIP_RE.sub("", text)


def _compact_word(word):
    return _reserve_compact_text(word.lower())


_COMPACT_QUALIFIER_WORDS = tuple(
    w for w in (_compact_word(w)
                for w in _DECLARATION_QUALIFIER_WORDS) if w)
_COMPACT_DEPENDENCY_MARKERS = tuple(
    w for w in (_compact_word(w) for w in _DEPENDENCY_MARKERS)
    if w)
_COMPACT_NEGATION_SEMANTIC_RE = re.compile(
    r"[\u4e00-\u9fff]不[\u4e00-\u9fff]"
    r"|(?:^|[；。，、：:/\n|,;.!?])不[\u4e00-\u9fff]"
    r"|[没无未难别勿禁莫甭非毋][\u4e00-\u9fff]"
    r"|[不没未难别勿禁莫甭非毋无](?=[；。，、：:/\n|,;.!?]|$)"
    r"|" + "|".join(re.escape(_compact_word(w))
                    for w in _NEGATION_STATE_WORDS
                    if _compact_word(w)))


def _compact_scan_reason(text, safe):
    """compact 第二文本四类检查，命中返回不可拆原因，否则 None。

    只加挡不加豁免：调用方在规范模板原文本四类检查全过、放
    行前调用；compact 未命中不解除任何既有挡。否定语义扫前
    剔除 compact 内有效声明与否定禁区提及片段（；占位防跨界
    拼形，与原文本尾扫同口径），域提及逐个判 compact 内否定
    禁区覆盖（_domain_mention_negated 同函数，含 compact 内
    尾扫语义与全文限定），真禁区正例（未推云端写目标/阻塞）
    不误挡。"""
    compact = _reserve_compact_text(text)
    rest = _INDEPENDENT_DECLARATION_RE.sub("", compact)
    for _t, pat in _SAFE_SUBTASK_PATTERNS:
        rest = pat.sub("", rest)
    word = next((w for w in _COMPACT_QUALIFIER_WORDS
                 if w in rest), None)
    if word:
        return (f"含限定词「{word}」不可拆：compact 第二文本"
                "（只留 [a-z0-9\\u4e00-\\u9fff]）检出限定/推测/"
                "传闻/非现在语义，空白字形/分隔符/标点插入拆限"
                "定词与明写同判，规范模板不覆盖限定，默认不可"
                "拆；清掉限定说法后再判")
    tail = _strip_declaration_spans(
        compact, _valid_declaration_spans(compact)
        + _forbidden_mention_spans(compact), 0)
    if _COMPACT_NEGATION_SEMANTIC_RE.search(tail):
        return ("含否定语义不可拆：compact 第二文本（只留 "
                "[a-z0-9\\u4e00-\\u9fff]）检出做不了/受阻/暂停类"
                "否定语义，空白字形/分隔符/标点插入拆否定语义"
                "词与明写同判，规范模板不覆盖否定语义，默认不"
                "可拆；清掉否定语义或外部条件闭环后再判")
    mentions = [(m.start(), m.end(), m.group())
                for m in _EXTERNAL_DOMAIN_RE.finditer(compact)]
    uncovered = [w for s_, e_, w in mentions
                 if not _domain_mention_negated(compact, s_, e_)]
    if uncovered:
        words = "、".join(dict.fromkeys(uncovered))
        return (f"共现默认不可拆：安全子项类型"
                f"（{'/'.join(safe)}）与外部域提及「{words}」在 "
                "compact 第二文本（只留 [a-z0-9\\u4e00-\\u9fff]）"
                "中共现且未全在否定禁区内，空白字形/分隔符/标"
                "点插入拆外部域词与明写同判，默认按被外部条件"
                "限定判不可拆，子项不得绕未闭环条件；其它字段"
                "清掉提及或外部条件闭环后再判")
    found = [(compact.find(m), m)
             for m in _COMPACT_DEPENDENCY_MARKERS if m in compact]
    if found:
        _pos, marker = min(found, key=lambda x: (x[0], -len(x[1])))
        return (f"含依赖标记「{marker}」不可拆：compact 第二文"
                "本（只留 [a-z0-9\\u4e00-\\u9fff]）检出依赖标记，"
                "空白字形/分隔符/标点插入拆依赖标记与明写同判，"
                "保守白名单默认不可拆，子项不得绕未闭环条件")
    return None


def _splittable_whitelist(item):
    """规范模板唯一路径判定：返回 (safe_types, reason)。

    generated 只认规范模板一条路（返工11取消否定禁区自由文本
    generated 路径）：下一动作严格全等模板且目标/阻塞原因/验
    收无未覆盖外部域提及/限定/否定语义/依赖标记，建议子项只
    给模板类型。否定禁区提及仅作其它字段豁免（模板+未推云端
    写进目标/阻塞不误挡），禁区全覆盖本身不生成。自由文本声
    明与否定自由文本一律不算明示，非规范模板默认不可拆明标
    「非规范模板/缺明示独立声明」。外部模式命中由候选判定先
    查，本函数不重复判。共现/依赖标记原因优先点名（既有具名
    原因不回归），非模板时原因尾部同标非规范模板。"""
    text = _reserve_scan_text(item)
    template_type = _canonical_template_type(item)
    safe = [t for t, pat in _SAFE_SUBTASK_PATTERNS if pat.search(text)]
    if template_type and template_type not in safe:
        safe = [template_type] + safe
    if not safe:
        return [], ("保守白名单未命中不可拆（非规范模板）：目标/"
                    "下一动作/阻塞原因/验收未明确含安全子项类型"
                    "（只读核查/清单重冻/390核验/文档脱敏），默认"
                    "不可拆，generated 假储备宁缺毋滥；下一动作按"
                    "规范模板填「现在可独立做：只读核查」等后再判")
    mentions = [(m.start(), m.end(), m.group())
                for m in _EXTERNAL_DOMAIN_RE.finditer(text)]
    uncovered = [w for s_, e_, w in mentions
                 if not _domain_mention_negated(text, s_, e_)]
    if uncovered:
        words = "、".join(dict.fromkeys(uncovered))
        return safe, (f"共现默认不可拆：安全子项类型"
                      f"（{'/'.join(safe)}）与外部域提及「{words}」"
                      "在目标/下一动作/阻塞原因/验收中共现，提及未"
                      "全在否定禁区内（自由文本声明不算明示、规范"
                      "模板不覆盖其它字段提及），默认按被外部条件"
                      "限定判不可拆，子项不得绕未闭环条件；其它字"
                      "段清掉提及或外部条件闭环后再判"
                      + ("" if template_type else
                         "（非规范模板：下一动作未严格等于规范"
                         "模板，自由文本声明与否定禁区自由文本均"
                         "不算明示）"))
    # 自由文本声明子串（仅作原因优先：非规范模板点名，不让余文
    # 依赖标记抢先，如无法独立完成类；声明本身不算明示不剔除）
    has_free_declaration = bool(
        _INDEPENDENT_DECLARATION_RE.search(text))
    noncanonical_reason = (
        f"非规范模板不可拆：条目虽明确含安全子项类型"
        f"（{'/'.join(safe)}），但下一动作未严格等于规范模板"
        "「现在可独立做：只读核查/清单重冻/390核验/文档脱敏」"
        "之一，缺明示独立声明（自由文本声明与部署无关/不依赖"
        "上线/现在可独立做、否定禁区自由文本未推云端只读核查"
        "等一律不算明示，generated 只认规范模板一条路）；默认"
        "不可拆，派活方按规范模板填写下一动作且目标/阻塞原因/"
        "验收清掉未覆盖外部域提及/限定/否定语义后再判")
    if has_free_declaration and not template_type:
        return safe, noncanonical_reason
    found = [(text.find(m), m) for m in _DEPENDENCY_MARKERS
             if m in text]
    if found:
        _pos, marker = min(found, key=lambda x: (x[0], -len(x[1])))
        return safe, (f"含依赖标记「{marker}」不可拆：条目虽明确含"
                      f"安全子项类型（{'/'.join(safe)}），但目标/下一"
                      "动作/阻塞原因/验收带依赖标记（后/等/待/须/"
                      "需/才能/方可/才/如果/前提/尚未/明日/upon/"
                      "when 等），保守白名单默认不可拆，子项不得绕"
                      "未闭环条件"
                      + ("" if template_type else
                         "（非规范模板：下一动作未严格等于规范"
                         "模板）"))
    if not template_type:
        return safe, noncanonical_reason
    # 规范模板仍须全文干净：限定词（全文任一分句，隔句/重复洗
    # 白照挡）或否定语义（剔除否定禁区提及与声明片段防自伤后
    # 扫，莫/甭/非/毋/分句末语素/状态子类同判）任一命中即不
    # 可拆——模板不作整条放行证，否定禁区提及豁免不覆盖限定/
    # 否定语义。
    if _qualifier_hit(text):
        word = next((w for w in _DECLARATION_QUALIFIER_WORDS
                     if w in _INDEPENDENT_DECLARATION_RE.sub("", text)),
                    "限定")
        return safe, (f"含限定词「{word}」不可拆：目标/阻塞原因/验收"
                      "带限定/推测/传闻/非现在语义，规范模板不覆盖"
                      "限定，默认不可拆；清掉限定说法后再判")
    tail = _strip_declaration_spans(
        text, _valid_declaration_spans(text)
        + _forbidden_mention_spans(text), 0)
    if _NEGATION_SEMANTIC_RE.search(tail):
        return safe, ("含否定语义不可拆：目标/阻塞原因/验收带做不"
                      "了/受阻/暂停类否定语义，规范模板不覆盖否定"
                      "语义，默认不可拆；清掉否定语义或外部条件闭"
                      "环后再判")
    # compact 第二扫描（返工12，刑部终复核9）：原分句文本四类
    # 检查全过后、放行前再跑 compact 文本限定/否定语义/域提
    # 及（含 compact 内禁区覆盖）/依赖标记，只加挡不加豁免，
    # 空白字形/分隔符/标点拆已知脏词同判；compact 未命中不解
    # 除任何既有挡。
    compact_reason = _compact_scan_reason(text, safe)
    if compact_reason:
        return safe, compact_reason
    return [template_type], ""

def _suggested_subtask_types(safe_types):
    # 建议子项只给条目明确写出的安全子项类型（保守白名单），
    # 不再按界面/文档/清单等关键词猜型、更不恒加只读核查凑型。
    return [{"type": t, "scope": _NON_GLM_SUBTASK_TYPES[t],
             "depends_on_glm_coding": False} for t in safe_types]
