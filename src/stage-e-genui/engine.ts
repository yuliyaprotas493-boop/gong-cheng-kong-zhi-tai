// 界面生成管线：模型声明（可选）→ 规范化 → 校验 → 解析 → 增量对齐。
// 模型声明被拒绝时，回退到由真实工作状态生成的界面，并如实说明拒绝原因；不显示半成品。
import type { Surface } from "./protocol";
import { validateSurface, type Issue } from "./validate";
import { resolveSurface, type ResolvedNode } from "./resolve";
import { reconcile, type Diff } from "./incremental";
import { projectSurface } from "./compose";
import type { Scalar } from "./protocol";
import type { WorkFacts } from "./facts";

export type EngineState = { tree: ResolvedNode | null };

export type EngineResult = {
  tree: ResolvedNode | null;
  diff: Diff;
  source: "model" | "state-projection";
  rejected: Issue[];
  warnings: Issue[];
  missingFacts: string[];
  unavailableActions: string[];
};

export function actionIds(facts: WorkFacts): Set<string> {
  const ids = new Set(facts.actions.map((a) => a.id));
  for (const g of facts.goals) ids.add("goal.open:" + g.id);
  return ids;
}

export function buildSurface(facts: WorkFacts, modelDeclaration: unknown, previous: ResolvedNode | null, local: Record<string, Scalar> = {}): EngineResult {
  let surface: Surface;
  let source: EngineResult["source"] = "state-projection";
  let rejected: Issue[] = [];
  let warnings: Issue[] = [];
  if (modelDeclaration !== undefined && modelDeclaration !== null) {
    const v = validateSurface(modelDeclaration, { facts, actionIds: actionIds(facts) });
    if (v.ok) { surface = v.surface; source = "model"; warnings = v.warnings; }
    else { rejected = (v as { issues: Issue[] }).issues; surface = projectSurface(facts); }
  } else surface = projectSurface(facts);
  // 宿主投影也经过同一校验器，保证两条来源遵守同一契约。
  if (source === "state-projection") {
    const v = validateSurface(surface, { facts, actionIds: actionIds(facts) });
    if (!v.ok) return { tree: null, diff: { added: [], changed: [], removed: [], unchanged: 0, reused: 0 }, source, rejected: [...rejected, ...(v as { issues: Issue[] }).issues], warnings, missingFacts: [], unavailableActions: [] };
  }
  const resolved = resolveSurface(surface, facts, local);
  const { tree, diff } = reconcile(previous, resolved.tree);
  return { tree, diff, source, rejected, warnings, missingFacts: resolved.missingFacts, unavailableActions: resolved.unavailableActions };
}
