import type { WorkbenchFacts, WorkbenchView } from "../workbenchFacts";
import type { V9ChatThread, V9Decision, V9Deliverable, V9Task } from "./types";

export interface V9WorkspaceData {
  decisions: V9Decision[];
  tasks: V9Task[];
  deliverables: V9Deliverable[];
  isLiveBackend: boolean;
}

export function defaultChatThreads(): V9ChatThread[] {
  return [{ id: "th-main", title: "Muse", updatedAt: Date.now(), messages: [] }];
}

/**
 * 按 07fbc7a 的槽位投影后端真实数据。没有示例数据：未连接或后端没给时返回空表。
 * 后端没有的条款、进度不编造。
 */
export function adaptFactsToV9(
  facts: WorkbenchFacts | null | undefined,
  view: WorkbenchView | null | undefined,
): V9WorkspaceData {
  const connected = facts?.connection.state === "connected";
  const decisions: V9Decision[] = [];
  const tasks: V9Task[] = [];
  const deliverables: V9Deliverable[] = [];
  if (!connected) return { decisions, tasks, deliverables, isLiveBackend: false };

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
        // 后端没有条款字段，不编造条款。
        clauses: [],
      });
    }
  }

  for (const w of facts.workspaces ?? []) {
    tasks.push({
      id: `live-ws-${w.id}`,
      remoteId: w.id,
      title: w.title,
      summary: `${w.statusLabel} · ${w.shape}`,
      status: w.statusLabel.includes("完成") ? "done" : w.statusLabel.includes("待") ? "pending" : "doing",
      // 后端没给百分比，不猜 50/100；原百分比位置显示真实状态文字。
      statusLabel: w.statusLabel,
      due: w.statusLabel,
    });
  }

  if (view) {
    deliverables.push({
      id: `live-del-${view.id}`,
      title: view.text,
      summary: `${view.statusLabel} · 执行单元 ${view.kernel.doneCount}/${view.kernel.unitCount}`,
      metric: `${view.kernel.doneCount}/${view.kernel.unitCount}`,
      tag: "现场",
    });
  }

  return { decisions, tasks, deliverables, isLiveBackend: true };
}
