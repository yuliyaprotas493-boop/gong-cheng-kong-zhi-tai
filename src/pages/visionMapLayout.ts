// Vision is a real mind map: one centre, six branch lines, two child
// nodes per branch, dashed cross-line dependencies. Drag to pan, pinch
// or +/- to zoom, tap any node for its detail card. Platform and cost
// data are the recorded facts from the brief (2026-12-14); anything not
// recorded says 未记录 / 未连接 — numbers are never invented.

export const VISION_LINES: Record<
  string,
  { vision: string; stage: string; next: string; platform: string; sStage: string; sNext: string }
> = {
  "main-project": {
    vision: "通用开放世界小说运行时，模型原生表达、界面退到不可见",
    stage: "测试站持续迭代，创角闭环与表达自主权在攻",
    sStage: "创角闭环在攻",
    sNext: "真机验收",
    next: "第一个完整创角闭环真机验收",
    platform: "多平台协作 · 小总调度",
  },
  egi: {
    vision: "模型自己创造交互，不是套固定组件",
    stage: "解除历史表达限制，认知与可发现性实验中",
    sStage: "解除表达限制",
    sNext: "无预制组合实验",
    next: "无预制组合的真实多模型实验",
    platform: "Claude Code · Sonnet 5",
  },
  k3: {
    vision: "生成与传输的表达内核，模型像写正文一样用组件",
    stage: "内核研发推进中，渲染器已换新",
    sStage: "渲染器已换新",
    sNext: "能力矩阵验证",
    next: "内核能力矩阵与等价性验证",
    platform: "首席科学家带队 · Muse 子代理",
  },
  stream: {
    vision: "边生成边出界面，生成与呈现同步",
    stage: "复刻流式机制，两边同时研发",
    sStage: "两边同时研发",
    sNext: "编译器进生产",
    next: "增量界面编译器落地生产",
    platform: "多平台协作 · 小总调度",
  },
  console: {
    vision: "你看得见、点得动、派得了活的工程控制台",
    stage: "聊天式 + Orca 融入，愿景导图与平台费用补齐中",
    sStage: "导图平台费用",
    sNext: "自动刷新接通",
    next: "数据自动刷新",
    platform: "DeepSeek / Claude Code",
  },
  infra: {
    vision: "Orca 编排、工具与通道稳稳托住六条线",
    stage: "Orca 按需启停，多集群工程制度已立",
    sStage: "工程制度已立",
    sNext: "六线登记补齐",
    next: "六线任务登记与 Git 仓补齐",
    platform: "Orca 编排层",
  },
};
// Phone-first mind map geometry: portrait stage (390x516 design units),
// centre on top, six branches in two columns of three, each branch card
// carries its 当前阶段 / 下一目标 rows inside the card. The stage scales
// uniformly to the container width (aspect-ratio + container-query font
// sizes), so at 320/360/390/430px nothing overflows, clips or truncates.
// Zoom controls live below the stage in normal flow — never overlaid,
// never cut off.
export const VISION_LAYOUT: Record<string, { col: 0 | 1; row: 0 | 1 | 2 }> = {
  "main-project": { col: 0, row: 0 },
  egi: { col: 0, row: 1 },
  stream: { col: 0, row: 2 },
  k3: { col: 1, row: 0 },
  console: { col: 1, row: 1 },
  infra: { col: 1, row: 2 },
};
export const VISION_W = 390;
export const VISION_H = 516;
export const VISION_COL_X = [98, 292];
export const VISION_ROW_Y = [146, 294, 442];
export const VISION_DEPS: { from: string; to: string; label: string; lx: number; ly: number }[] = [
  { from: "k3", to: "egi", label: "内核供表达", lx: 195, ly: 220 },
  { from: "egi", to: "main-project", label: "表达进游戏", lx: 98, ly: 220 },
  { from: "stream", to: "main-project", label: "流式进游戏", lx: 195, ly: 368 },
  { from: "infra", to: "console", label: "数据供控制台", lx: 292, ly: 368 },
];
