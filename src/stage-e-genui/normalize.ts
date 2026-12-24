// 无歧义规范化：接住模型常见、且只有一种解释的写法偏差；有歧义的不猜，留给校验拒绝。
// 不改语义、不补内容。每次修正都记录在 notes 中，便于审查。
import { PRIMITIVE_BY_TYPE } from "./protocol";

export type NormalizeNote = { path: string; change: string };

const TYPE_ALIASES: Record<string, string> = {
  Column: "Stack", VStack: "Stack", Vertical: "Stack",
  HStack: "Row", Horizontal: "Row",
  Title: "Text", Paragraph: "Text", Label: "Text",
  Caption: "Text",
  Card: "Section", Panel: "Section", Group: "Section",
  Badge: "Status", Tag: "Status", Pill: "Status",
  Markdown: "Prose", RichText: "Prose",
  Accordion: "Disclosure", Collapse: "Disclosure",
  KV: "Field", KeyValue: "Field",
  Input: "TextInput",
};

const isRecord = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);

export function normalizeSurface(input: unknown): { value: unknown; notes: NormalizeNote[] } {
  const notes: NormalizeNote[] = [];
  let value = input;
  if (typeof value === "string") {
    // 模型把声明包在 JSON 围栏里：只有整段就是一个围栏时才剥掉。
    const fence = String.fromCharCode(96, 96, 96);
    const trimmed = value.trim();
    let body: string | null = null;
    if (trimmed.startsWith(fence) && trimmed.endsWith(fence) && trimmed.length > 6) {
      body = trimmed.slice(3, -3).replace(/^json\s*/, "");
    }
    try { value = JSON.parse(body ?? trimmed); if (body !== null) notes.push({ path: "$", change: "剥去 JSON 围栏" }); } catch { return { value: input, notes }; }
  }
  if (!isRecord(value)) return { value, notes };
  const out: Record<string, unknown> = { ...value };
  if (out.root === undefined && isRecord(out.surface)) { Object.assign(out, out.surface); delete out.surface; notes.push({ path: "$", change: "展开 surface 包裹" }); }
  if (out.root === undefined && typeof out.type === "string") {
    const { protocol, basedOn, origin, title, ...node } = out;
    return { value: { protocol, basedOn, origin, title, root: normalizeNode(node, "root", notes) }, notes };
  }
  if (out.root !== undefined) out.root = normalizeNode(out.root, "root", notes);
  return { value: out, notes };
}

function normalizeNode(raw: unknown, path: string, notes: NormalizeNote[]): unknown {
  if (typeof raw === "string") { notes.push({ path, change: "裸文字转为 Text" }); return { type: "Text", props: { text: raw } }; }
  if (!isRecord(raw)) return raw;
  const node: Record<string, unknown> = { ...raw };
  if (typeof node.type === "string") {
    const alias = TYPE_ALIASES[node.type];
    if (alias) { notes.push({ path, change: "类型别名 " + node.type + "→" + alias }); node.type = alias; }
    else {
      const hit = [...PRIMITIVE_BY_TYPE.keys()].find((t) => t.toLowerCase() === (node.type as string).toLowerCase());
      if (hit && hit !== node.type) { notes.push({ path, change: "类型大小写 " + node.type + "→" + hit }); node.type = hit; }
    }
  }
  const spec = typeof node.type === "string" ? PRIMITIVE_BY_TYPE.get(node.type) : undefined;
  // 节点层参数搬进 props（只搬该原语已声明的属性名，且 props 中没有同名键）。
  if (spec) {
    const props: Record<string, unknown> = isRecord(node.props) ? { ...node.props } : {};
    for (const key of Object.keys(spec.props)) {
      if (key in node && !(key in props)) { props[key] = node[key]; delete node[key]; notes.push({ path, change: key + " 收进 props" }); }
      else if (key in node && key in props && JSON.stringify(node[key]) === JSON.stringify(props[key])) { delete node[key]; }
    }
    for (const [key, v] of Object.entries(props)) {
      const b = bindingShorthand(v);
      if (b) { props[key] = b; notes.push({ path, change: key + " 绑定简写归一" }); }
    }
    if (Object.keys(props).length) node.props = props;
  }
  if (typeof node.action === "string") { node.action = { $action: node.action }; notes.push({ path, change: "action 字符串归一" }); }
  else if (isRecord(node.action) && typeof node.action.action === "string" && Object.keys(node.action).length === 1) { node.action = { $action: node.action.action }; notes.push({ path, change: "action 简写归一" }); }
  if (Array.isArray(node.children)) node.children = node.children.map((c, i) => normalizeNode(c, path + ".children[" + i + "]", notes));
  if (Array.isArray(node.item)) node.item = node.item.map((c, i) => normalizeNode(c, path + ".item[" + i + "]", notes));
  return node;
}

function bindingShorthand(v: unknown): { $fact: string } | null {
  if (typeof v === "string") { const m = v.match(/^\$fact:(.+)$/); return m ? { $fact: m[1] } : null; }
  if (isRecord(v) && !("$fact" in v)) {
    const keys = Object.keys(v);
    if (keys.length === 1 && (keys[0] === "fact" || keys[0] === "ref") && typeof v[keys[0]] === "string") return { $fact: v[keys[0]] as string };
  }
  return null;
}

/** 为缺少 id 的节点按路径补稳定 id（路径即身份，便于增量更新复用）。 */
export function assignIds(node: unknown, path = "n"): unknown {
  if (!isRecord(node)) return node;
  const out: Record<string, unknown> = { ...node };
  if (typeof out.id !== "string" || !out.id) out.id = path;
  if (Array.isArray(out.children)) out.children = out.children.map((c, i) => assignIds(c, path + "." + i));
  if (Array.isArray(out.item)) out.item = out.item.map((c, i) => assignIds(c, path + ".t" + i));
  return out;
}
