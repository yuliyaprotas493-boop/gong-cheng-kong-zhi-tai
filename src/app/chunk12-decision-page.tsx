import { ageText, parseTime, type Task, taskStale } from "./index";

// ---------- phone-first chat surfaces ----------
// On a phone the console reads like a chat: one plain sentence per task,
// decisions as tappable options in the feed, big touch targets, and the
// Orca details (branch / worktree / diff / preview) folded inside each
// card until tapped. Desktop keeps the complex views above.

export function plainTaskSentence(t: Task, now: number): string {
  const ms = parseTime(t.lastActivityAt);
  const ago = ms !== null ? ageText(now - ms) : "";
  if (taskStale(t, now))
    return ms !== null
      ? `记着在做，但最后动静是${ago}，可能卡住了。`
      : "记着在做，但一直没有动静记录，可能卡住了。";
  switch (t.status) {
    case "DONE":
      return "已经做完了。";
    case "RUNNING":
      return ago ? `正在做，最后动静是${ago}。` : "正在做。";
    case "MERGING":
      return "正在把做好的部分合到一起。";
    case "待拍板":
      return "停在这里，等你拍板才能往下走，不算卡住。";
    case "VERIFYING":
      return "做完了，等验收过关。";
    case "BLOCKED":
      return "等汇合，要等前面的事做完，不算卡住。";
    case "READY":
      return "准备好了，还没派出去。";
    case "FAILED":
      return "没做成，需要看看怎么办。";
    case "待补登记":
      return "还差登记，没正式排上。";
    case "停滞/待输入":
      return "停住了，等补充信息。";
    case "CANCELLED":
      return "已经取消了，不再推进。";
  }
}

// Record text is full of codes and file paths. The phone feed shows a
// cleaned reading; the original stays in the detail views.
export function cleanRecordText(text: string): string {
  return text
    // Numbers stay private: seat numbers, record codes and internal
    // workstation codes never reach her screen.
    .replace(/工位\s*\d+/g, "他")
    .replace(/编号\s*[A-Za-z0-9][A-Za-z0-9-]*/g, "这件事")
    .replace(/\b[A-Z]\d{2}[A-Z]\b/g, "这件事")
    .replace(/\b(?:U05|P1|K3)-[A-Za-z0-9-]+\b/g, "这件事")
    .replace(/\bK3\b/g, "表达内核")
    .replace(/\bU05\b/g, "工程")
    .replace(/\bEGI\b/g, "表达智能")
    .replace(/\bFAST\b/g, "")
    .replace(/\s{2,}/g, " ")
    .replace(/^\s*Done[:：]\s*/gim, "已做完：")
    .replace(/\d{4}-\d{2}-\d{2}T[\d:.]+Z?/g, "")
    .replace(/\bstatusNote\b/g, "备注")
    .replace(/\bpending\b/gi, "等待中")
    .replace(/\bworker_done\b/g, "交活")
    .replace(/\bfilesModified\b/g, "改过的文件")
    .replace(/[\w@./-]+\.(?:md|json|tsx?|jsx?|css|html|jsonl)\b/g, "一份记录文件")
    .replace(/\b[\w-]+(?:\/[\w.-]+)+\/?/g, "记录文件")
    .replace(/\bwork\/[\w./-]+/g, "记录文件")
    .replace(/\bDONE\b/g, "已做完")
    .replace(/\bREADY\b/g, "准备好待派")
    .replace(/\bBLOCKED\b/g, "等前面的事")
    .replace(/\bRUNNING\b/g, "正在做")
    .replace(/\bVERIFYING\b/g, "等验收")
    .replace(/\bMERGING\b/g, "正在合并")
    .replace(/\bFAILED\b/g, "没做成")
    .replace(/\bfeed\b/gi, "记录")
    .replace(/\bAgent\b/g, "干活的人")
    .replace(/\bdiff\b/gi, "改动")
    .replace(/\bworktree\b/gi, "工作间")
    .replace(/\bbranch\b/gi, "分支");
}
export function plainTaskTitle(t: Task): string {
  // 施工09：不许大量「一件事」——标题无信息时从验收/备注/证据真实内容提取，
  // 还没有就「未命名任务」带编号，不虚构。原始名称编号在详情完整保留。
  const cleaned = /[\u4e00-\u9fff]/.test(t.title)
    ? cleanRecordText(t.title)
        .replace(/^[A-Za-z]{1,4}-?\d+[A-Za-z]?\s*[·:：-]\s*/, "")
        .replace(/\b[A-Z]\d{2}[A-Z]\b/g, "")
        .replace(/\bV\d+\b/g, "新版")
        .replace(/^这件事\s+/, "")
        .replace(/\bcomms\b/gi, "通信记录")
        .replace(/\bmodel\b/gi, "模型")
        .trim()
    : "";
  if (cleaned && !/^(一件事|这件事|任务|未命名)$/.test(cleaned)) return cleaned;
  for (const src of [t.acceptance, t.statusNote, t.evidence]) {
    const first = cleanRecordText(src ?? "").split(/[；。\n]/)[0]?.trim();
    if (first && /[\u4e00-\u9fff]/.test(first) && first.length >= 4)
      return first.length > 42 ? `${first.slice(0, 42)}…` : first;
  }
  return `未命名任务${t.id ? ` · ${String(t.id).slice(0, 8)}` : ""}`;
}

export type TaskGroup = "gate" | "running" | "stuck" | "verify" | "blocked" | "waiting" | "done";
export function taskGroup(t: Task, now: number): TaskGroup {
  if (t.status === "待拍板") return "gate";
  if (t.status === "DONE" || t.status === "CANCELLED") return "done";
  if (t.status === "VERIFYING") return "verify";
  if (taskStale(t, now) || t.status === "停滞/待输入" || t.status === "FAILED")
    return "stuck";
  if (t.status === "RUNNING" || t.status === "MERGING") return "running";
  // 刑部审加速前端12条件1：BLOCKED 单列 blocked（卡住了），不再混进
  // waiting 显「还没开始」——阻塞多为已干过等前面的事，与卡面
  // 「等前面的事」一致；waiting 只剩 READY（待派）显「还没开始」，
  // 旧快照的「待补登记」未正式排上、同属还没开始（账本映射不产此态）。
  if (t.status === "BLOCKED") return "blocked";
  return "waiting";
}
