// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 分块 barrel：按原 App.tsx 顺序 export 各 chunk，模块求值顺序与原单文件一致，
// 只导出首屏与共享值。按需页的专属组件在其内部直接引用，否则会重新进入首屏。
// type-only 导出不触发运行时加载。
export * from "./chunk01-chunk-boundary";
export * from "./chunk02-decided-row";
export * from "./chunk03-icon";
export * from "./chunk04-expandable-text";
export * from "./summaryBadges";
export * from "./chatScroll";
export * from "./TaskFields";
export * from "./chunk09-waiting-label";
export * from "./listLimit";
export * from "./chunk12-decision-page";
export * from "./chunk13-decision-option-card";
export * from "./chunk14-task-chat-card";
export * from "./chunk15-live-fresh-line";
export * from "./chunk16-git-repo";
export * from "./chunk17-orca-features-section";
export * from "./chunk18-room-member-input";
export * from "./chunk19-chat-list-section";
export * from "./chunk20-home-subpage";
export * from "./chunk21-infra-waiting";
export type { TaskBucket } from "./chunk22-mobile-decision";
export * from "./goalEntry";
export * from "./agentLabels";
export * from "./chunk27-quota-window";
export * from "./chunk28-proactive-card";
export * from "./chunk30-task-tree";
export type { QueueEntry } from "./chunk31-context-policy-card";
export * from "./chunk32-disposition-cards";
export type { ApprovalCard } from "./chunk34-queue-board";
export * from "./chunk36-approved-tabs";
