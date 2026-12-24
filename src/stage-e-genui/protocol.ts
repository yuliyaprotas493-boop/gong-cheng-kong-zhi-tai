// E 阶段第 4 路 · 生成式前端协议 stage-e.genui/1
//
// 借鉴《种种》GenUI 的分层思想（只借鉴设计，不复制其源码）：
// 能力目录（原语注册表）单一来源 → 模型/宿主自由组合声明 → 无歧义规范化 →
// 严格校验 → 解析绑定（只读真实工作状态）→ 渲染 → 局部交互与正式行动分开。
// 协议只约定运行时确实需要核验的结构；表达方式不预设业务页面或卡片。

export const PROTOCOL = "stage-e.genui/1" as const;

export type Scalar = string | number | boolean | null;
export type FactValue = Scalar | FactValue[] | { [key: string]: FactValue };

/** 绑定：只读引用真实工作状态中的一个事实路径，例如 "goal.phaseLabel"。 */
export type Binding = { $fact: string };
export const isBinding = (v: unknown): v is Binding =>
  !!v && typeof v === "object" && !Array.isArray(v) && Object.keys(v).length === 1 && typeof (v as Binding).$fact === "string";

export type Condition =
  | { fact: string; exists?: boolean; eq?: Scalar; ne?: Scalar; truthy?: boolean; gt?: number; in?: Scalar[] };

/** 正式行动：只能引用事实里宿主给出的动作 id，界面声明本身不携带任何权限。 */
export type ActionRef = { $action: string };
export const isActionRef = (v: unknown): v is ActionRef =>
  !!v && typeof v === "object" && !Array.isArray(v) && Object.keys(v).length === 1 && typeof (v as ActionRef).$action === "string";

export type Node = {
  id: string;
  type: string;
  props?: Record<string, Scalar | Binding>;
  bind?: Record<string, Binding>;
  when?: Condition;
  action?: ActionRef;
  /** 每个元素的模板；元素字段以 "$item.字段" 引用。 */
  item?: Node[];
  children?: Node[];
};

export type Surface = {
  protocol: typeof PROTOCOL;
  /** 这份界面所依据的工作状态版本；与当前事实不一致时视为过期。 */
  basedOn: string;
  /** 生成者：宿主事实投影（fallback）或模型声明。 */
  origin: "state-projection" | "model";
  title?: string;
  root: Node;
};

export type Category = "layout" | "display" | "input" | "action" | "repeat";

export type PrimitiveSpec = {
  type: string;
  category: Category;
  /** 给模型看的短用途说明；模型供给与校验同源。 */
  description: string;
  props: Record<string, "string" | "number" | "boolean" | readonly (string | number)[]>;
  required?: readonly string[];
  children: boolean;
  /** 局部交互可写的本地状态键属性（只改浏览器内局部状态，不产生正式行动）。 */
  local?: string;
  action?: boolean;
  repeat?: boolean;
};

// 通用原语目录：布局、展示、输入、动作、重复。没有“任务卡”“审批卡”之类的业务组件，
// 业务语义全部来自真实工作状态；同一目录既供给模型，也用于校验与渲染。
export const PRIMITIVES: readonly PrimitiveSpec[] = [
  { type: "Stack", category: "layout", description: "纵向排列子节点，用于分区与阅读顺序。", props: { gap: [0, 1, 2, 3, 4], label: "string" }, children: true },
  { type: "Row", category: "layout", description: "横向排列少量短信息或操作，窄屏自动折行。", props: { gap: [0, 1, 2, 3, 4], align: ["start", "center", "end"], justify: ["start", "between", "end"] }, children: true },
  { type: "Grid", category: "layout", description: "等宽网格，适合并列对照；窄屏自动折叠。", props: { columns: [1, 2, 3, 4], gap: [0, 1, 2, 3, 4] }, children: true },
  { type: "Section", category: "layout", description: "带标题的区域；只在内容需要共同边界时使用。", props: { title: "string", tone: ["plain", "surface", "attention"] }, children: true },
  { type: "Callout", category: "layout", description: "重点提示、研究结论或决策依据容器，支持标题与语义语气。", props: { title: "string", tone: ["info", "attention", "good", "warn"] }, children: true },
  { type: "Tabs", category: "layout", description: "局部状态分页切换，减少手机端长列表堆叠；不产生正式行动。", props: { name: "string", labels: "string", defaultTab: "string" }, required: ["name", "labels"], children: true, local: "tab" },
  { type: "Disclosure", category: "layout", description: "可展开的次要内容，局部交互，不产生正式行动。", props: { title: "string", open: "boolean" }, children: true, local: "open" },
  { type: "Heading", category: "display", description: "标题。", props: { text: "string", level: [1, 2, 3] }, required: ["text"], children: false },
  { type: "Text", category: "display", description: "正文或说明。", props: { text: "string", tone: ["normal", "muted", "strong"] }, required: ["text"], children: false },
  { type: "Prose", category: "display", description: "结构化长文本（研究报告、方案说明、交付物正文），安全解析常见 Markdown 段落、列表与代码。", props: { text: "string", tone: ["normal", "muted", "lead"], copyable: "boolean" }, required: ["text"], children: false },
  { type: "Field", category: "display", description: "名称与值成对出现；值未知时显示“未读到”，不补零。", props: { label: "string", value: "string" }, required: ["label"], children: false },
  { type: "Metric", category: "display", description: "一个关键数值及其口径说明；数值必须来自事实绑定。", props: { label: "string", value: "string", unit: "string", note: "string" }, required: ["label"], children: false },
  { type: "Status", category: "display", description: "状态文字与语气；语气按利弊而非颜色习惯。", props: { text: "string", tone: ["neutral", "active", "good", "warn", "bad"] }, required: ["text"], children: false },
  { type: "Progress", category: "display", description: "已完成数/总数；两者都必须来自事实，界面不估算进度。", props: { label: "string", done: "number", total: "number" }, required: ["label"], children: false },
  { type: "List", category: "display", description: "字符串列表，来自事实绑定。", props: { label: "string", items: "string" }, children: false },
  { type: "Code", category: "display", description: "等宽原文（产物、日志、证据），只读，可复制。", props: { text: "string", label: "string", copyable: "boolean" }, required: ["text"], children: false },
  { type: "Notice", category: "display", description: "需要人注意的真实情况，例如未连接、过期、被拒绝的声明。", props: { text: "string", tone: ["info", "warn", "bad"] }, required: ["text"], children: false },
  { type: "Empty", category: "display", description: "真实空状态说明；不放示例数据。", props: { text: "string" }, required: ["text"], children: false },
  { type: "Divider", category: "display", description: "分隔线。", props: {}, children: false },
  { type: "Repeat", category: "repeat", description: "对事实中的数组逐项展开 item 模板，例如每个步骤、每个待决定事项。", props: { source: "string", empty: "string" }, required: ["source"], children: false, repeat: true },
  { type: "GoalInput", category: "input", description: "目标输入：用户写下想做什么与边界；提交只是把目标交给宿主，是否执行由宿主与授权决定。", props: { label: "string", placeholder: "string", submitLabel: "string" }, children: false, local: "draft", action: true },
  { type: "TextInput", category: "input", description: "单行或多行文字输入，写入局部状态 name。", props: { name: "string", label: "string", placeholder: "string", multiline: "boolean" }, required: ["name", "label"], children: false, local: "value" },
  { type: "Choice", category: "input", description: "从事实给出的选项中单选，写入局部状态 name。", props: { name: "string", label: "string", options: "string" }, required: ["name", "label"], children: false, local: "value" },
  { type: "Button", category: "action", description: "触发一个宿主给出的正式行动；行动必须引用事实 actions 中存在且当前可用的 id。", props: { label: "string", tone: ["primary", "secondary", "ghost"] }, required: ["label"], children: false, action: true },
];

export const PRIMITIVE_BY_TYPE: ReadonlyMap<string, PrimitiveSpec> = new Map(PRIMITIVES.map((p) => [p.type, p]));

export const LIMITS = Object.freeze({
  maxNodes: 400,
  maxDepth: 16,
  maxString: 4000,
  maxIdLength: 80,
  maxRepeatItems: 200,
});

/** 由同一注册表生成给模型的能力目录说明（同源供给，不维护第二份）。 */
export function capabilityCatalogText(): string {
  const lines = PRIMITIVES.map((p) => {
    const props = Object.entries(p.props).map(([k, v]) => `${k}:${Array.isArray(v) ? (v as readonly unknown[]).join("|") : v}`);
    const extra = [p.children ? "children" : "", p.repeat ? "item" : "", p.action ? "action" : ""].filter(Boolean);
    return `- ${p.type}{${[...props, ...extra].join(", ")}}：${p.description}`;
  });
  return [
    `界面声明协议 ${PROTOCOL}。你决定表达方式：可以只用文字，也可以组合下列通用原语；不设组件数量、出场或布局配额。`,
    "事实只能通过 {\"$fact\":\"路径\"} 引用，不能在界面里写入进度、状态、费用等事实值。",
    "正式行动只能通过 {\"$action\":\"动作id\"} 引用宿主在事实 actions 中给出的动作；声明不能创造新权限。",
    "Repeat 的 item 模板中用 {\"$fact\":\"$item.字段\"} 引用当前元素。",
    ...lines,
  ].join("\n");
}
