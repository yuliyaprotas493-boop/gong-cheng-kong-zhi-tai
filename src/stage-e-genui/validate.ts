// 严格校验：封闭词表、封闭字段、绑定路径必须在事实中可解析、正式行动必须是宿主给出的动作。
// 不合法就带路径和原因拒绝，不猜、不替换成别的组件。
import {
  LIMITS, PROTOCOL, PRIMITIVE_BY_TYPE, isActionRef, isBinding,
  type Node, type Scalar, type Surface,
} from "./protocol";
import { assignIds, normalizeSurface, type NormalizeNote } from "./normalize";
import { lookupFact, type WorkFacts } from "./facts";

export type Issue = { path: string; code: string; message: string };
export type ValidationResult =
  | { ok: true; surface: Surface; notes: NormalizeNote[]; warnings: Issue[] }
  | { ok: false; issues: Issue[]; notes: NormalizeNote[] };

const isRecord = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const NODE_KEYS = new Set(["id", "type", "props", "bind", "when", "action", "item", "children"]);
const SURFACE_KEYS = new Set(["protocol", "basedOn", "origin", "title", "root"]);
const CONDITION_KEYS = new Set(["fact", "exists", "eq", "ne", "truthy", "gt", "in"]);
/** 这些属性表达事实，模型声明里必须绑定事实，不能写字面值冒充。 */
const FACT_ONLY_PROPS: Record<string, readonly string[]> = {
  Metric: ["value"], Progress: ["done", "total"], Status: ["text"], List: ["items"],
};

export type ValidateOptions = {
  facts: WorkFacts;
  /** 允许的动作 id（来自事实 actions）。 */
  actionIds: ReadonlySet<string>;
  /** 是否要求 basedOn 与当前事实版本一致。 */
  checkFreshness?: boolean;
};

export function validateSurface(input: unknown, options: ValidateOptions): ValidationResult {
  const { value, notes } = normalizeSurface(input);
  const issues: Issue[] = [];
  const warnings: Issue[] = [];
  if (!isRecord(value)) return { ok: false, issues: [{ path: "$", code: "not_object", message: "界面声明必须是对象" }], notes };
  for (const k of Object.keys(value)) if (!SURFACE_KEYS.has(k)) issues.push({ path: "$." + k, code: "unknown_key", message: "未知字段 " + k });
  if (value.protocol !== PROTOCOL) issues.push({ path: "$.protocol", code: "protocol", message: "协议必须是 " + PROTOCOL });
  if (typeof value.basedOn !== "string") issues.push({ path: "$.basedOn", code: "based_on", message: "缺少所依据的工作状态版本" });
  else if (options.checkFreshness !== false && value.basedOn !== options.facts.revision) warnings.push({ path: "$.basedOn", code: "stale", message: "界面声明基于旧的工作状态，已按当前状态重新解析绑定" });
  if (value.origin !== "model" && value.origin !== "state-projection") issues.push({ path: "$.origin", code: "origin", message: "origin 必须是 model 或 state-projection" });
  if (value.title !== undefined && typeof value.title !== "string") issues.push({ path: "$.title", code: "type", message: "title 必须是文字" });
  const root = assignIds(value.root);
  const ctx = { count: 0, ids: new Set<string>(), issues, options, modelAuthored: value.origin === "model" };
  validateNode(root, "$.root", 1, ctx, false);
  if (issues.length) return { ok: false, issues, notes };
  return { ok: true, surface: { ...(value as object), root } as Surface, notes, warnings };
}

type Ctx = { count: number; ids: Set<string>; issues: Issue[]; options: ValidateOptions; modelAuthored: boolean };

function validateNode(raw: unknown, path: string, depth: number, ctx: Ctx, inItem: boolean) {
  const bad = (code: string, message: string, p = path) => ctx.issues.push({ path: p, code, message });
  if (!isRecord(raw)) return bad("not_node", "节点必须是对象");
  if (++ctx.count > LIMITS.maxNodes) return bad("too_many_nodes", "节点数超过上限 " + LIMITS.maxNodes);
  if (depth > LIMITS.maxDepth) return bad("too_deep", "嵌套超过上限 " + LIMITS.maxDepth);
  for (const k of Object.keys(raw)) if (!NODE_KEYS.has(k)) bad("unknown_key", "未知字段 " + k, path + "." + k);
  const node = raw as unknown as Node;
  if (typeof node.id !== "string" || !node.id || node.id.length > LIMITS.maxIdLength) bad("id", "节点 id 不合法");
  else if (ctx.ids.has(node.id)) bad("duplicate_id", "节点 id 重复：" + node.id);
  else ctx.ids.add(node.id);
  const spec = typeof node.type === "string" ? PRIMITIVE_BY_TYPE.get(node.type) : undefined;
  if (!spec) return bad("unknown_type", "未登记的原语：" + String(node.type));

  const props: Record<string, unknown> = {};
  if (node.props !== undefined && !isRecord(node.props)) bad("props", "props 必须是对象");
  if (node.bind !== undefined && !isRecord(node.bind)) bad("bind", "bind 必须是对象");
  Object.assign(props, isRecord(node.props) ? node.props : {}, isRecord(node.bind) ? node.bind : {});
  for (const [key, v] of Object.entries(props)) {
    const kind = spec.props[key];
    if (kind === undefined) { bad("unknown_prop", spec.type + " 没有属性 " + key, path + ".props." + key); continue; }
    if (isBinding(v)) { checkFactPath(v.$fact, path + ".props." + key, ctx, inItem); continue; }
    if (spec.repeat && key === "source") { if (typeof v !== "string") bad("type", "source 必须是事实路径", path); else checkFactPath(v, path + ".props.source", ctx, inItem, true); continue; }
    if (ctx.modelAuthored && FACT_ONLY_PROPS[spec.type]?.includes(key)) { bad("literal_fact", spec.type + "." + key + " 表达事实，必须绑定真实工作状态，不能写字面值", path + ".props." + key); continue; }
    if (Array.isArray(kind)) { if (!(kind as readonly unknown[]).includes(v as never)) bad("enum", key + " 取值不在允许范围", path + ".props." + key); }
    else if (kind === "string") { if (typeof v !== "string" && typeof v !== "number") bad("type", key + " 必须是文字", path + ".props." + key); else if (String(v).length > LIMITS.maxString) bad("too_long", key + " 超过长度上限", path + ".props." + key); }
    else if (kind === "number") { if (typeof v !== "number" || !Number.isFinite(v)) bad("type", key + " 必须是数字", path + ".props." + key); }
    else if (kind === "boolean") { if (typeof v !== "boolean") bad("type", key + " 必须是真/假", path + ".props." + key); }
  }
  for (const key of spec.required ?? []) if (!(key in props) && !(spec.repeat && key === "source")) bad("missing_prop", spec.type + " 缺少 " + key);

  if (node.when !== undefined) {
    if (!isRecord(node.when) || typeof node.when.fact !== "string") bad("when", "when 必须给出 fact 路径");
    else {
      for (const k of Object.keys(node.when)) if (!CONDITION_KEYS.has(k)) bad("unknown_key", "when 未知字段 " + k);
      checkFactPath(node.when.fact, path + ".when.fact", ctx, inItem);
    }
  }
  if (spec.action) {
    if (node.action !== undefined) {
      if (!isActionRef(node.action)) bad("action", "action 必须是 {\"$action\":\"动作id\"}");
      else if (!ctx.options.actionIds.has(node.action.$action) && !/^goal\.open:/.test(node.action.$action) && !/^item\./.test(node.action.$action)) {
        // 引用了不存在的动作：不执行，渲染为不可用并说明，而不是整页拒绝。
      }
    }
  } else if (node.action !== undefined) bad("action_not_allowed", spec.type + " 不能携带正式行动");

  if (node.children !== undefined) {
    if (!spec.children) bad("children_not_allowed", spec.type + " 不能有子节点");
    else if (!Array.isArray(node.children)) bad("children", "children 必须是数组");
    else node.children.forEach((c, i) => validateNode(c, path + ".children[" + i + "]", depth + 1, ctx, inItem));
  }
  if (node.item !== undefined) {
    if (!spec.repeat) bad("item_not_allowed", spec.type + " 不能有 item 模板");
    else if (!Array.isArray(node.item) || node.item.length === 0) bad("item", "Repeat 需要非空 item 模板");
    else node.item.forEach((c, i) => validateNode(c, path + ".item[" + i + "]", depth + 1, ctx, true));
  } else if (spec.repeat) bad("item", "Repeat 需要 item 模板");
}

function checkFactPath(p: string, path: string, ctx: Ctx, inItem: boolean, wantArray = false) {
  if (p.startsWith("$item.")) {
    if (!inItem) ctx.issues.push({ path, code: "item_outside_repeat", message: "$item 只能在 Repeat 模板里使用" });
    return;
  }
  if (p.startsWith("local.")) return; // 局部状态由浏览器持有，可以尚未写入
  const v = lookupFact(ctx.options.facts, p);
  if (v === undefined) ctx.issues.push({ path, code: "unknown_fact", message: "事实路径不存在：" + p });
  else if (wantArray && v !== null && !Array.isArray(v)) ctx.issues.push({ path, code: "not_array", message: "Repeat 的 source 必须是数组：" + p });
}

export function isScalar(v: unknown): v is Scalar { return v === null || ["string", "number", "boolean"].includes(typeof v); }
