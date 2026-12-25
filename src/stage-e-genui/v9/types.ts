export type V9Mode =
  | "idle"
  | "wheel"
  | "voice"
  | "drawer"
  | "input"
  | "sheet"
  | "ai_book";

export type V9Space = "home" | "decisions" | "tasks" | "deliverables" | "global";

/** 决策回执：后端确认 / 仅本机 / 失败 / 结果未知，四者不得混报。 */
export interface V9IntentResult {
  status: "confirmed" | "local-only" | "failed" | "unknown";
  message: string;
}
export type V9Theme = "light" | "dark" | "paper";
export type V9Density = "comfortable" | "compact";
export type V9Layout = "flow" | "bento" | "compact";
export type V9QuoteKind = "decision" | "task" | "deliverable" | "create";

export interface V9Clause {
  id: string;
  text: string;
  keep: boolean;
}

export interface V9DecisionOption {
  key: string;
  label: string;
  note: string;
}

export interface V9Decision {
  id: string;
  title: string;
  summary: string;
  options: V9DecisionOption[];
  selected: string;
  clauses: V9Clause[];
  committed: string | null;
  held?: boolean;
  kind?: "approval" | "question";
  pending?: boolean;
  /** 过程展示：后端没给的字段留空，界面标暂无，不编造。 */
  process?: { proposer?: string; opponents?: string; reason?: string; evidence?: string };
  /** Optional Stage E backend action prefix (e.g., decisionId from WorkbenchView) */
  remoteId?: string;
}

export interface V9Task {
  id: string;
  title: string;
  summary: string;
  status: "doing" | "pending" | "done";
  statusLabel?: string;
  /** 后端没给进度就不填，界面不猜百分比。 */
  progress?: number;
  due?: string;
  steps?: string[];
  remoteId?: string;
}

export interface V9Deliverable {
  id: string;
  title: string;
  summary: string;
  metric: string;
  tag?: string;
  body?: string;
  /** 人话摘要（结论 / 进度 / 费用），聚焦展开时显示；不含路径或日志。 */
  lines?: string[];
  /** 人话步骤（标题 + 状态），全屏详情里显示。 */
  steps?: { title: string; status: string }[];
  facts?: { label: string; value: string }[];
}

export interface V9QuoteAttachment {
  kind: V9QuoteKind;
  title: string;
}

export interface V9ChatMessage {
  id: string;
  role: "user" | "ai";
  text: string;
  time: string;
  attachments?: V9QuoteAttachment[];
  quote?: string | null;
  reactions?: string[];
}

export interface V9ChatThread {
  id: string;
  title: string;
  messages: V9ChatMessage[];
  updatedAt: number;
}

export interface V9Prefs {
  theme: V9Theme;
  density: V9Density;
  layout: Record<V9Space, V9Layout>;
}

export interface V9ReturnOrigin {
  space: V9Space;
  scrollTop: number;
}

export interface V9SheetTarget {
  kind: V9QuoteKind;
  id: string;
}
