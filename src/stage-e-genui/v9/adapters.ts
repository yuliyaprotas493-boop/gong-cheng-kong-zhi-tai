import type { WorkbenchFacts, WorkbenchView } from "../workbenchFacts";
import type { V9ChatThread, V9Decision, V9Deliverable, V9Task } from "./types";

export interface V9WorkspaceData {
  decisions: V9Decision[];
  tasks: V9Task[];
  deliverables: V9Deliverable[];
  isLiveBackend: boolean;
}

const DEMO_DECISIONS: V9Decision[] = [
  {
    id: "dec-quota",
    title: "额度防烧穿方案",
    summary: "本月弹性额度仅剩 9%，需选定未来 7 天的保护策略。",
    selected: "B",
    committed: null,
    options: [
      { key: "A", label: "稳妥限流", note: "仅保留每日一次汇总与紧急提醒，其余批处理自动顺延。" },
      { key: "B", label: "均衡提醒", note: "保留核心日汇总与待办提醒，单次超出阈值前先弹窗确认。" },
      { key: "C", label: "宽松观察", note: "暂不限制常规调用，仅在剩余低于 5% 时发出告警。" },
    ],
    clauses: [
      { id: "c1", text: "每日 21:00 后自动合并零散提醒，避免重复消耗", keep: true },
      { id: "c2", text: "长文本复盘默认先给摘要，需要时再展开全文", keep: true },
      { id: "c3", text: "临时暂停下周非紧急的周报预生成", keep: false },
      { id: "c4", text: "保留手动一键临时放行按钮，保留应急空间", keep: true },
    ],
  },
  {
    id: "dec-freeze",
    title: "今晚主线是否先冻结",
    summary: "今天已收到 2 条临时变更需求，需确定今晚是否先收口。",
    selected: "A",
    committed: null,
    options: [
      { key: "A", label: "先冻结今晚", note: "今晚只完成已排定收口项，新增需求统一顺延到明天上午评估。" },
      { key: "B", label: "继续小步推进", note: "仅接纳低风险文案微调，结构性变更延后处理。" },
    ],
    clauses: [
      { id: "f1", text: "明早 9:30 前完成今日变更清单复核", keep: true },
      { id: "f2", text: "今晚不再新增未确认的临时分支任务", keep: true },
    ],
  },
  {
    id: "dec-sub",
    title: "订阅清理优先级",
    summary: "识别出 3 项低频自动续费项，确认清理顺序。",
    selected: "B",
    committed: null,
    options: [
      { key: "A", label: "全部退订", note: "保留导出备份后统一停用。" },
      { key: "B", label: "按到期排", note: "优先处理未来 7 天内即将自动续费的项目。" },
      { key: "C", label: "先放月底", note: "统一留到月底账单出来后一次性确认。" },
    ],
    clauses: [
      { id: "s1", text: "退订前保留当月导出备份与收据记录", keep: true },
      { id: "s2", text: "团队共享账号需先通知协作成员再取消", keep: true },
    ],
  },
];

const DEMO_TASKS: V9Task[] = [
  { id: "t-billing", title: "核对本月三项自动扣费清单", summary: "已对比近 90 天使用频率，待你确认退订项。", status: "doing", progress: 65, due: "明天 12:00" },
  { id: "t-client", title: "整理下周重点客户跟进提纲", summary: "已拉取上次纪要与待答复事项。", status: "pending", progress: 40, due: "下周二" },
  { id: "t-remind", title: "校准每日提醒与安静时段", summary: "默认 22:00—08:00 静音，仅紧急告警透传。", status: "done", progress: 100, due: "已完成" },
  { id: "t-review", title: "确认年终复盘数据口径", summary: "核心指标已对齐，待复核异常波动说明。", status: "doing", progress: 50, due: "本周五" },
];

const DEMO_DELIVERABLES: V9Deliverable[] = [
  { id: "del-weekly", title: "本周工作与风险速览", summary: "汇总 3 项关键待决、4 项任务进度与额度分布。", metric: "92% 就绪", tag: "周报" },
  { id: "del-quota", title: "弹性额度消耗诊断", summary: "过去 7 天有 43% 消耗集中在晚间多轮重写。", metric: "余 9%", tag: "诊断" },
  { id: "del-memo", title: "自动扣费核对纪要", summary: "整理 3 项低频订阅的到期日与备份清单。", metric: "3 项待核", tag: "清单" },
];

export function defaultChatThreads(): V9ChatThread[] {
  return [
    {
      id: "th-main",
      title: "Muse",
      updatedAt: Date.now(),
      messages: [
        {
          id: "m-ai-1",
          role: "ai",
          text: "建议先冻结今晚主线，把临时需求留到明早统一评估。",
          time: "12:26 下午",
          reactions: [],
        },
        {
          id: "m-ai-2",
          role: "ai",
          text: "本月弹性额度已进入偏紧区间，记得定下保护策略。",
          time: "12:27 下午",
          reactions: [],
        },
        {
          id: "m-u-1",
          role: "user",
          text: "我问你怎么办？",
          time: "12:28 下午",
          reactions: [],
        },
      ],
    },
  ];
}

/**
 * Adapt live Stage E WorkbenchFacts & WorkbenchView into V9 domain cards.
 * Falls back cleanly to calm local demo data when disconnected so standalone preview works.
 */
export function adaptFactsToV9(
  facts: WorkbenchFacts | null | undefined,
  view: WorkbenchView | null | undefined,
): V9WorkspaceData {
  const connected = facts?.connection.state === "connected";
  if (!connected) {
    return {
      decisions: DEMO_DECISIONS,
      tasks: DEMO_TASKS,
      deliverables: DEMO_DELIVERABLES,
      isLiveBackend: false,
    };
  }

  const decisions: V9Decision[] = [];
  if (view && Array.isArray(view.decisions)) {
    for (const d of view.decisions) {
      if (!d || typeof d.id !== "string") continue;
      decisions.push({
        id: `live-dec-${d.id}`,
        remoteId: d.id,
        title: d.approval ? "审批确认" : d.question ? "需要你回复" : "待定事项",
        summary: view.text || "来自 Stage E 工作台的实时待决项。",
        selected: "A",
        committed: d.pending ? null : "A",
        options: d.approval
          ? [
              { key: "A", label: "同意继续", note: "同意后继续执行后续波次。" },
              { key: "B", label: "暂缓处理", note: "先搁置，保留当前现场状态。" },
            ]
          : [
              { key: "A", label: "确认提交", note: "写入回复并继续推进执行。" },
              { key: "B", label: "先放着", note: "稍后再回复。" },
            ],
        clauses: [
          { id: `${d.id}-c1`, text: "执行前保留当前现场快照", keep: true },
          { id: `${d.id}-c2`, text: "关键变更记录至连续性胶囊", keep: true },
        ],
      });
    }
  }

  const tasks: V9Task[] = [];
  for (const w of facts.workspaces ?? []) {
    tasks.push({
      id: `live-ws-${w.id}`,
      remoteId: w.id,
      title: w.title,
      summary: `${w.statusLabel} · ${w.shape}`,
      status: w.statusLabel.includes("完成") ? "done" : w.statusLabel.includes("待") ? "pending" : "doing",
      progress: w.statusLabel.includes("完成") ? 100 : 50,
      due: w.statusLabel,
    });
  }

  const deliverables: V9Deliverable[] = view
    ? [
        {
          id: `live-del-${view.id}`,
          title: view.text,
          summary: `${view.statusLabel} · 执行单元 ${view.kernel.doneCount}/${view.kernel.unitCount}`,
          metric: `${view.kernel.doneCount}/${view.kernel.unitCount}`,
          tag: "现场",
        },
      ]
    : DEMO_DELIVERABLES;

  return {
    decisions: decisions.length > 0 ? decisions : DEMO_DECISIONS,
    tasks: tasks.length > 0 ? tasks : DEMO_TASKS,
    deliverables,
    isLiveBackend: true,
  };
}
