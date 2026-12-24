// Stage E 集成 · 工作台事实投影：把统一 Stage E 工作台服务返回的真实视图投影为 GenUI 可读事实。
// 单一事实来源：不推断进度；服务端没给的字段保持空/0，并由来源字段说明。动作清单只来自当前状态。
import { factsRevision, type ConnectionState, type FactAction, type WorkFacts } from "./facts";

export type WorkbenchView = Record<string, unknown> & {
  id: string; text: string; status: string; statusLabel: string; shape: string; planner: string; paused: boolean;
  kernel: { verdict?: string; structureDigest: string; stateDigest: string; waves: unknown[]; waveCount: number; units: unknown[]; unitCount: number; doneCount: number };
  organization: { stations: unknown[]; stationCount: number; board: unknown[] };
  runtime: { receipts: unknown[]; receiptCount: number; maxPeakTreeRssKb: number; sandboxes: string };
  decisions: { id: string; pending: boolean; approval: boolean; question: boolean; answerKey: string }[];
  continuity: Record<string, unknown>;
  declaration?: unknown;
};

export type WorkbenchFacts = WorkFacts & Partial<Omit<WorkbenchView, "id">> & {
  workspaces: { id: string; title: string; statusLabel: string; shape: string }[];
  mode: "stage-e-workbench";
  sse: { state: string; updates: number };
  declarationCheck: { checked: boolean; accepted: boolean; reason: string };
};

export type WorkbenchInput = {
  connection: ConnectionState; note?: string;
  workspaces: { id: string; title: string; statusLabel: string; shape: string }[];
  view: WorkbenchView | null; goalId: string | null; readAt: number | null;
  sse: { state: string; updates: number };
  declarationCheck?: { checked: boolean; accepted: boolean; reason: string };
};

export function projectWorkbenchFacts(input: WorkbenchInput): WorkbenchFacts {
  const connected = input.connection === "connected";
  const label: Record<ConnectionState, string> = { disconnected: "未连接 Stage E 工作台服务", connected: "已连接 Stage E 工作台服务", unreachable: "Stage E 工作台服务没有回应", rejected: "连接被拒绝" };
  const v = connected && input.goalId ? input.view : null;
  const actions: FactAction[] = [];
  const facts = {
    revision: "",
    mode: "stage-e-workbench" as const,
    connection: { state: input.connection, label: label[input.connection], note: input.note ?? "" },
    intake: { available: connected, adviceOnly: false, submitLabel: "交给工作台", note: connected ? "提交后由生成式内核编译工作结构，并在本机沙箱中真实执行。" : "连接后才能提交目标。" },
    goals: [],
    goal: null,
    notices: [],
    actions,
    readAt: input.readAt,
    workspaces: connected ? input.workspaces : [],
    sse: input.sse,
    declarationCheck: input.declarationCheck ?? { checked: false, accepted: false, reason: "" },
  } as unknown as WorkbenchFacts;
  if (connected) {
    actions.push({ id: "workspace.refresh", label: "刷新", effect: "重新读取工作台真实状态。", kind: "read", enabled: true, tone: "ghost" });
    actions.push({ id: "goal.submit", label: "交给工作台", effect: "把目标交给 Stage E 工作台：生成结构、真实执行并生成界面。", kind: "goal-intent", enabled: true, input: "draft.goal", tone: "primary", request: { op: "submit" } });
    for (const w of facts.workspaces) if (w.id !== input.goalId) actions.push({ id: "goal.open:" + w.id, label: "打开「" + w.title + "」", effect: "查看这个目标的工作现场。", kind: "read", enabled: true });
  }
  if (v) {
    Object.assign(facts, v);
    actions.push({ id: "goal.close", label: "返回目标列表", effect: "回到目标列表。", kind: "local", enabled: true, tone: "ghost" });
    const ended = ["completed", "blocked", "rejected"].includes(v.status);
    if (!ended && v.paused) actions.push({ id: "goal.resume", label: "恢复执行", effect: "继续执行尚未完成的单元；已完成单元不会重做。", kind: "owner-command", enabled: true, tone: "primary", request: { op: "action", action: "resume" } });
    else if (!ended) actions.push({ id: "goal.pause", label: "暂停", effect: "暂停派发新的单元；正在执行的单元会跑完。", kind: "owner-command", enabled: true, request: { op: "action", action: "pause" } });
    if (!ended) actions.push({ id: "goal.replan", label: "按当前目标重新规划", effect: "重新编译工作结构，已完成单元保留不重做。", kind: "owner-command", enabled: true, tone: "ghost", request: { op: "action", action: "replan" } });
    for (const d of v.decisions ?? []) {
      if (!d.pending) continue;
      if (d.approval) {
        actions.push({ id: "decision.approve:" + d.id, label: "同意", effect: "同意后继续执行后续波次。", kind: "owner-command", enabled: true, tone: "primary", request: { op: "action", action: "approve", decisionId: d.id } });
        actions.push({ id: "decision.reject:" + d.id, label: "拒绝", effect: "拒绝后停止后续单元，已完成成果保留。", kind: "owner-command", enabled: true, confirm: "拒绝后将停止后续单元。确定拒绝？", request: { op: "action", action: "reject", decisionId: d.id } });
      } else if (d.question) {
        actions.push({ id: "decision.answer:" + d.id, label: "提交回复", effect: "把你的回复写入现场并继续执行。", kind: "owner-command", enabled: true, tone: "primary", input: d.answerKey, request: { op: "action", action: "answer", decisionId: d.id } });
      }
    }
    for (const u of ((v as unknown as { unknownUnits?: { id: string }[] }).unknownUnits ?? [])) {
      actions.push({ id: "unit.reconcile.done:" + u.id, label: "核对为已完成", effect: "人工核对结果不明步骤的实际结果为已完成；该步骤不会被重新执行。", kind: "owner-command", enabled: true, tone: "primary", input: "reconcile.evidence:" + u.id, request: { op: "reconcile", outcome: "done", unitId: u.id } });
      actions.push({ id: "unit.reconcile.failed:" + u.id, label: "核对为失败", effect: "人工核对结果不明步骤的实际结果为失败。", kind: "owner-command", enabled: true, input: "reconcile.evidence:" + u.id, request: { op: "reconcile", outcome: "failed", unitId: u.id } });
    }
    actions.push({ id: "workspace.handoff", label: "新会话无损接力", effect: "丢弃服务端内存现场，仅凭磁盘连续性胶囊验真接手并续跑剩余工作。", kind: "owner-command", enabled: true, request: { op: "handoff" } });
    actions.push({ id: "workspace.verify", label: "独立核验", effect: "调用第 5 路独立验证器核验胶囊链、资源与边界。", kind: "read", enabled: true, tone: "ghost" });
  }
  facts.revision = factsRevision({ c: facts.connection, w: facts.workspaces, v: v ? { s: v.status, p: v.paused, k: v.kernel.stateDigest, d: v.decisions, h: v.continuity } : null, a: actions.map((a) => [a.id, a.enabled]) });
  return facts;
}

/** 没有服务端声明时的宿主投影：按真实状态决定结构，手机优先、决策置顶、成果直达、证据分页不堆叠。 */
export function projectWorkbenchSurface(facts: WorkbenchFacts) {
  const n = (type: string, props?: Record<string, unknown>, extra?: Record<string, unknown>) => ({ id: "", type, ...(props ? { props } : {}), ...(extra ?? {}) });
  const f = (p: string) => ({ $fact: p });
  const kids: Record<string, unknown>[] = [];
  if (facts.connection.state !== "connected") {
    kids.push(
      n("Heading", { text: "生成式工作环境", level: 1 }),
      n("Notice", { text: f("connection.label"), tone: facts.connection.state === "disconnected" ? "info" : "warn" }),
      n("Empty", { text: "连接本机服务后，这里会根据你的目标与真实工作现场自由组合呈现文字、进展、成果与待决定事项。" }),
    );
  } else if (!facts.kernel) {
    kids.push(
      n("Heading", { text: "你想完成什么？", level: 1 }),
      n("GoalInput", { label: "目标与边界", placeholder: "写下你想达成的目标、预期成果或限制条件，系统会先生成结构并在关键节点征求你的确认…", submitLabel: "交给工作台" }, { action: { $action: "goal.submit" } }),
    );
    if (facts.workspaces.length) {
      kids.push(n("Section", { title: "近期工作现场", tone: "surface" }, {
        children: [
          n("Repeat", { source: "workspaces" }, {
            item: [
              n("Row", { gap: 2, align: "center", justify: "between" }, {
                children: [
                  n("Stack", { gap: 0 }, {
                    children: [
                      n("Text", { text: f("$item.title"), tone: "strong" }),
                      n("Row", { gap: 2, align: "center" }, {
                        children: [
                          n("Status", { text: f("$item.statusLabel") }),
                          n("Text", { text: f("$item.shape"), tone: "muted" }),
                        ],
                      }),
                    ],
                  }),
                  n("Button", { label: "打开现场", tone: "secondary" }, { action: { $action: "goal.open:$item.id" } }),
                ],
              }),
            ],
          }),
        ],
      }));
    } else {
      kids.push(n("Empty", { text: "当前还没有进行中的目标。写下上面的目标即可开始。" }));
    }
  } else {
    kids.push(
      n("Row", { gap: 2, align: "center", justify: "between" }, {
        children: [
          n("Button", { label: "返回目标列表", tone: "ghost" }, { action: { $action: "goal.close" } }),
          n("Button", { label: "刷新", tone: "ghost" }, { action: { $action: "workspace.refresh" } }),
        ],
      }),
      n("Heading", { text: f("text"), level: 1 }),
      n("Row", { gap: 2, align: "center" }, {
        children: [
          n("Status", { text: f("statusLabel"), tone: facts.status === "completed" ? "good" : facts.status === "awaiting_decision" || facts.status === "needs_reconcile" ? "warn" : facts.status === "blocked" || facts.status === "rejected" ? "bad" : "active" }),
          n("Text", { text: f("costLabel"), tone: "muted" }),
        ],
      }),
    );

    const unknownUnits = (facts as unknown as { unknownUnits?: unknown[] }).unknownUnits;
    if (Array.isArray(unknownUnits) && unknownUnits.length > 0) {
      kids.push(n("Callout", { title: "有结果不明的步骤，需要你核对后再继续", tone: "attention" }, {
        children: [
          n("Text", { text: "这些步骤在执行中被中断，系统不会擅自重做。请核对产物与回执后确认实际结果。" }),
          n("Repeat", { source: "unknownUnits" }, {
            item: [
              n("Stack", { gap: 1 }, {
                children: [
                  n("Text", { text: f("$item.purpose"), tone: "strong" }),
                  n("TextInput", { name: "$item.answerKey", label: "核对依据", placeholder: "写明你看到的产物或回执情况", multiline: true }),
                  n("Row", { gap: 2 }, {
                    children: [
                      n("Button", { label: "核对为已完成", tone: "primary" }, { action: { $action: "unit.reconcile.done:$item.id" } }),
                      n("Button", { label: "核对为失败", tone: "secondary" }, { action: { $action: "unit.reconcile.failed:$item.id" } }),
                    ],
                  }),
                ],
              }),
            ],
          }),
        ],
      }));
    }

    const pendingDecisions = (Array.isArray(facts.decisions) ? (facts.decisions as WorkbenchView["decisions"]) : []).filter((d) => d.pending);
    if (pendingDecisions.length > 0) {
      kids.push(n("Callout", { title: "需要你决定", tone: "attention" }, {
        children: [
          n("Repeat", { source: "decisions" }, {
            item: [
              n("Stack", { gap: 2 }, {
                when: { fact: "$item.pending", truthy: true },
                children: [
                  n("Text", { text: f("$item.prompt"), tone: "strong" }),
                  n("Row", { gap: 2 }, {
                    when: { fact: "$item.approval", truthy: true },
                    children: [
                      n("Button", { label: "同意", tone: "primary" }, { action: { $action: "decision.approve:$item.id" } }),
                      n("Button", { label: "拒绝", tone: "secondary" }, { action: { $action: "decision.reject:$item.id" } }),
                    ],
                  }),
                  n("Stack", { gap: 1 }, {
                    when: { fact: "$item.question", truthy: true },
                    children: [
                      n("TextInput", { name: "$item.answerKey", label: "你的回复", multiline: true }),
                      n("Button", { label: "提交回复", tone: "primary" }, { action: { $action: "decision.answer:$item.id" } }),
                    ],
                  }),
                ],
              }),
            ],
          }),
        ],
      }));
    }

    const deliverable = (facts as unknown as { deliverable?: { present?: boolean } }).deliverable;
    if (deliverable?.present) {
      kids.push(n("Section", { title: "成果与交付", tone: "surface" }, {
        children: [
          n("Prose", { text: f("deliverable.text"), tone: "normal", copyable: true }),
          n("Field", { label: "产物路径", value: f("deliverable.path") }),
          n("Field", { label: "独立复核", value: f("deliverable.review") }, { when: { fact: "deliverable.review", truthy: true } }),
        ],
      }));
    }

    kids.push(n("Tabs", { name: "workspace-facets", labels: "进展与分工、现场与证据", defaultTab: "进展与分工" }, {
      children: [
        n("Stack", { gap: 2 }, {
          children: [
            n("Progress", { label: "已完成单元", done: f("kernel.doneCount"), total: f("kernel.unitCount") }),
            n("Repeat", { source: "kernel.units", empty: "暂无执行单元" }, {
              item: [
                n("Stack", { gap: 0 }, {
                  children: [
                    n("Row", { gap: 2, align: "center", justify: "between" }, {
                      children: [
                        n("Text", { text: f("$item.purpose"), tone: "strong" }),
                        n("Status", { text: f("$item.stateLabel") }),
                      ],
                    }),
                    n("Text", { text: f("$item.depsLabel"), tone: "muted" }),
                    n("Text", { text: f("$item.artifactsLabel"), tone: "muted" }, { when: { fact: "$item.artifactsLabel", truthy: true } }),
                  ],
                }),
              ],
            }),
            n("Disclosure", { title: "参与工位与分工", open: false }, {
              children: [
                n("Repeat", { source: "organization.stations", empty: "当前未展开工位" }, {
                  item: [
                    n("Row", { gap: 2, align: "center", justify: "between" }, {
                      children: [
                        n("Text", { text: f("$item.key"), tone: "strong" }),
                        n("Field", { label: "席位", value: f("$item.authoritySeat") }),
                        n("Status", { text: f("$item.state") }),
                      ],
                    }),
                  ],
                }),
              ],
            }),
          ],
        }),
        n("Stack", { gap: 2 }, {
          children: [
            n("Grid", { columns: 2, gap: 2 }, {
              children: [
                n("Metric", { label: "峰值内存", value: f("runtime.maxPeakTreeRssKb"), unit: "KB" }),
                n("Metric", { label: "连续性胶囊", value: f("continuity.capsuleSeq"), unit: "号" }),
              ],
            }),
            n("Field", { label: "执行沙箱", value: f("runtime.sandboxes") }),
            n("Field", { label: "状态变更", value: f("stateDiffLabel") }),
            n("Text", { text: f("continuity.lastHandoffLabel"), tone: "muted" }),
            n("Repeat", { source: "runtime.receipts", empty: "尚无执行回执" }, {
              item: [
                n("Row", { gap: 2, align: "center" }, {
                  children: [
                    n("Text", { text: f("$item.unitId"), tone: "strong" }),
                    n("Status", { text: f("$item.status") }),
                    n("Field", { label: "耗时", value: f("$item.durationMs") }),
                  ],
                }),
              ],
            }),
            n("Disclosure", { title: "共享看板动态", open: false }, {
              children: [
                n("Repeat", { source: "organization.board", empty: "看板为空" }, {
                  item: [n("Text", { text: f("$item.text") })],
                }),
              ],
            }),
            n("Row", { gap: 2 }, {
              children: [
                n("Button", { label: "新会话无损接力", tone: "secondary" }, { action: { $action: "workspace.handoff" } }),
                n("Button", { label: "独立核验", tone: "ghost" }, { action: { $action: "workspace.verify" } }),
              ],
            }),
          ],
        }),
      ],
    }));

    const ended = ["completed", "blocked", "rejected"].includes(String(facts.status ?? ""));
    if (!ended) {
      kids.push(n("Row", { gap: 2 }, {
        children: [
          facts.paused
            ? n("Button", { label: "恢复执行", tone: "primary" }, { action: { $action: "goal.resume" } })
            : n("Button", { label: "暂停", tone: "secondary" }, { action: { $action: "goal.pause" } }),
          n("Button", { label: "按当前目标重新规划", tone: "ghost" }, { action: { $action: "goal.replan" } }),
        ],
      }));
    }
  }
  const assign = (node: Record<string, unknown>, prefix: string): Record<string, unknown> => {
    node.id = prefix;
    for (const key of ["children", "item"]) ((node[key] as Record<string, unknown>[]) ?? []).forEach((c, i) => assign(c, prefix + "." + key[0] + i));
    return node;
  };
  return { protocol: "stage-e.genui/1", basedOn: facts.revision, origin: "state-projection", root: assign(n("Stack", { gap: 3 }, { children: kids }), "root") };
}
