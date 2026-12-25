// V9「成果」的人话摘要：只从后端真实字段取结论、进度、费用和步骤，
// 不展示文件路径、字节数、原始日志或机器字段。后端没给的就不显示，不编造。
import type { WorkbenchView } from "../workbenchFacts";
import { readCost, readStructuredViews } from "../structuredRead";

export interface V9ResultStep { title: string; status: string }

type Rec = Record<string, unknown>;
const str = (v: unknown): string => (typeof v === "string" ? v.trim() : "");

/** 去掉机器尾巴（如“：goal_status=blocked；…”），只留人能读的结论。 */
function plainVerdict(view: Rec): string {
  const label = str(view.verdictLabel);
  const head = label.split(/[：:]/)[0].trim();
  if (head && !/[=_/]/.test(head)) {
    if (view.integrity_passed === false) return head + " · 现场记录不完整";
    return head;
  }
  return str(view.statusLabel);
}

function plainCost(view: Rec): string {
  const basis = readCost(view).basis;
  if (basis === "local_zero_cost") return "本机执行 · 零费用";
  if (basis === "unknown_model_cost") return "费用未知";
  if (basis === "known_model_cost") return "已记录费用";
  return "";
}

/** 步骤标题里的目录写法改成普通说法，不把路径露给人看。 */
function humanizeStep(title: string): string {
  return title
    .replace(/\bproject\//g, "项目")
    .replace(/(?:^|\s)(?:\/|[A-Za-z]:\\)?[\w.-]+(?:\/[\w.-]+)+\/?/g, "")
    .replace(/\s{2,}/g, " ")
    .trim();
}

export function v9ResultSteps(view: WorkbenchView | null | undefined): V9ResultStep[] {
  if (!view) return [];
  const table = readStructuredViews(view).items.find((it) => it.type === "Table");
  if (!table || table.type !== "Table") return [];
  return table.rows
    .map((row) => ({ title: humanizeStep(str(row.purpose)), status: str(row.stateLabel) }))
    .filter((s) => s.title);
}

export function v9ResultSummary(view: WorkbenchView): { verdict: string; progress: string; cost: string; lines: string[]; facts: { label: string; value: string }[] } {
  const v = view as Rec;
  const kernel = (v.kernel ?? {}) as Rec;
  const done = typeof kernel.doneCount === "number" ? kernel.doneCount : null;
  const total = typeof kernel.unitCount === "number" ? kernel.unitCount : null;
  const verdict = plainVerdict(v);
  const progress = done !== null && total !== null && total > 0 ? `已完成 ${done}/${total} 步` : "";
  const cost = plainCost(v);
  const facts = [{ label: "结论", value: verdict }, { label: "进度", value: progress }, { label: "费用", value: cost }].filter((f) => f.value);
  return { verdict, progress, cost, lines: facts.map((f) => f.value), facts };
}
