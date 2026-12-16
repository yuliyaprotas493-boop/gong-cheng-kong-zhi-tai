// 审批卡转译(制度): 凡要绽看的, 负责调度的人先转译成直观说法。
// 每张卡必须有: 一句话标题 / 这事干嘛 / 为什么要你定 /
// 选项(每个选项写清点了会怎样)。原文只进折叠区, 不上卡面。
// 与 backend/core-rust 的 translate 同口径, 改一处改两处。
export type PlainOption = { label: string; effect: string; action: string };
export type PlainCard = {
  title: string;
  what: string;
  why: string;
  options: PlainOption[];
};

export function plainApproval(input: {
  agent?: string;
  kind?: string;
  toolName?: string;
  text?: string;
  leadCn?: string;
}): PlainCard {
  const who = input.agent || "一个执行者";
  const lead = input.leadCn || "小总";
  const hay = `${input.toolName ?? ""} ${input.text ?? ""} ${input.kind ?? ""}`.toLowerCase();
  const has = (...pats: string[]) => pats.some((p) => hay.includes(p));
  const delegate: PlainOption = {
    label: `交给${lead}定`,
    effect: "你不用管, 他按制度处置",
    action: "delegate",
  };
  if (has("web search", "websearch", "search the web", "联网搜索", "上网查")) {
    return {
      title: `${who}想上网查资料`,
      what: "他要联网搜索最新信息, 才能接着干手里的活。",
      why: "联网是对外动作, 按制度要你或负责人点头; 不批他就只能凭已有知识干。",
      options: [
        { label: "准他上网查", effect: "他立刻能搜, 活继续往下走", action: "allow" },
        { label: "不准, 凭现有知识干", effect: "不联网, 结果可能不是最新", action: "deny" },
        delegate,
      ],
    };
  }
  if (has("shell", "bash", "command", "terminal", "跑命令", "执行命令")) {
    return {
      title: `${who}想在电脑上跑一条命令`,
      what: "他要执行一条系统命令来推进手里的活(原文在下面折叠区)。",
      why: "跑命令可能改动文件或环境, 按制度要你或负责人点头。",
      options: [
        { label: "准他跑", effect: "命令立刻执行, 活继续", action: "allow" },
        { label: "不准跑", effect: "他换别的办法, 可能慢一点", action: "deny" },
        { ...delegate, effect: "你不用管, 他核对后再处置" },
      ],
    };
  }
  if (has("edit", "write", "改文件", "写文件", "修改")) {
    return {
      title: `${who}想改一个文件`,
      what: "他要修改工作区里的文件(改哪、改什么在下面折叠区)。",
      why: "改文件是落盘动作, 按制度要你或负责人点头。",
      options: [
        { label: "准他改", effect: "文件立刻改, 活继续", action: "allow" },
        { label: "不准改", effect: "文件不动, 他另想办法", action: "deny" },
        { ...delegate, effect: "你不用管, 他核对后再处置" },
      ],
    };
  }
  if (input.kind === "question" || has("question", "提问", "请问")) {
    return {
      title: `${who}有件事拿不准, 问你一句`,
      what: "问题和他的备选在下面, 点一个就行, 不用打字。",
      why: "这一步他不敢替你做主, 定了才能往下走。",
      options: [
        { label: "按他的备选来", effect: "用他给的第一个方案继续", action: "answer" },
        delegate,
        { label: "先放着", effect: "这件事暂停, 其他活不受影响", action: "hold" },
      ],
    };
  }
  if (input.kind === "plan" || has("plan", "计划")) {
    return {
      title: `${who}交了个计划, 等你点头`,
      what: "计划全文在下面折叠区, 卡面只说结论。",
      why: "大活先定方向再动手, 免得做完才发现不是你要的。",
      options: [
        { label: "就按这个计划干", effect: "他立刻开工", action: "approve_plan" },
        { label: "退回再想想", effect: "他改计划, 不开工", action: "keep_planning" },
        { ...delegate, effect: "你不用管, 他审完处置" },
      ],
    };
  }
  return {
    title: `${who}有件事等你拿主意`,
    what: "这是他干活中途必须有人点头的一步, 原文在下面折叠区。",
    why: "没人点头他就停在这一步; 你点一个选项, 或交给负责人, 都能往下走。",
    options: [
      { label: "准了, 继续干", effect: "他立刻接着干", action: "allow" },
      { label: "不准", effect: "他停下这一步, 换办法或等指示", action: "deny" },
      delegate,
    ],
  };
}
