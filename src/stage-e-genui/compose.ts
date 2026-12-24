// 事实驱动的界面生成（宿主侧投影）：没有模型声明时，由真实工作状态本身决定界面结构。
// 这不是固定仪表盘：输出的是与模型声明完全相同的协议结构，结构随现场变化——
// 未连接只给连接说明；没有目标给目标输入；有待决定事项时决定排在最前；
// 步骤之间存在依赖时呈现依赖关系，没有依赖时按顺序呈现；已结束的目标不再给推进操作。
import { PROTOCOL, type Node, type Surface } from "./protocol";
import { assignIds } from "./normalize";
import type { WorkFacts } from "./facts";

const n = (type: string, props?: Node["props"], extra?: Partial<Node>): Node => ({ id: "", type, ...(props ? { props } : {}), ...(extra ?? {}) });
const fact = (p: string) => ({ $fact: p });
const act = (id: string) => ({ $action: id });

export function projectSurface(facts: WorkFacts): Surface {
  const children: Node[] = [];
  if (facts.connection.state !== "connected") {
    children.push(n("Heading", { text: "生成式工作环境", level: 1 }));
    children.push(n("Notice", { text: fact("connection.label"), tone: facts.connection.state === "disconnected" ? "info" : "warn" }));
    if (facts.connection.note) children.push(n("Text", { text: fact("connection.note"), tone: "muted" }));
    children.push(n("Empty", { text: "还没有读到任何真实工作状态。连接本机控制服务后，这里会按真实目标生成工作现场。" }));
    children.push(goalComposer(facts));
    return surface(facts, children);
  }

  if (!facts.goal) {
    children.push(n("Heading", { text: "你想完成什么？", level: 1 }));
    children.push(goalComposer(facts));
    if (facts.goals.length) {
      children.push(n("Section", { title: "已有目标", tone: "plain" }, { children: [
        n("Repeat", { source: "goals" }, { item: [
          n("Row", { gap: 2 }, { children: [
            n("Text", { text: fact("$item.title"), tone: "strong" }),
            n("Status", { text: "登记已变化，请核对", tone: "warn" }, { when: { fact: "$item.disabled", truthy: true } }),
            n("Button", { label: "打开现场", tone: "secondary" }, { action: { $action: "goal.open:$item.id" } }),
          ] }),
        ] }),
      ] }));
    } else {
      children.push(n("Empty", { text: "当前没有已登记的目标。" }));
    }
    for (const note of facts.notices) children.push(n("Notice", { text: note, tone: "warn" }));
    return surface(facts, children);
  }

  const g = facts.goal;
  children.push(n("Row", { gap: 2 }, { children: [
    n("Button", { label: "返回目标列表", tone: "ghost" }, { action: act("goal.close") }),
    n("Button", { label: "刷新现场", tone: "ghost" }, { action: act("goal.refresh") }),
  ] }));
  children.push(n("Heading", { text: fact("goal.title"), level: 1 }));
  children.push(n("Row", { gap: 2 }, { children: [
    n("Status", { text: fact("goal.phaseLabel"), tone: phaseTone(g.phase) }),
    n("Text", { text: "期限 " , tone: "muted" }),
    n("Text", { text: fact("goal.expiresLabel"), tone: "muted" }),
  ] }));

  // 需要人决定的事排在最前：真实待决定事项驱动位置，而不是固定卡片顺序。
  if (g.decisionCount > 0) {
    children.push(n("Section", { title: "需要你决定", tone: "attention" }, { children: [
      n("Repeat", { source: "goal.decisions" }, { item: [decisionNode()] }),
    ] }));
  }

  const hasDeps = g.steps.some((s) => s.deps.length > 0);
  if (g.stepCount > 0) {
    children.push(n("Section", { title: hasDeps ? "工作步骤与先后关系" : "工作步骤", tone: "surface" }, { children: [
      n("Progress", { label: "已接受的步骤", done: fact("goal.acceptedCount"), total: fact("goal.stepCount") }),
      n("Repeat", { source: "goal.steps" }, { item: [
        n("Stack", { gap: 1 }, { children: [
          n("Row", { gap: 2 }, { children: [
            n("Text", { text: fact("$item.index"), tone: "muted" }),
            n("Text", { text: fact("$item.text"), tone: "strong" }),
            n("Status", { text: fact("$item.stateLabel"), tone: "neutral" }),
          ] }),
          n("Row", { gap: 2 }, { children: [
            n("Text", { text: fact("$item.seat"), tone: "muted" }),
            ...(hasDeps ? [n("Text", { text: fact("$item.depsLabel"), tone: "muted" })] : []),
            n("Text", { text: fact("$item.reviewLabel"), tone: "muted" }),
          ] }),
        ] }),
      ] }),
    ] }));
  } else {
    children.push(n("Empty", { text: "这个目标还没有拆出步骤。" }));
  }

  children.push(n("Section", { title: "目标与边界", tone: "plain" }, { children: [
    n("Field", { label: "边界", value: fact("goal.bounds") }),
    n("Field", { label: "验收", value: fact("goal.acceptance") }),
    ...(g.original ? [n("Disclosure", { title: "你的原话", open: false }, { children: [n("Text", { text: fact("goal.original") })] })] : []),
  ] }));

  children.push(n("Section", { title: "投入", tone: "plain" }, { children: [
    n("Row", { gap: 3 }, { children: [
      n("Metric", { label: "执行领取", value: fact("goal.dispatchCount"), note: "次数，不是进度" }),
      n("Metric", { label: "领取上限", value: fact("goal.maxDispatches") }),
      n("Metric", { label: "正在干活", value: fact("goal.activity.workers"), unit: "个" }),
    ] }),
    n("Field", { label: "费用", value: fact("goal.spend.label") }),
  ] }));

  const controls = facts.actions.filter((a) => a.id === "goal.pause" || a.id === "goal.resume");
  if (controls.length) children.push(n("Row", { gap: 2 }, { children: controls.map((a) => n("Button", { label: a.label, tone: "secondary" }, { action: act(a.id) })) }));
  for (const note of facts.notices) children.push(n("Notice", { text: note, tone: "warn" }));
  return surface(facts, children);
}

function decisionNode(): Node {
  return n("Stack", { gap: 1 }, { children: [
    n("Text", { text: fact("$item.title"), tone: "strong" }),
    n("Text", { text: fact("$item.body") }),
    n("List", { items: fact("$item.items") }),
    n("Field", { label: "建议", value: fact("$item.recommendation") }, { when: { fact: "$item.recommendation", truthy: true } }),
    n("Field", { label: "依据", value: fact("$item.reason") }, { when: { fact: "$item.reason", truthy: true } }),
    n("Field", { label: "影响", value: fact("$item.consequence") }, { when: { fact: "$item.consequence", truthy: true } }),
    n("Notice", { text: "已过期，请刷新核对。", tone: "warn" }, { when: { fact: "$item.expired", truthy: true } }),
    n("Row", { gap: 2 }, { when: { fact: "$item.expired", truthy: false }, children: [
      n("Button", { label: "全部同意", tone: "primary" }, { when: { fact: "$item.answerable", truthy: false }, action: { $action: "decision.approve:$item.id" } }),
      n("Button", { label: "拒绝", tone: "secondary" }, { when: { fact: "$item.answerable", truthy: false }, action: { $action: "decision.reject:$item.id" } }),
    ] }),
    n("Stack", { gap: 1 }, { when: { fact: "$item.answerable", truthy: true }, children: [
      n("TextInput", { name: "$item.answerKey", label: "你的回复", multiline: true }),
      n("Button", { label: "提交回复", tone: "primary" }, { action: { $action: "decision.answer:$item.id" } }),
    ] }),
    n("Divider"),
  ] });
}

function goalComposer(facts: WorkFacts): Node {
  return n("Stack", { gap: 2 }, { children: [
    n("GoalInput", { label: "目标", placeholder: "写下你希望做什么、为什么、有什么边界", submitLabel: fact("intake.submitLabel") }, { action: act("goal.submit") }),
  ] });
}

function phaseTone(phase: string): "neutral" | "active" | "good" | "warn" | "bad" {
  if (["failed", "cancelled", "authorization_changed"].includes(phase)) return "bad";
  if (["blocked", "deadline_reached", "paused", "waiting_user_acceptance"].includes(phase)) return "warn";
  if (["completed", "user_accepted"].includes(phase)) return "good";
  if (phase === "ready") return "active";
  return "neutral";
}

function surface(facts: WorkFacts, children: Node[]): Surface {
  return { protocol: PROTOCOL, basedOn: facts.revision, origin: "state-projection", root: assignIds({ id: "root", type: "Stack", props: { gap: 3 }, children }, "root") as Node };
}
