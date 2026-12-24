"""Deny-only checks on owner text. No match is never an execution grant.

This checks the current original input, not attachments or a model paraphrase.
A correction or a future condition needs a new, unambiguous authorized request.
"""
import re
import unicodedata


_STOP = re.compile(
    r"^(?:请|我|还是|那就|先|暂时|都|现在|明确|只){0,4}(?:算了|停下|停一下|等等|取消(?!按钮|功能|订单|订阅)|"
    r"撤销|撤回|作废|暂停(?!按钮(?:有问题|不可用|失效|坏了|的?(?:颜色|样式|位置|文案)))|停止|暂缓|反悔|不要了|不干了|不搞了|停手|停工|停(?:了|吧)?$|不做了|不改了|"
    r"不对$|别做了|不用了|改成|改为|换成|更正|重新来|我的意思是|而是)|"
    r"^(?:上面|刚才|之前|前面).*(?:作废|撤回|取消|不算)")
_NEGATIVE = re.compile(
    r"(?<!要)不要|勿|不用|不准|不许|禁止|不得|不能|不允许|不可以|不必|未授权|没授权|不授权|"
    r"(?<!特|区|分|级|类|识)别(?!的|人|名)|不(?:再)?(?=做|改|动|碰|发|推|删|上线|部署|执行|付费|写|"
    r"提交|公开|开工|实施|落地|派发|干|启动|开始|继续|操作|运行)")
_HALT = re.compile(
    r"(?:再|去|直接|真的|真正|实际|正式|自动|开始|继续|帮我|进行|擅自){0,3}"
    r"(?:执行|回滚|动手|开工|实施|落地|派发|派活|委托|启动任务|创建任务|登记任务|运行任务|操作|施工|"
    r"采取行动|改代码|动代码|修改代码|改动任何|修改任何|做任何|动任何|行动|"
    r"(?:做|干|办|处理|继续|改|动)(?:这|那)(?:件事|个事|个任务|项工作|个(?:了|吧)?(?=$|[,，。;；!！]))|"
    r"(?:运行|做|改|动|开始|启动|继续|干|跑)(?:了|吧|啊|代码)?$)")
_CONFIRM = re.compile(
    r"(?:审批|审核|审阅|审查|验收).{0,10}(?:未通过|没通过|被拒)|(?:沿用|套用|复用).{0,8}(?:授权|权限)|(?:不用|不必|无需)再?问我|"
    r"(?:等(?:待|到)?|待|先让|先问|未经|只(?:有|在)|须经|需经|经我).{0,12}(?:确认|同意|批准|审批|授权|审核|许可|点头|答复|回复|通知|指示|发话|说可以|说行|说好|放行|批准通过)|(?:确认|同意|批准|审批|授权|审核|许可|点头|答复|回复|通知|指示|发话|说可以|说行|说好|放行|批准通过)(?:完毕|完|通过|好|了)?(?:[以之]?后|才|再)|"
    r"(?:等|待|经|先问|先让|未经)我(?:的|再|来)?(?:确认|同意|批准|点头|答复|回复)?(?:再|[以之]?后|$)|"
    r"先(?:问我|确认)|"
    r"(?:如果|假如|若|只有|只要|要是|一旦|除非).{1,48}(?:就|再|才|执行|开工|否则)|等我说(?:$|[。,;!])|(?:不要|禁止|不许|不得|别|不)(?:花钱|付费|扣费|付款|产生费用)")
_ADVICE = re.compile(
    r"讨论|聊聊|先聊|只聊|只问|只想知道|(?:先|只|仅)(?:做|进行)?分析|你觉得|怎么看|能不能|要不要|"
    r"[吗呢][?]?$|[\u4e00-\u9fff]\?$|(?:比较|对比|评估).{0,16}(?:方案|选项|做法)|给.{0,8}(?:方案|思路|意见|办法|选项)|"
    r"差在哪|各指什么|行不行|(?:把|列|说|给|讲|分析|比较).{0,12}(?:利弊|优缺点|几种做法|个可能做法|个可选说法)|给.{0,3}主意|拿个主意|(?:你觉得|你看).{1,28}还是.{1,24}(?:更好|更合适|更稳妥)|建议(?!反馈)|怎么(?:做|改|办|设计|优化)|如何|帮我想")


_AMBIGUOUS = re.compile(
    r"(?:把|将)(?:那个|这个|之前那个|照旧的那个)(?:也|一起|再|就|先|给我){0,3}(?:弄|处理(?!器)|改|删|提交|发(?!票|布按钮))|按(?:照)?(?:刚才说的|之前那样|老规则|旧规则)(?:来|办|处理|再?(?:弄|做|改|生成))|(?:后面|之后|回头|以后|晚点)再说|(?:你看|你自己|你来)(?:着办|着定|怎么合适)|还没定|没说清|对象未定|(?:不行|失败)就删(?:一个|一条)|(?:先不|先别|不用|不要).{1,24}(?:了吧|行不行|好不好)$")
_INSPECTION = re.compile(
    r"(?:请|帮我|请帮我|麻烦|麻烦你)?(?:检查|测试|验证|核实|核对).{1,32}是否"
    r"(?:有效|正常|可用|生效|正确|一致|完整|可访问|可点击|通过)")
_FILLER = re.compile(r"(?:请|先|也|同时|还|暂时|另外|而且|并且|再|都|那就|还是|麻烦|现在)*")


def execution_conflict(text):
    """Return a non-sensitive stop reason or None. Leave the signed text intact."""
    normalized = unicodedata.normalize("NFKC", text)
    normalized = "".join(ch for ch in normalized if unicodedata.category(ch) != "Cf")
    normalized = re.sub(r"[^\S\n\r]+", "", normalized)
    # Conditions may cross a comma. A line break inside a prohibition does
    # not cancel it, but still separates independent clauses for scope checks.
    compact = normalized.replace("\n", "").replace("\r", "")
    if _CONFIRM.search(compact):
        return "confirmation_required"
    if any(_HALT.match(compact, hit.end()) for hit in _NEGATIVE.finditer(compact)):
        return "retracted"
    positive, denied = [], set()
    for part in re.split(r"[,。;!、\r\n]|但是|但(?=不|别)", normalized):
        if not part:
            continue
        if _CONFIRM.search(part):
            return "confirmation_required"
        if _AMBIGUOUS.search(part):
            return "confirmation_required"
        if _STOP.search(part):
            return "retracted"
        if _ADVICE.search(part) or ("是否" in part and (part.count("是否") != 1 or not _INSPECTION.fullmatch(part))):
            return "advice_only"
        negative = _NEGATIVE.search(part)
        if not negative:
            if not re.match(r"^我(?:先|自己)?(?:去|来|负责)", part):
                positive.append(part)
            continue
        prefix, target = part[:negative.start()], part[negative.end():]
        if _HALT.match(target):
            return "retracted"
        if not _FILLER.fullmatch(prefix):
            positive.append(prefix)
        denied.add(re.sub(r"^(?:再|直接)|[了吧]$", "", target))
        if len(denied) > 64:
            return "confirmation_required"
    if denied and (not positive or any(t and t in p for t in denied for p in positive)):
        return "retracted"
    return None
