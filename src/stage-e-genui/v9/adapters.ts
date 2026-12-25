import type { WorkbenchFacts, WorkbenchView } from "../workbenchFacts";
import type { V9ChatThread, V9Decision, V9Deliverable, V9Task } from "./types";
import { v9ResultSteps, v9ResultSummary } from "./resultSummary";

export interface V9WorkspaceData {
  decisions: V9Decision[];
  tasks: V9Task[];
  deliverables: V9Deliverable[];
  isLiveBackend: boolean;
  connectionState: string;
  connectionLabel: string;
}

export function defaultChatThreads(): V9ChatThread[] {
  return [{ id: "th-main", title: "Muse", updatedAt: Date.now(), messages: [] }];
}

/**
 * 只投影后端真给的字段。断连或无数据就返回空表，由界面如实显示未连接/无数据，
 * 绝不回退示例数据冒充真事。
 */
export function adaptFactsToV9(
  facts: WorkbenchFacts | null | undefined,
  view: WorkbenchView | null | undefined,
): V9WorkspaceData {
  const connected = facts?.connection.state === "connected";
  const base: V9WorkspaceData = {
    decisions: [],
    tasks: [],
    deliverables: [],
    isLiveBackend: connected,
    connectionState: facts?.connection.state ?? "disconnected",
    connectionLabel: facts?.connection.label ?? "未连接 Stage E 工作台服务",
  };
  if (!connected) return base;

  if (view && Array.isArray(view.decisions)) {
    for (const d of view.decisions) {
      if (!d || typeof d.id !== "string") continue;
      base.decisions.push({
        id: `live-dec-${view.id}-${d.id}`,
        remoteId: d.id,
        kind: d.approval ? "approval" : "question",
        pending: Boolean(d.pending),
        title: d.approval ? "审批确认" : d.question ? "需要你回复" : "待定事项",
        summary: view.text || "后端未提供这项待决的说明。",
        selected: d.approval ? "A" : "B",
        committed: d.pending ? null : "resolved",
        options: d.approval
          ? [
              { key: "A", label: "同意继续", note: "同意后继续执行后续波次，发送后端并等回执。" },
              { key: "B", label: "暂缓处理", note: "后端暂无暂缓接口：只在本机搁置，不发送后端，不会误发同意。" },
            ]
          : [
              { key: "B", label: "先放着", note: "只在本机搁置。回复内容需在标准视图填写提交，本页不代发。" },
            ],
        // 后端没有条款字段，不编造条款。
        clauses: [],
        // 后端未提供过程数据，详情如实标暂无，不编造提出人/反对/证据。
        process: {},
      });
    }
  }

  for (const w of facts.workspaces ?? []) {
    base.tasks.push({
      id: `live-ws-${w.id}`,
      remoteId: w.id,
      title: w.title,
      summary: `${w.statusLabel} · ${w.shape}`,
      status: "doing",
      statusLabel: w.statusLabel,
      due: w.statusLabel,
    });
  }

  if (view) {
    base.deliverables.push({
      id: `live-del-${view.id}`,
      title: view.text,
      summary: `${view.statusLabel} · 已完成 ${view.kernel.doneCount}/${view.kernel.unitCount} 步`,
      metric: `${view.kernel.doneCount}/${view.kernel.unitCount}`,
      tag: "现场",
      lines: v9ResultSummary(view).lines,
      facts: v9ResultSummary(view).facts,
      steps: v9ResultSteps(view),
    });
  }
  return base;
}
