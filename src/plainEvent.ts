// 全面转译制度(2026-12-15 绽令): 凡露给绽看的每件事, 必须概括
// 起因原委、谁在干到哪步、她能决定什么; 不该她处理的不露给她,
// 统筹自己处理。原文/技术细节只进折叠区, 不上卡面。
export type PlainStory = {
  cause: string; // 起因：这事为什么会出现
  progress: string; // 现在：谁在干、到哪步
  decision: string; // 你要决定什么; 不用她管时明说
  hers: boolean; // true=真要她拍板, false=统筹处置
};

const clip = (s: string, n = 90) => {
  const t = s.replace(/\s+/g, " ").trim();
  return t.length > n ? `${t.slice(0, n)}…` : t;
};

export function plainTaskStory(input: {
  title: string;
  ownerCn: string;
  status: string;
  statusWord: string;
  stale: boolean;
  acceptance?: string;
  evidence?: string;
  statusNote?: string;
  decided?: boolean;
}): PlainStory {
  const who = input.ownerCn || "还没定负责人, 统筹在派";
  const cause = input.acceptance
    ? `起因：要做到「${clip(input.acceptance)}」`
    : "起因：统筹登记的活, 目标还没写清, 统筹负责补清";
  if (input.decided)
    return { cause, progress: `现在：你已经定了, ${who}按你的决定往下走`, decision: "你要决定：不用再管, 统筹盯着交活", hers: false };
  switch (input.status) {
    case "待拍板":
      return { cause, progress: `现在：${who}停在这一步, 等你点头才能往下走`, decision: "你要决定：批准就按这个做, 不批准就先停, 也可以交给统筹定", hers: true };
    case "VERIFYING":
      return { cause, progress: `现在：${who}做完了, 等验收${input.evidence ? `, 交上的是「${clip(input.evidence, 60)}」` : ""}`, decision: "你要决定：不用管, 验收人先查, 不过关退回重做", hers: false };
    case "FAILED":
    case "停滞/待输入":
      return { cause, progress: `现在：${who}这件没走通${input.statusNote ? `, 原因是「${clip(input.statusNote, 60)}」` : ""}, 统筹在处置(续跑/改派/取消)`, decision: "你要决定：不用管, 统筹处置完会报结果", hers: false };
    case "BLOCKED":
      return { cause, progress: `现在：${who}等前面的事先做完, 不是卡住, 统筹排着顺序`, decision: "你要决定：不用管", hers: false };
    case "READY":
    case "待补登记":
      return { cause, progress: `现在：还没派出去, 统筹按专长派给合适的人`, decision: "你要决定：不用管, 想插队点下面催办", hers: false };
    case "DONE":
      return { cause, progress: `现在：${who}已经做完了`, decision: "你要决定：不用管", hers: false };
    case "CANCELLED":
      return { cause, progress: "现在：这件已经取消, 不再推进", decision: "你要决定：不用管", hers: false };
    default:
      return {
        cause,
        progress: input.stale
          ? `现在：${who}记着在做但久没动静, 可能卡住, 统筹在催, 催不动就换人`
          : `现在：${who}正在做(${input.statusWord})`,
        decision: "你要决定：不用管, 想知道进度点催办",
        hers: false,
      };
  }
}

// 投递核对是统筹的活, 不是绽的: 只报一句概括, 按钮收进折叠区。
export function plainQueueStory(input: {
  from: string;
  to: string;
  status: string;
  text: string;
}): PlainStory {
  const what = clip(input.text, 60);
  if (input.status === "failed" || input.status === "dead")
    return {
      cause: `起因：${input.from}给${input.to}发了「${what}」, 没确认送没送到`,
      progress: "现在：统筹在核对, 确认没送到会重发, 不会重复打扰对方",
      decision: "你要决定：不用管, 这是统筹的活",
      hers: false,
    };
  if (input.status === "paused")
    return {
      cause: `起因：${input.from}给${input.to}的「${what}」被暂停了`,
      progress: "现在：统筹管着, 该放行时他放行",
      decision: "你要决定：不用管",
      hers: false,
    };
  return {
    cause: `起因：${input.from}给${input.to}派了「${what}」`,
    progress: input.status === "delivered" ? `现在：已送到${input.to}, 等他回复` : `现在：排队等送到${input.to}`,
    decision: "你要决定：不用管",
    hers: false,
  };
}
