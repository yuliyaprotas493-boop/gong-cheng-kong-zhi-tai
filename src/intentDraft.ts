// Local hints only. A draft is never an execution grant or a replacement for the original input.
type Mode = "discuss" | "suggest" | "execute" | "unknown"
const stop = /^(?:请|我|还是|那就|先|暂时|都|现在|明确|只){0,4}(?:算了|停下|停一下|等等|取消(?!按钮|功能|订单|订阅)|撤销|撤回|作废|暂停(?!按钮(?:有问题|不可用|失效|坏了|的?(?:颜色|样式|位置|文案)))|停止|暂缓|反悔|不要了|不干了|不搞了|停手|停工|停(?:了|吧)?$|不做了|不改了|不对$|别做了|不用了)|^(?:上面|刚才|之前|前面).*(?:作废|撤回|取消|不算)/
const replace = /^(?:还是|现在|那就)?(?:改成|改为|换成|更正|重新来|我的意思是|而是)/
const supplement = /^(?:再加|还要|另外|补充|还有|顺便|同时|再补)/
const negative = /(?<!要)不要|勿|不用|不准|不许|禁止|不得|(?<!能)不能|不允许|不可以|未授权|没授权|不对外|(?<!特|区|分|级|类|识)别(?!的|人|名)|不(?:再)?(?=做|改|动|碰|发|推|删|上线|部署|执行|付费|写|提交|公开|授权|开工|实施|落地|派发|干|启动|开始|继续|操作|运行|要了)/
// Never infer permission from a classification. A global stop closes the registration
// path even when an imperative appears elsewhere in the same sentence.
const halt = /(?:(?<!特|区|分|级|类|识)别|(?<!要)不要|勿|不用|不许|不准|禁止|不得|(?<!能)不能|不允许|不可以|不必|未授权|没授权|不授权|不)(?:再|去|直接|真的|真正|实际|正式|自动|开始|继续|帮我|进行|擅自|做任何|做任何实际){0,3}(?:执行|回滚|动手|开工|实施|落地|派发|派活|委托|运行$|启动任务|创建任务|登记任务|运行任务|操作|施工|采取行动|(?:做|干|办|处理|继续|改|动)(?:这|那)(?:件事|个事|个任务|项工作|个(?:了|吧)?(?=$|[,，。;；!！]))|改代码|动代码|修改代码|改动任何|修改任何|做任何|动任何|行动|(?:做|改|动|开始|启动|继续|干|跑)(?:了|吧|啊|代码)?$)/
const confirmation = /(?:等(?:待|到)?|待|先让|先问|未经|只(?:有|在)|须经|需经|经我).{0,12}(?:确认|同意|批准|审批|授权|审核|许可|点头|答复|回复|通知|指示|发话|说可以|说行|说好|放行|批准通过)|(?:确认|同意|批准|审批|授权|审核|许可|点头|答复|回复|通知|指示|发话|说可以|说行|说好|放行|批准通过)(?:完毕|完|通过|好|了)?(?:[以之]?后|才|再)|先(?:问我|确认)/
const inspection = /^(?:请|帮我|请帮我|麻烦|麻烦你)?(?:检查|测试|验证|核实|核对)(?:(?!是否).){1,32}是否(?:有效|正常|可用|生效|正确|一致|完整|可访问|可点击|通过)$/
const ambiguous = /(?:把|将)(?:那个|这个|之前那个|照旧的那个)(?:也|一起|再|就|先|给我){0,3}(?:弄|处理(?!器)|改|删|提交|发(?!票|布按钮))|按(?:照)?(?:刚才说的|之前那样|老规则|旧规则)(?:来|办|处理|再?(?:弄|做|改|生成))|(?:后面|之后|回头|以后|晚点)再说|(?:你看|你自己|你来)(?:着办|着定|怎么合适)|还没定|没说清|对象未定|(?:不行|失败)就删(?:一个|一条)|(?:先不|先别|不用|不要).{1,24}(?:了吧|行不行|好不好)$/
const pendingAction = /(?:审批|审核|审阅|审查|验收).{0,10}(?:未通过|没通过|被拒)|(?:沿用|套用|复用).{0,8}(?:授权|权限)|(?:不用|不必|无需)再?问我|(?:要是|一旦|只要|除非).{1,48}(?:就|再|才|执行|开工|否则)|等我说$/
const conditionalPause = /^(?:如果|假如|若).+(?:停下|暂停|停止|停工|先问我|先确认)$/
const productNoun = /建议反馈|推荐(?:系统|算法|引擎|模块|页面|功能|组件)/g
const hard = /必须|务必|一定|至少|最多|不超过|不得|不低于|不高于|保证|保留|确保|兼容|验收|硬要求|需要|要求|以内|之前完成|截止|预算/
const boundary = /只(?:能|限|读|看|在|改|做|动|允许|讨论|聊|给|要|用)|限于|范围|边界|授权|预算|上限|经我|确认后|先问|审批/
const discuss = /差在哪|各指什么|行不行|讨论|聊聊|聊一下|先聊|只聊|只想聊|只看一下|只(?:做|进行)?分析|仅(?:做|进行)?分析|只读检查|聊一聊|为什么|为啥|怎么回事|解释|分析一下|探讨|有没有可能|先看看|只看看|只问|先沟通|聊下|只想知道|想问|你觉得|怎么看|可行吗|能不能|要不要|是否|如果|假如|比如|[吗呢？?]$/
const suggest = /(?:把|列|说|给|讲|分析|比较).{0,12}(?:利弊|优缺点|几种做法|个可能做法|个可选说法)|给.{0,3}主意|拿个主意|(?:你觉得|你看).{1,28}还是.{1,24}(?:更好|更合适|更稳妥)|建议|(?:比较|对比|评估).{0,16}(?:方案|选项|做法)|给.{0,8}(?:方案|思路|意见|办法|选项)|出个?方案|想个?方案|提个?方案|怎么(?:做|改|办|设计|优化)|如何|推荐|帮我想/
const execute = /^(?:请|麻烦|帮忙|帮我|给我|你|现在|直接|马上|立即|开始|先|就|按.{1,16}方案|继续|只|去|再|顺便|还要|我想要?|我要){0,4}(?:把|将|做|改|修|重构|实现|开发|执行|开工|落地|运行|部署|上线|发布|推送|提交|删除|清理|写|生成|创建|新建|推进|新增|添加|增加|加上|优化|调整|更新|替换|完成|接入|设计|导出|检查|测试|排查|整理|总结|翻译|搭建|迁移|交付|跑|处理|补上|补齐)/
const impacts: [RegExp,string][] = [
  [/前端|界面|页面|首页|按钮|交互|手机|样式|布局|登录页/, "界面"],
  [/后端|服务端|接口|\bAPI\b/i, "服务与接口"],
  [/数据|删除|清空|迁移|覆盖|备份/, "数据"],
  [/权限|授权|凭据|密钥|隐私/, "权限与隐私"],
  [/预算|付费|收费|花钱|费用|成本|额度/, "费用"],
  [/上线|部署|发布|生产环境|公开|外发|推送|发给|发送/, "发布与外发"],
]

function clauses(text:string) {
  return text.split(/[，,。；;！!\n]|(?<=[?？])|(?:但(?:是)?|不过)(?=先?(?:不要|禁止|勿|别|不许|不得))/u).map(s=>s.trim()).filter(Boolean)
}

function extract(parts:string[]) {
  let mode:Mode = "unknown"
  let revised = false
  const awaitingConfirmation = confirmation.test(parts.join("").replace(/\s+/g,""))
  let blocked = awaitingConfirmation || pendingAction.test(parts.join("").replace(/\s+/g,""))
  const excluded = new Set<string>()
  const goals:string[] = [], requirements:string[] = [], boundaries:string[] = [], retracted:string[] = []
  for (const part of parts) {
    if (mode === "execute" && conditionalPause.test(part) && !negative.test(part) && !suggest.test(part)) {
      boundaries.push(part)
      continue
    }
    if (ambiguous.test(part.replace(/\s+/g,""))) blocked = true
    const cancelled = stop.test(part)
    const globalStop = halt.test(part.replace(/\s+/g,""))
    if (cancelled || globalStop) blocked = true
    const reset = cancelled || replace.test(part)
    if (reset) {
      revised = true
      for (const item of goals.splice(0)) retracted.push(item)
      for (const item of requirements.splice(0)) retracted.push(item)
      mode = "unknown"
      if (cancelled) {
        boundaries.push(part)
        const followup = part.replace(stop, "")
        if (suggest.test(followup) || discuss.test(followup)) {
          mode = suggest.test(followup) ? "suggest" : "discuss"
          goals.push(followup)
        }
        continue
      }
    }
    const denied = globalStop || negative.test(part)
    const constrained = boundary.test(part)
    const required = hard.test(part)
    if (denied || constrained) boundaries.push(part)
    if (required && !denied && !constrained) requirements.push(part)
    if (denied) {
      // “不要上线” limits publication. “先别做” retracts the whole action.
      const target = part.split(negative).at(-1)?.replace(/^(?:再|直接)/,"").replace(/[了吧]$/,"") || ""
      // Bound repeated substring searches while typing long pasted lists.
      if (excluded.size >= 64) blocked = true
      else if (target) excluded.add(target)
      if (mode === "execute" && (globalStop || (!blocked && target && goals.some(item=>item.includes(target))))) {
        for (const item of goals.splice(0)) retracted.push(item)
        mode = "unknown"
        revised = true
        blocked = true
      }
      // Keep the request before an embedded negative, e.g. “只给建议不要执行”.
      const prefix = part.split(negative,1)[0]
      if (suggest.test(prefix) || discuss.test(prefix)) {
        mode = suggest.test(prefix) ? "suggest" : "discuss"
        goals.push(prefix)
      }
      continue
    }
    const content = part.replace(supplement,"").replace(/^目标[：:]/,"").replace(/^[：:]\s*/,"")
    const check = inspection.test(content)
    const imperative = check || execute.test(content)
    const request = imperative ? part.replace(productNoun,"") : part
    const hint = suggest.test(request) ? "suggest" : discuss.test(check ? request.replace("是否","") : request) ? "discuss"
      : imperative ? "execute" : "unknown"
    if (hint !== "unknown" || (!required && !constrained)) goals.push(part)
    // A question or a request for options takes precedence over action words.
    if (hint === "suggest" || (hint === "discuss" && mode !== "suggest") || mode === "unknown") mode = hint
  }
  if (mode === "execute" && [...excluded].some(target=>goals.some(item=>item.includes(target)))) blocked = true
  if (blocked && mode === "execute") mode = "unknown"
  const mandateBlocked = blocked || (goals.every(g=>/^我(?:先|自己)?(?:去|来|负责)/.test(g)) && boundaries.some(item=>negative.test(item) && !execute.test(item))) || retracted.length > 0 || mode === "discuss" || mode === "suggest"
  return {mode,mandateBlocked,awaitingConfirmation,goal:goals.join("，"),requirements,boundaries,retracted:[...new Set(retracted)],revised}
}

/** A UI veto only. False still requires the existing explicit approval and host checks. */
export function blocksMandate(text:string):boolean {
  return extract(clauses(text)).mandateBlocked
}

export function analyzeIntent(text:string, previous?:string) {
  const parts = clauses(text)
  const current = extract(parts)
  const old = previous === undefined ? [] : clauses(previous)
  const before = new Set(old), after = new Set(parts)
  const added = previous === undefined ? [] : [...after].filter(line=>!before.has(line))
  const removed = [...before].filter(line=>!after.has(line))
  const change:"initial"|"same"|"revision"|"supplement"|"edit" = previous === undefined ? "initial" : text === previous ? "same"
    : current.revised || removed.length ? "revision" : added.length ? "supplement" : "edit"
  const active = [current.goal,...current.requirements,...current.boundaries.filter(item=>!negative.test(item) && !stop.test(item))].join("，")
  const withdrawn = new Set(current.retracted)
  const live = parts.filter(part=>!withdrawn.has(part) && !stop.test(part))
  const timing = live.filter(part=>/截止|今天|明天|本周|下周|周末|月底|之前完成|[0-9一二三四五六七八九十]+(?:分钟|小时|天内|点前|月[0-9]+日)/.test(part))
  const cost = live.filter(part=>/预算|付费|收费|花钱|费用|成本|额度|免费|[0-9]+元/.test(part))
  const priority = live.filter(part=>/优先|最重要|其次|最后|首先|排在|先做|先改/.test(part))
  const suggestions = live.filter(part=>suggest.test(part.replace(productNoun,"")) && !negative.test(part))
  const prohibitions = live.filter(part=>negative.test(part) || halt.test(part.replace(/\s+/g,"")))
  return {...current, timing,cost,priority,suggestions,prohibitions, impact:impacts.filter(([pattern])=>pattern.test(active)).map(([,label])=>label),
    previousMode:previous === undefined ? undefined : extract(old).mode,
    change,added,removed,actionAllowed:false as const}
}
