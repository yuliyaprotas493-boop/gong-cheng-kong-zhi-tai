// 解析：把已校验的界面声明与当前真实工作状态合成为可渲染树。
// 绑定只读事实；事实缺失显示“未读到”，不补零、不猜测。每次解析记录节点身份，供增量更新比较。
import { LIMITS, isBinding, type Condition, type FactValue, type Node, type Scalar, type Surface } from "./protocol";
import { lookupFact, type FactAction, type WorkFacts } from "./facts";

export type ResolvedAction = { id: string; label: string; effect: string; enabled: boolean; reason?: string; confirm?: string; tone?: string; input?: string };

export type ResolvedNode = {
  key: string;
  type: string;
  props: Record<string, Scalar | Scalar[]>;
  action?: ResolvedAction;
  children: ResolvedNode[];
  /** 内容指纹：用于增量更新判断节点是否变化 */
  signature: string;
};

export type ResolveContext = { facts: WorkFacts; local: Record<string, Scalar>; item?: unknown; itemKey?: string };

export type ResolveReport = { tree: ResolvedNode | null; missingFacts: string[]; unavailableActions: string[] };

const MISSING = "未读到";

export function resolveSurface(surface: Surface, facts: WorkFacts, local: Record<string, Scalar> = {}): ResolveReport {
  const report: ResolveReport = { tree: null, missingFacts: [], unavailableActions: [] };
  report.tree = resolveNode(surface.root, { facts, local }, report);
  return report;
}

function value(v: unknown, ctx: ResolveContext, report: ResolveReport): Scalar | Scalar[] | undefined {
  if (isBinding(v)) {
    const path = v.$fact;
    if (path.startsWith("local.")) { const lv = ctx.local[path.slice(6)]; return lv === undefined ? null : lv; }
    const f = lookupFact(ctx.facts, path, ctx.item);
    if (f === undefined) { report.missingFacts.push(path); return undefined; }
    if (f === null || typeof f !== "object") return f as Scalar;
    if (Array.isArray(f) && f.every((x) => x === null || typeof x !== "object")) return f as Scalar[];
    return JSON.stringify(f);
  }
  return v as Scalar;
}

function merged(node: Node): Record<string, unknown> {
  return { ...(node.props ?? {}), ...(node.bind ?? {}) };
}

function checkCondition(c: Condition | undefined, ctx: ResolveContext): boolean {
  if (!c) return true;
  const v = c.fact.startsWith("local.") ? ctx.local[c.fact.slice(6)] : lookupFact(ctx.facts, c.fact, ctx.item);
  if (c.exists !== undefined && (v !== undefined && v !== null) !== c.exists) return false;
  if (c.eq !== undefined && v !== c.eq) return false;
  if (c.ne !== undefined && v === c.ne) return false;
  if (c.truthy !== undefined && Boolean(v) !== c.truthy) return false;
  if (c.gt !== undefined && !(typeof v === "number" && v > c.gt)) return false;
  if (c.in !== undefined && !c.in.includes(v as Scalar)) return false;
  return true;
}

function template(s: string, item: unknown): string {
  return s.replace(/\$item\.([A-Za-z0-9_.]+)/g, (_, p) => { const v = lookupFact({} as WorkFacts, "$item." + p, item); return v === undefined || v === null ? "" : String(v); });
}

function resolveAction(node: Node, ctx: ResolveContext, report: ResolveReport): ResolvedAction | undefined {
  if (!node.action) return undefined;
  let id = node.action.$action;
  if (ctx.item !== undefined && id.includes("$item.")) id = template(id, ctx.item);
  if (id.includes("$item.")) return { id, label: "", effect: "", enabled: false, reason: "动作引用的元素不存在" };
  let found: FactAction | undefined = ctx.facts.actions.find((a) => a.id === id);
  if (!found && id.startsWith("goal.open:")) {
    const gid = id.slice("goal.open:".length);
    const g = ctx.facts.goals.find((x) => x.id === gid);
    if (g) found = { id, label: "打开", effect: "", kind: "read", enabled: !g.disabled, reason: g.disabled ? "登记已变化，请核对" : undefined };
  }
  if (!found) { report.unavailableActions.push(id); return { id, label: "", effect: "", enabled: false, reason: "当前工作状态没有这个可执行动作" }; }
  return { id, label: found.label, effect: found.effect, enabled: found.enabled, reason: found.reason, confirm: found.confirm, tone: found.tone, input: found.input ? template(found.input, ctx.item) : undefined };
}

function resolveNode(node: Node, ctx: ResolveContext, report: ResolveReport): ResolvedNode | null {
  if (!checkCondition(node.when, ctx)) return null;
  const props: Record<string, Scalar | Scalar[]> = {};
  for (const [k, v] of Object.entries(merged(node))) {
    const r = value(v, ctx, report);
    if (r === undefined) props[k] = k === "items" ? [] : MISSING;
    else if (typeof r === "string" && ctx.item !== undefined && k === "name") props[k] = template(r, ctx.item);
    else props[k] = r;
  }
  if (node.type === "Repeat") {
    const src = typeof (merged(node).source) === "string" ? String(merged(node).source) : "";
    const arr = lookupFact(ctx.facts, src, ctx.item);
    const items = Array.isArray(arr) ? arr.slice(0, LIMITS.maxRepeatItems) : [];
    const children: ResolvedNode[] = [];
    items.forEach((item, i) => {
      const itemKey = item && typeof item === "object" && !Array.isArray(item) && typeof (item as Record<string, FactValue>).id === "string" ? String((item as Record<string, FactValue>).id)
        : item && typeof item === "object" && !Array.isArray(item) && typeof (item as Record<string, FactValue>).key === "string" ? String((item as Record<string, FactValue>).key) : String(i);
      for (const t of node.item ?? []) {
        const r = resolveNode(t, { ...ctx, item, itemKey }, report);
        if (r) children.push(prefixKeys(r, node.id + "[" + itemKey + "]/"));
      }
    });
    if (!items.length && typeof props.empty === "string") children.push(leaf(node.id + "[empty]", "Empty", { text: props.empty }));
    return finish({ key: node.id, type: "Stack", props: { gap: 2 }, children });
  }
  const children: ResolvedNode[] = [];
  for (const c of node.children ?? []) { const r = resolveNode(c, ctx, report); if (r) children.push(r); }
  return finish({ key: node.id, type: node.type, props, action: resolveAction(node, ctx, report), children });
}

function prefixKeys(n: ResolvedNode, prefix: string): ResolvedNode {
  return { ...n, key: prefix + n.key, children: n.children.map((c) => prefixKeys(c, prefix)) };
}

function leaf(key: string, type: string, props: Record<string, Scalar>): ResolvedNode { return finish({ key, type, props, children: [] }); }

function finish(n: Omit<ResolvedNode, "signature">): ResolvedNode {
  const signature = JSON.stringify([n.type, n.props, n.action ?? null]);
  return { ...n, signature };
}
