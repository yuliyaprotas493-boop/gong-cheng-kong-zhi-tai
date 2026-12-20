// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 的外部 import 统一转出，各分块只从这里取，避免每块重复长 import 头。
// type-only 转出保持 type-only，不把懒加载模块拉回主包。
export { createContext, useCallback, useContext, useDeferredValue, useEffect, useId, useLayoutEffect, lazy, Suspense, useMemo, useRef, useState, type ReactNode, Component } from "react";
export { createPortal } from "react-dom";
export { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
export { api, FIELDS as PLACEHOLDER_FIELDS, type ApiResponse } from "../api";
export { LedgerCard } from "../ui/RustLiveCards";
export { computeHonors, type HonorRow } from "../honorsShared";
export { MAIN_LOOK as DS_MAIN_LOOK, MASK_ID as DS_MASK_ID, characterMarkup as dsCharacterMarkup, fnv1a as dsFnv1a, lookOf as dsLookOf, shapeId as dsShapeId, shapeOf as dsShapeOf } from "../dsbot/characters.js";
export { LiveMark as DsLiveMark } from "../dsbot/avatar-live-lazy.js";
export { OneScreen } from "../onescreen";
export { ICON_FILL, ICON_PATHS, TAB_PATHS } from "../icons";
export { plainApproval } from "../approvalPlain";
export { focusWithUnmountFallback, returnFocusFromCollapse, returnFocusFromListCollapse, returnFocusIfInside } from "../focusCollapse";
export { plainTaskStory, plainQueueStory } from "../plainEvent";
export { BottomSheet } from "../ui/BottomSheet";
export { OverviewHome } from "../ui/OverviewHome";
export { GoalAutorunBanner } from "../goalAutorun";
export { AlarmSummaryBanner } from "../alarmSummary";
export { AdvisorySummaryBanner } from "../advisorySummary";
export { SupervisorLivenessBanner } from "../supervisorLiveness";
export { HeartbeatSummaryBanner } from "../heartbeatBanner";
export { type LensMode } from "../ui/WorkLens";
export { WorkTabs, DecisionFrontHeader, type WorkFilter } from "../ui/WorkTabs";
export { type DashboardData } from "../dashboard";
export { type SearchHitItem } from "../pages/OutputPanels";
