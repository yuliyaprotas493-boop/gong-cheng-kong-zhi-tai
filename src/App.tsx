import {
createContext,
useCallback,
useContext,
useDeferredValue,
useEffect,
useId,
useLayoutEffect,
lazy,
Suspense,
useMemo,
useRef,
useState,
type ReactNode,
Component,
} from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, FIELDS as PLACEHOLDER_FIELDS, type ApiResponse } from "./api";
import { LedgerCard } from "./ui/RustLiveCards";
import { computeHonors, type HonorRow } from "./honorsShared";
// DS Bot's original avatar system, copied verbatim (Apache-2.0) — see
// src/dsbot/README.md. Untyped upstream JS; the pieces used here are
// wrapped with local types below. LiveMark is upstream's lazy proxy: flat
// SVG paints first, the 3D live engine (dsbot/avatar/) loads on idle and
// takes over the same pose.
import {
MAIN_LOOK as DS_MAIN_LOOK,
MASK_ID as DS_MASK_ID,
characterMarkup as dsCharacterMarkup,
fnv1a as dsFnv1a,
lookOf as dsLookOf,
shapeId as dsShapeId,
shapeOf as dsShapeOf,
} from "./dsbot/characters.js";
import { LiveMark as DsLiveMark } from "./dsbot/avatar-live-lazy.js";
import { OneScreen } from "./onescreen";
import { ICON_FILL, ICON_PATHS, TAB_PATHS } from "./icons";
import { plainApproval } from "./approvalPlain";
import { focusWithUnmountFallback, returnFocusFromCollapse, returnFocusFromListCollapse, returnFocusIfInside } from "./focusCollapse";
import { plainTaskStory, plainQueueStory } from "./plainEvent";
import { BottomSheet } from "./ui/BottomSheet";
import { OverviewHome } from "./ui/OverviewHome";
import { GoalAutorunBanner } from "./goalAutorun";
import { AlarmSummaryBanner } from "./alarmSummary";
import { AdvisorySummaryBanner } from "./advisorySummary";
import { SupervisorLivenessBanner } from "./supervisorLiveness";
import { HeartbeatSummaryBanner } from "./heartbeatBanner";
import type { LensMode } from "./ui/WorkLens";
import { WorkTabs, DecisionFrontHeader, type WorkFilter } from "./ui/WorkTabs";
import type { DashboardData } from "./dashboard";
import type { SearchHitItem } from "./pages/OutputPanels";

// 分包（2026-12-18）：RecordSearch/WorkLens/GoalRuntimePanel 按需加载，
// 首屏不背；ChunkBoundary 包全部 lazy 入口，chunk 下载失败只伤该面板、
// 显示「这一页没下载下来+重试」。重试必须整页刷新：React.lazy 缓存已
// reject 的 import，只清 err 重挂永远再抛错（死钮）；reload 拿新 index，
// 旧 hash 404 靠此恢复。h 为等高占位实高（不叠 py 撑高），mb-3 对齐
// 被占位组件的下边距（如 WorkLensTabs 实高 49 + margin 12）。
class ChunkBoundary extends Component<{children:ReactNode;h?:number},{err:boolean}>{
 state={err:false}; static getDerivedStateFromError(){return{err:true}}
 render(){return this.state.err?<p style={this.props.h?{height:this.props.h}:undefined} className={this.props.h?"grp mb-3 flex items-center px-5 text-[14px]":"grp flex flex-wrap items-center px-5 py-4 text-[14px]"}>这一页没下载下来，<button type="button" className="min-h-[48px] px-4" onClick={()=>location.reload()}>重试</button></p>:this.props.children}
}
const ChunkFallback=({h}:{h?:number})=><div aria-busy="true" style={h?{height:h}:{minHeight:120}} className={h?"grp mb-3 flex items-center px-5 text-[14px] text-[var(--dim)]":"grp px-5 py-4 text-[14px] text-[var(--dim)]"}>正在打开…</div>;
const RecordSearch = lazy(()=>import("./ui/RecordSearch").then(m=>({default:m.RecordSearch})));
const WorkLens = lazy(()=>import("./ui/WorkLens").then(m=>({default:m.WorkLens})));
// WorkLensTabs 与 WorkLens 同模块同 chunk，保留 lazy：改静态导入会把
// WorkLens+work-lens.css 拉回主包；同 chunk 不产生额外请求。
const WorkLensTabs = lazy(()=>import("./ui/WorkLens").then(m=>({default:m.WorkLensTabs})));
// goalRuntimePolicy 只在目标指挥台打开时用，随面板一起懒加载，不进主包。
const GoalRuntimePanel = lazy(()=>Promise.all([import("./ui/GoalRuntimePanel"),import("./goalRuntimePolicy")]).then(([m,policy])=>({default:({value,generatedAt}:{value:unknown;generatedAt:unknown})=><m.GoalRuntimePanel runtime={policy.normalizeGoalRuntime(value,generatedAt)}/>})));
// MarkdownText 只在会话/决策/编排等非首屏出现：懒加载，下载中先按原文
// 占位（同 msg-prose 容器；非等高，原文含 markdown 语法符号，渲染后
// 标题/列表/代码块高度会变），失败走 ChunkBoundary 重试，不伤整页。
const MarkdownTextLazy = lazy(()=>import("./markdown").then(m=>({default:m.MarkdownText})));
function MarkdownText({text,dim}:{text:string;dim?:boolean}){
 return <ChunkBoundary><Suspense fallback={<div aria-busy="true" className={`msg-prose min-w-0 ${dim?"msg-prose-dim":""}`}><p className="whitespace-pre-wrap break-words">{text}</p></div>}><MarkdownTextLazy text={text} dim={dim}/></Suspense></ChunkBoundary>;
}
const GoalControls = lazy(()=>import("./GoalControls"));
// 架构优化（2026-12-15）：重面板按需加载，首屏不背仪表盘+虚拟列表代码，
// 点开「数据仪表盘」才下这一包（构建产物单独 chunk，可验）。
const DashboardPanel = lazy(() =>
  import("./dashboard").then((m) => ({ default: m.DashboardPanel })));
// 按页懒拆（大规模8）：架构日志/事件流/记忆审计/远程直连点开才下
// MiscPanels chunk；共享小件注入 deps，面板逻辑 UI 原样。
const miscDeps = () => ({ ApprovedTabs, ApprovedDetail, HomeSubpage, FreshLine, CopyPathRow, Icon, DetailLine, IndexReminderCard, FileTransferSection, BrowserExecutionReplay, usePrefsCtx, BottomSheet, ScreenshotAsk, humanizeLog, newRoomMsgId, listTimeLabel, clockText, cleanRecordText });
const ArchLogPanel = lazy(()=>import("./pages/MiscPanels").then(m=>({default:()=><m.ArchLogPanel deps={miscDeps()}/>})));
const EventsPanel = lazy(()=>import("./pages/MiscPanels").then(m=>({default:()=><m.EventsPanel deps={miscDeps()}/>})));
const MemoryAuditPanel = lazy(()=>import("./pages/MiscPanels").then(m=>({default:()=><m.MemoryAuditPanel deps={miscDeps()}/>})));
const RemotePanel = lazy(()=>import("./pages/MiscPanels").then(m=>({default:m.RemotePanel})));
const MemoryPanel = lazy(()=>import("./pages/MiscPanels").then(m=>({default:()=><m.MemoryPanel deps={miscDeps()}/>})));
const TemplatesPanel = lazy(()=>import("./pages/OutputPanels").then(m=>({default:(props:any)=><m.TemplatesPanel deps={miscDeps()} {...props}/>})));
const DailyPanel = lazy(()=>import("./pages/OutputPanels").then(m=>({default:()=><m.DailyPanel deps={miscDeps()}/>})));
const SearchPanel = lazy(()=>import("./pages/OutputPanels").then(m=>({default:(props:any)=><m.SearchPanel deps={miscDeps()} {...props}/>})));
const FilesPanel = lazy(()=>import("./pages/AccessPanels").then(m=>({default:(props:any)=><m.FilesPanel deps={miscDeps()} {...props}/>})));
const BrowserPanel = lazy(()=>import("./pages/AccessPanels").then(m=>({default:(props:any)=><m.BrowserPanel deps={miscDeps()} {...props}/>})));
const AcpPanel = lazy(()=>import("./pages/AccessPanels").then(m=>({default:(props:any)=><m.AcpPanel deps={miscDeps()} {...props}/>})));
// 按页懒拆（大规模16）：奖惩榜/争议/回放点开才下 HonorsPanels chunk。
const honorsDeps = () => ({ Avatar, Icon, KindChip, ApprovedTabs, ApprovedDetail, usePrefsCtx, fnLabel, clockText, cleanRecordText, humanizeLog, ActivityRow, MessageRow, CapBar, ExpandableText, BottomSheet, EvolutionSection, TierTag, parseTime, ageText, plainTaskTitle });
const HonorsPanel = lazy(()=>import("./pages/HonorsPanels").then(m=>({default:(props:any)=><m.HonorsPanel deps={honorsDeps()} {...props}/>})));
const DisputesPanel = lazy(()=>import("./pages/HonorsPanels").then(m=>({default:(props:any)=><m.DisputesPanel deps={honorsDeps()} {...props}/>})));
const ReplayPanel = lazy(()=>import("./pages/HonorsPanels").then(m=>({default:(props:any)=><m.ReplayPanel deps={honorsDeps()} {...props}/>})));
// 按页懒拆（大规模23）：平台/评测榜/费用点开才下 ResourcePanels chunk。
const resourceDeps = () => ({ ApprovedDetail, ApprovedTabs, BottomSheet, CostLiveCard, DetailLine, FreshLine, HomeSubpage, Icon, ICON, LiveFreshLine, Plaque, clockText, fmtTokens, fnLabel, listTimeLabel, parseTime, platformOf, shortModel, useNow, usePrefsCtx, quotaWindows });
const PlatformsPanel = lazy(()=>import("./pages/ResourcePanels").then(m=>({default:(props:any)=><m.PlatformsPanel deps={resourceDeps()} {...props}/>})));
const BudgetPanel = lazy(()=>import("./pages/ResourcePanels").then(m=>({default:(props:any)=><m.BudgetPanel deps={resourceDeps()} {...props}/>})));
const EvalPanel = lazy(()=>import("./pages/ResourcePanels").then(m=>({default:(props:any)=><m.EvalPanel deps={resourceDeps()} {...props}/>})));
// 按页懒拆（大规模25）：群聊详情/档案/技能库/三省/实时搜查/飞书/愿景/
// 全景/设置/站点点开才下各自 chunk；入口在定义处包 ChunkBoundary+
// Suspense，chunk 下载失败只伤该页、显示「这一页没下载下来+重试」。
const roomDeps = () => ({ Avatar, BottomSheet, ChatBubble, ChatTimeDivider, ICON, Icon, MsgActionsContext, STATUS_LABEL, cleanRecordText, clockText, clusterGroups, fnLabel, memberInput, newRoomMsgId, plainTaskTitle, platformTag, showTimeDivider, singleRoomRef, usePrefsCtx, useStickToBottom, waitedLong });
const RoomViewChunk = lazy(()=>import("./pages/RoomPanels").then(m=>({default:(props:any)=><m.RoomView deps={roomDeps()} {...props}/>})));
const RoomView = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><RoomViewChunk {...props}/></Suspense></ChunkBoundary>;
const profileDeps = () => ({ ApprovedTabs, Avatar, ContextWaterLine, HomePageRow, HomeSubpage, Icon, StatusDot, STATUS_LABEL, TierTag, WaterLine, cleanRecordText, effortText, fnLabel, listTimeLabel, modelText, parseTime, plainTaskTitle, platformOf, platformTag, sessionAgentLabel, usePrefsCtx });
const ProfilePageChunk = lazy(()=>import("./pages/ProfilePanels").then(m=>({default:(props:any)=><m.ProfilePage deps={profileDeps()} {...props}/>})));
const ProfilePage = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><ProfilePageChunk {...props}/></Suspense></ChunkBoundary>;
const SkillsPanelChunk = lazy(()=>import("./pages/ProfilePanels").then(m=>({default:(props:any)=><m.SkillsPanel deps={profileDeps()} {...props}/>})));
const SkillsPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><SkillsPanelChunk {...props}/></Suspense></ChunkBoundary>;
const moreDeps = () => ({ ApprovedTabs, Avatar, BottomSearch, DetailLine, GitSection, HomeSubpage, ICON, Icon, LINES, RT_KIND, cleanRecordText, clusterGroups, clusterRoomRef, fnLabel, gitShort, listTimeLabel, openGates, parseTime, plainTaskTitle, platformOf, rtChecked, rtStatus, shortModel, taskGroup, useDecisionsCtx, useNow, usePrefsCtx });
const SanshengPanelChunk = lazy(()=>import("./pages/MorePanels").then(m=>({default:(props:any)=><m.SanshengPanel deps={moreDeps()} {...props}/>})));
const SanshengPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><SanshengPanelChunk {...props}/></Suspense></ChunkBoundary>;
const RealtimeSearchPanelChunk = lazy(()=>import("./pages/MorePanels").then(m=>({default:(props:any)=><m.RealtimeSearchPanel deps={moreDeps()} {...props}/>})));
const RealtimeSearchPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><RealtimeSearchPanelChunk {...props}/></Suspense></ChunkBoundary>;
const FeishuPanelChunk = lazy(()=>import("./pages/MorePanels").then(m=>({default:(props:any)=><m.FeishuPanel deps={moreDeps()} {...props}/>})));
const FeishuPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><FeishuPanelChunk {...props}/></Suspense></ChunkBoundary>;
const VisionMapChunk = lazy(()=>import("./pages/MorePanels").then(m=>({default:(props:any)=><m.VisionMap deps={moreDeps()} {...props}/>})));
const VisionMap = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><VisionMapChunk {...props}/></Suspense></ChunkBoundary>;
const VisionPanelChunk = lazy(()=>import("./pages/MorePanels").then(m=>({default:(props:any)=><m.VisionPanel deps={moreDeps()} {...props}/>})));
const VisionPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><VisionPanelChunk {...props}/></Suspense></ChunkBoundary>;
const FleetPanelChunk = lazy(()=>import("./pages/MorePanels").then(m=>({default:(props:any)=><m.FleetPanel deps={moreDeps()} {...props}/>})));
const FleetPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><FleetPanelChunk {...props}/></Suspense></ChunkBoundary>;
const SettingsPageChunk = lazy(()=>import("./pages/MorePanels").then(m=>({default:(props:any)=><m.SettingsPage deps={moreDeps()} {...props}/>})));
const SettingsPage = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><SettingsPageChunk {...props}/></Suspense></ChunkBoundary>;
const SitesPageChunk = lazy(()=>import("./pages/MorePanels").then(m=>({default:(props:any)=><m.SitesPage deps={moreDeps()} {...props}/>})));
const SitesPage = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><SitesPageChunk {...props}/></Suspense></ChunkBoundary>;

// quick-navigation 增强（文件目录查找/复制路径、最近搜索）：此前
// src/addons/quick-navigation.js/css 全仓无任何引用、从未加载，功能
// 等于不存在（加速前端5-C 核实）。锚点真实存在（AccessPanels 的
// section[aria-label="工作区文件"]+nav[aria-label="文件目录"]+
// button[data-file-path]、RecordSearch 的 input[placeholder="搜索"]
// 在 section[aria-label="查找聊天记录"] 内），脚本靠 MutationObserver
// 等锚点出现再挂载、幂等防重复。空闲时动态导入不抢首屏；加载失败
// 三态明标：重试一次，仍失败置 window.__consoleQuickNavigationFailed
// 并 console.warn，不静默、不加假入口（增强缺席不影响原功能）。
{
  const loadQuickNav = (retry: boolean) => {
    void import("./addons/quick-navigation.css")
      .then(() => import("./addons/quick-navigation.js"))
      .catch((err: unknown) => {
        if (retry) { setTimeout(() => loadQuickNav(false), 3000); return; }
        (window as unknown as Record<string, unknown>).__consoleQuickNavigationFailed = true;
        console.warn("[quick-navigation] 加载失败，文件/搜索快捷入口本次不可用", err);
      });
  };
  if (typeof requestIdleCallback === "function") {
    requestIdleCallback(() => loadQuickNav(true), { timeout: 2000 });
  } else {
    setTimeout(() => loadQuickNav(true), 200);
  }
}

type DsLook = { shape: string; color: string };
type DsEngine = { pet: (on: boolean, dir?: number) => void; poke: () => void };
type DsLiveMarkInstance = {
  update: (next: Record<string, unknown>) => void;
  act: (fn: (engine: DsEngine) => void) => void;
  destroy: () => void;
};
const MAIN_LOOK = DS_MAIN_LOOK as DsLook;
const MASK_ID = DS_MASK_ID as string;
const characterMarkup = dsCharacterMarkup as (shape: string, color: string) => string;
const lookOf = dsLookOf as (bot: { id: string }) => DsLook;
const fnv1a = dsFnv1a as (text: string) => number;
const shapeId = dsShapeId as (id: string) => string;
const shapeOf = dsShapeOf as (id: string) => unknown;
const LiveMark = DsLiveMark as new (
  node: HTMLElement,
  opts: Record<string, unknown>,
) => DsLiveMarkInstance;

const FIELDS = PLACEHOLDER_FIELDS;

// DS-Bot layout, Codex/ChatGPT skin: every workstation is its own bot
// (long-lived identity, one continuous conversation), the chief is the
// pinned Main Bot, and the group chat is the real comms stream. Tasks /
// disputes / replay / budget live as quiet panels, not a tab wall.

type Live = ApiResponse<typeof api, "getLiveState">;
type Snapshot = NonNullable<Live["snapshot"]>;
type Task = Snapshot["tasks"][number];
type Status = Task["status"];
type Message = Snapshot["messages"][number];
type HistoryPoint = Live["history"][number];
// 任务链未接通且任务表为空：件数一律明标未接通，不许把 0 当真数、
// 不许拿在干人数/会话数冒充任务件数（刑部审加速前端11条件2）。
const tasksUnwiredOf = (snap: Snapshot) =>
  !!snap.dataStatus?.tasksNote && snap.tasks.length === 0;
type Routes = ApiResponse<typeof api, "getRoutes">;
type InboxData = ApiResponse<typeof api, "getInbox">;
type InboxMessage = InboxData["messages"][number];

type Panel = "events" | "memaudit" | "remote" | "honors" | "vision" | "platforms" | "disputes" | "replay" | "budget" | "templates" | "daily" | "search" | "feishu" | "archlog" | "memory" | "skills" | "eval" | "browser" | "acp" | "files" | "realtime" | "sansheng" | "dashboard";
const MORE_GROUPS = [
  { label: "看板", meta: "状态与资源", icon: "chart", ids: ["honors", "vision", "platforms", "disputes", "replay", "budget"] },
  { label: "产出", meta: "记录与产出", icon: "tmpl", ids: ["templates", "daily", "search", "archlog"] },
  { label: "记忆与技能", meta: "长期记忆与能力", icon: "clock", ids: ["memory", "skills", "eval", "memaudit"] },
  { label: "接入与文件", meta: "外部接入与文件", icon: "folder", ids: ["feishu", "browser", "acp", "files", "events", "remote"] },
] as const;
type MoreGroup = (typeof MORE_GROUPS)[number]["label"];
type View =
  | { kind: "chat" }
  | { kind: "more" }
  | { kind: "more-group"; group: MoreGroup }
  | { kind: "settings" }
  | { kind: "sites" }
  | { kind: "agents" }
  | { kind: "tasks" }
  | { kind: "task"; id: string }
  | { kind: "orchestration" }
  | { kind: "decision" }
  | { kind: "group" }
  | { kind: "fleet" }
  | { kind: "bot"; name: string }
  | { kind: "profile"; name: string }
  | { kind: "room"; room: RoomRef }
  | { kind: "panel"; panel: Panel };

const ROUTE_OWNER_STATE_KEY = "__engineeringConsoleOwner";
const ROUTE_VIEW_STATE_KEY = "__engineeringConsoleView";
const routeViewKey = (route: View): string => {
  switch (route.kind) {
    case "panel": return `panel:${route.panel}`;
    case "more-group": return `more-group:${route.group}`;
    case "task": return `task:${route.id}`;
    case "bot": return `bot:${route.name}`;
    case "profile": return `profile:${route.name}`;
    case "room": return `room:${route.room.id}`;
    default: return route.kind;
  }
};

type Bot = {
  name: string;
  seat: number;
  fn: string;
  model: string;
  effort: string;
  count: number;
  latest: string;
  last: string;
  running: boolean;
  // 真状态按最后活动分三档（记录里标着在做的人）：10 分钟内有活动 =
  // running 在干；10–30 分钟没动静 = stale 可能卡住；超 30 分钟或没
  // 活动记录 = stopped 已停/旧记录，不算在干。
  stale: boolean;
  stopped: boolean;
  status: string;
  thinking: string;
  task: string;
  // 活动条目（sessionId 前缀 activity:）：近30分钟落盘活动证据，不是人。
  // 保留可见明标，但 running/stale/stopped 恒 false，永不进任何
  // 「N 人在干活」/总人数/群成员计数（空间版口径移植，2026-12-18 双审）。
  activity?: boolean;
  sessionId?: string;
};

// 落盘活动证据区：名册（侧栏）/动态页共用。明标非人数核实、不计在干
// 人数；行不可点（不是人，没有档案/单聊），只报落盘活动与最后时间。
function ActivityEvidenceSection({ items, limit = 8 }: { items: Bot[]; limit?: number }) {
  if (items.length === 0) return null;
  const sorted = [...items].sort((a, b) => (parseTime(b.last) ?? 0) - (parseTime(a.last) ?? 0));
  const shown = sorted.slice(0, limit);
  return (
    <section aria-label="落盘活动证据" className="grp mb-3 px-4 py-3">
      <p className="text-[15px] font-bold leading-6 text-[var(--text)]">
        落盘活动 · {items.length} 条
        <span className="ml-1.5 text-[13px] font-normal text-[var(--dim)]">活动证据，非人数核实，不计在干人数</span>
      </p>
      <div className="grp-divide mt-1">
        {shown.map((b) => (
          <div key={b.sessionId || `${b.name}-${b.last}`} className="flex min-h-[52px] items-center gap-3 py-2">
            <span aria-hidden="true" className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: "var(--faint)" }} />
            <span className="min-w-0 flex-1">
              <span className="one-line block text-[15px] font-medium leading-5 text-[var(--text)]">
                {b.name}<span className="ml-1.5 text-[13px] font-normal text-[var(--dim)]">有落盘活动</span>
              </span>
              <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
                {b.thinking || b.latest || "近30分钟有落盘活动（活动证据，非人数核实）"}
              </span>
            </span>
            <span className="shrink-0 text-[12px] tabular-nums text-[var(--faint)]">{b.last ? listTimeLabel(b.last) : ""}</span>
          </div>
        ))}
      </div>
      {sorted.length > shown.length && (
        <p className="py-1 text-[13px] text-[var(--dim)]">还有 {sorted.length - shown.length} 条落盘活动（同样不计人数）</p>
      )}
    </section>
  );
}

// ---------- self-edit preferences （自动编辑） ----------
// The user edits the console herself: title, density, font size, and per-bot
// display name / note / pin / hide / order. Keyed by the bot's real name;
// autosaved to the server, so a refresh keeps everything.
type BotPref = {
  displayName: string;
  note: string;
  pinned: boolean;
  hidden: boolean;
  order: number | null;
};
type Prefs = {
  title: string;
  density: "compact" | "cozy";
  fontScale: "s" | "m" | "l";
  bots: Record<string, BotPref>;
};
const DEFAULT_PREFS: Prefs = { title: "", density: "cozy", fontScale: "m", bots: {} };
const EMPTY_BOT_PREF: BotPref = {
  displayName: "",
  note: "",
  pinned: false,
  hidden: false,
  order: null,
};

type PrefsCtx = {
  prefs: Prefs;
  displayName: (name: string) => string;
  noteOf: (name: string) => string;
};
const PrefsContext = createContext<PrefsCtx>({
  prefs: DEFAULT_PREFS,
  displayName: (name) => name,
  noteOf: () => "",
});
const usePrefsCtx = () => useContext(PrefsContext);

// 待我定 decisions she already tapped — every card kind (task gate,
// 等拍板待办， quota alert, Orca gate, index reminder) stores its
// choice server-side the moment she taps, under a stable key, so the
// card disappears at once and never comes back on return, reload, or
// snapshot refresh. `hidden` is every decided key (all counts use it,
// so choosing a card drops the count immediately); `cardHidden` is
// the same minus the card she just tapped, which lingers a few
// seconds showing 已定 + 撤销 before joining the hidden set.
type DecisionEntry = { option: string; decidedAt: string };
type DecideArgs = {
  key: string;
  title: string;
  option: string;
  messageText?: string;
};
type UndoArgs = DecideArgs & { altKeys?: string[] };
type DecisionsCtx = {
  hidden: ReadonlySet<string>;
  cardHidden: ReadonlySet<string>;
  decided: ReadonlyMap<string, DecisionEntry>;
  justDecided: Readonly<Record<string, string>>;
  decide: (args: DecideArgs) => Promise<void>;
  undo: (args: UndoArgs) => Promise<void>;
};
const DecisionsContext = createContext<DecisionsCtx>({
  hidden: new Set(),
  cardHidden: new Set(),
  decided: new Map(),
  justDecided: {},
  decide: async () => {},
  undo: async () => {},
});
const useDecisionsCtx = () => useContext(DecisionsContext);
const openGates = (tasks: Task[], hidden: ReadonlySet<string>) =>
  tasks.filter((t) => t.status === "待拍板" && !hidden.has(t.id));

// Stable decision keys per card kind (server stores them verbatim).
const infraDecisionKey = (title: string) => `infra:${title}`;
const quotaDecisionKey = (w: { key: string }) => `quota:${w.key}`;
const quotaAltKey = (providerLabel: string, windowLabel: string) =>
  `quota-label:${providerLabel} ${windowLabel}`;
const orcaDecisionKey = (id: string) => `orca:${id}`;
const orcaAltKey = (question: string) => `orca-q:${question.trim()}`;
const INDEX_DECISION_KEY = "index-reminder:example";

// A quota decision holds for its window only: once the window resets
// (reset time passed, or a full window length since she decided when
// no reset time is known) the alert may come back if still low.
function quotaDecisionActive(
  entry: DecisionEntry,
  windowLabel: string,
  resetAt: string,
  now: number,
): boolean {
  const decidedMs = parseTime(entry.decidedAt);
  if (decidedMs === null) return true;
  const resetMs = parseTime(resetAt);
  if (resetMs !== null && decidedMs < resetMs && now >= resetMs) return false;
  const windowMs = /5\s*小时|5h/.test(windowLabel)
    ? 5 * 60 * 60 * 1000
    : 7 * 24 * 60 * 60 * 1000;
  return now - decidedMs < windowMs;
}
function quotaWindowDecided(
  w: {
    key: string;
    providerLabel: string;
    windowLabel: string;
    resetAt: string;
  },
  decided: ReadonlyMap<string, DecisionEntry>,
  now: number,
): boolean {
  const entry =
    decided.get(quotaDecisionKey(w)) ??
    decided.get(quotaAltKey(w.providerLabel, w.windowLabel));
  return !!entry && quotaDecisionActive(entry, w.windowLabel, w.resetAt, now);
}
function orcaGateDecided(
  g: { id: string; question: string },
  hidden: ReadonlySet<string>,
): boolean {
  return hidden.has(orcaDecisionKey(g.id)) || hidden.has(orcaAltKey(g.question));
}

// The few-seconds 已定 + 撤销 state every 待我定 card shows after she
// taps, before the card disappears for good.
function DecidedRow({
  option,
  onUndo,
}: {
  option: string;
  onUndo: () => Promise<void>;
}) {
  const [undoing, setUndoing] = useState(false);
  const [error, setError] = useState("");
  return (
    <div className="mt-3 rounded-2xl bg-[var(--surface-alt)] px-4 py-3">
      <p className="text-[15px] font-medium text-[var(--text)]">
        已定：{option}。存好了，也发给总指挥了，这张卡马上消失。
      </p>
      <button
        type="button"
        aria-label={`撤销决定：${option}`}
        disabled={undoing}
        onClick={() => {
          if (undoing) return;
          setUndoing(true);
          setError("");
          void onUndo()
            .catch((e: unknown) =>
              setError(
                `撤销没成：${e instanceof Error ? e.message : "网络或服务异常"}。决定还在。`,
              ),
            )
            .finally(() => setUndoing(false));
        }}
        className="approve-act mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-60"
      >
        {undoing ? "撤销中…" : "点错了，撤销"}
      </button>
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </div>
  );
}

const STATUS_LABEL: Record<Status, string> = {
  BLOCKED: "等前面的事",
  READY: "准备好待派",
  RUNNING: "正在做",
  VERIFYING: "等验收",
  MERGING: "正在合并",
  DONE: "已做完",
  FAILED: "没做成",
  "待拍板": "等你拍板",
  "待补登记": "还差登记",
  "停滞/待输入": "停住等补充",
  CANCELLED: "已取消",
};
const BOARD_ORDER: Status[] = [
  "待拍板",
  "RUNNING",
  "VERIFYING",
  "MERGING",
  "READY",
  "停滞/待输入",
  "BLOCKED",
  "待补登记",
  "FAILED",
  "DONE",
  "CANCELLED",
];

const KIND_LABEL: Record<string, string> = {
  report: "汇报",
  "review-request": "请复核",
  start: "开工",
  done: "交活",
  progress: "进展",
  delegate: "委派",
  "task-ack": "接活",
  finding: "发现",
  directive: "指令",
  reply: "回复",
  dispatch: "派活",
  handoff: "交接",
  ruling: "裁决",
  review: "复核",
  "roster-change": "名单",
  "inventory-done": "清点",
  "trial-done": "试验",
};
// Unknown English record kinds read as plain Chinese, never as raw codes.
const kindLabel = (kind: string) =>
  KIND_LABEL[kind] ?? (/^[a-z0-9-]+$/i.test(kind) ? "记录" : kind);

// Tool/activity-style records fold into one quiet row, Codex-style.
const ACTIVITY_KINDS = new Set(["start", "progress", "task-ack", "roster-change"]);

const seatText = (seat: number) => (seat > 0 ? String(seat).padStart(2, "0") : "—");
const modelText = (model: string) => {
  const v = model.trim();
  return v && v !== "未记录" ? v : "模型未记录";
};
const shortModel = (model: string) =>
  modelText(model).split(/[（(]/)[0]?.trim() || modelText(model);
const effortText = (effort: string) => {
  const v = effort.trim().replace(/^思考/, "");
  return `思考${v || "未记录"}`;
};
// Which Agent platform a person runs on, read off their recorded model /
// workstation name. Unknown stays 平台未记录 — never guessed into a brand.
function platformOf(model: string, name = "", fn = ""): string {
  const t = `${name} ${model} ${fn}`;
  // Explicit recorded model wins over a workstation name that merely
  // mentions another platform (e.g. model "Claude Code" on a 总指挥-named
  // seat is Claude Code, not Muse).
  if (/claude code|sonnet/i.test(model)) return "Claude Code";
  if (/总指挥|Muse Spark/i.test(t)) return "Muse";
  if (/Muse 子代理/i.test(t)) return "Muse";
  if (/zcode/i.test(t)) return "ZCode";
  if (/minimax|mcode/i.test(t)) return "MiniMax Code";
  if (/kimi|today/i.test(t)) return "Today";
  if (/gemini/i.test(t)) return "Gemini CLI";
  if (/qoder|qwen/i.test(t)) return "Qoder";
  if (/orca/i.test(t)) return "Orca";
  if (/deepseek|subq|ember|opencode|免费模型/i.test(t)) return "OpenCode";
  if (/glm/i.test(t)) return "GLM API";
  if (/sonnet|claude code|claude/i.test(t)) return "Claude Code";
  if (/gpt|codex|astra|terra/i.test(t)) return "Codex CLI";
  return "平台未记录";
}
// Model tier per 工程制度第七节：高端 Astra/Spark/Sonnet/Opus/Kimi K3.1 Pro,
// 中端 MiniMax M4/GLM/DeepSeek/Gemini/Qwen/Kimi 常规/Terra, 有限 OpenCode
// 免费小模型与 Flash 轻量档. DeepSeek/Gemini Flash are 中端 by the table, so
// they match before the generic Flash rule; a mixed record naming a free
// small model reads 有限 (weakest link for dispatch). Unknown = no label.
function modelTier(model: string, _name = "", _fn = ""): string | null {
  // Tier reads the recorded model only — a workstation name mentioning a
  // platform never upgrades an unrecorded model.
  const t = model;
  if (/subq|ember|免费小模型|免费模型/i.test(t)) return "有限";
  if (/astra|6\.3|muse|spark|sonnet|opus|claude code|k3\.1/i.test(t)) return "高端";
  if (/terra|minimax|glm|deepseek|gemini|qwen|kimi/i.test(t)) return "中端";
  if (/flash/i.test(t)) return "有限";
  return null;
}
const platformTag = (model: string, effort: string, name = "", fn = "") => {
  const tier = modelTier(model, name, fn);
  return `${platformOf(model, name, fn)} · ${shortModel(model)} · ${effortText(effort)}${tier ? ` · ${tier}` : ""}`;
};
// List rows show the person's name without model/thinking suffixes
// baked into some workstation names; the detail page keeps the full name.
function shortBotName(name: string): string {
  let out = name
    .replace(/[(（][^)）]*(?:GPT|Claude|DeepSeek|Codex|Sonnet|Flash|Astra|GLM|Kimi|Qwen|免费模型)[^)）]*[)）]/gi, "")
    .replace(/^(?:GLM|GPT|Claude|DeepSeek|Kimi|Qwen)[-\d.]*\s*/i, "")
    .replace(/-(?:Astra|Claude|Codex|Sonnet|GLM|Kimi|Qwen)$/i, "")
    .trim();
  const parts = out.split("·");
  if (parts.length >= 2) {
    const tail = parts.slice(1).join("·");
    if (/思考|GPT|Claude|DeepSeek|Codex|Sonnet|Flash|Astra|GLM|Kimi|Qwen/i.test(tail))
      out = parts[0] ?? out;
  }
  return out || name;
}
const isChief = (name: string, fn: string) =>
  name.includes("总指挥") || fn === "总控调度";

// Cluster names she sees: internal codenames stay in the data, the
// screen reads plain Chinese.
const FN_LABEL: Record<string, string> = {
  "首席科学家·K3": "首席科学家·表达内核",
  "首席科学家·K3外": "首席科学家·其他方向",
  mind研究: "想法研究",
};
const fnLabel = (fn: string) => FN_LABEL[fn] ?? fn;

// ---------- Chinese display names （中文名，编号私底下用） ----------
// The user addresses people by a stable, pleasant Chinese name （小红/小明
// style); seat numbers and internal workstation names stay private and
// never render. Names are assigned deterministically over the roster in
// seat order (new people append, nobody's name changes), the chief is
// 小总， and a name she sets herself in edit mode always wins (persisted
// in prefs). Dispatch happens by Chinese name; the internal key rides
// along invisibly in room members / message context.
const CN_NAME_POOL: string[] = (() => {
  const single =
    "红明华强磊洋艳杰涛超雪晨阳涵桐欣怡浩宇墨诺妍馨泽轩睿然鸣天豪梓诗雨晴云月星辰风林泉山川海河湖江松竹梅兰菊荷莲蓉萍芳芬英秀珍玉珠玲珊瑛璐瑶琪琳琦璇玥玫瑰珍珠宝贝乐乐欢欢笑笑甜甜蜜蜜圆圆满满安安宁宁平平顺顺康康健健福福禄禄喜喜财财旺旺兴兴隆隆盛盛昌昌荣荣贵贵富富贵".split(
      "",
    );
  const two = [
    "子涵", "雨桐", "欣怡", "浩宇", "子墨", "一诺", "依诺", "欣妍", "可馨",
    "雨泽", "宇轩", "子睿", "浩然", "一鸣", "天宇", "子豪", "子轩", "雨欣",
    "梓涵", "诗涵", "梦瑶", "嘉怡", "佳怡", "思涵", "思远", "致远", "明轩",
    "明哲", "俊杰", "俊豪", "文博", "文轩", "子谦", "子瑜", "若溪", "若琳",
    "语嫣", "语桐", "晓彤", "晓雪", "晓梅", "春梅", "秋菊", "冬梅", "夏荷",
    "春兰", "秋实", "平安", "健康", "快乐", "幸福", "美满", "团圆", "吉祥",
    "如意", "顺心", "安康", "安宁", "宁静", "建国", "建军", "建华", "国强",
    "国庆", "志强", "志明", "志远", "秀英", "秀兰", "秀珍", "玉兰", "玉珍",
    "玉梅", "春花", "秋月", "冬雪", "夏雨", "春风", "秋风", "晨光", "晨曦",
    "朝阳", "晚晴", "晴天", "晴空", "星辰", "星光", "月光", "月华", "云飞",
    "云帆", "海涛", "海峰", "海燕", "江涛", "江河", "山峰", "松涛", "竹青",
    "梅香", "兰香", "菊香", "荷香", "莲心", "蓉蓉", "萍萍", "芳芳", "芬芬",
    "英英", "秀秀", "珍珍", "玉玉", "珠珠", "玲玲", "珊珊", "瑛瑛", "璐璐",
    "瑶瑶", "琪琪", "琳琳", "琦琦", "璇璇", "玥玥", "玫玫", "瑰瑰",
  ];
  const pool = [
    ...single.map((c) => `小${c}`),
    ...two,
    ...single.slice(0, 60).map((c) => `阿${c}`),
  ];
  return [...new Set(pool)];
})();
// Assign unique names over an ordered universe of internal keys. The
// stride keeps neighbouring seats from getting look-alike names.
function assignCnNames(keys: string[], chiefKey: string): Map<string, string> {
  const out = new Map<string, string>();
  const used = new Set<string>(["小总"]);
  if (chiefKey) out.set(chiefKey, "小总");
  // A key that already is a human-friendly Chinese name (灵光, 小总) is a
  // display name, not an internal workstation code: never rename it.
  // Placeholder names still get a friendly name.
  const isDisplayName = (s: string) =>
    /^[\u4e00-\u9fa5]{2,6}$/.test(s) ;
  let i = 0;
  for (const key of keys) {
    if (!key || key === "我" || out.has(key)) continue;
    if (isDisplayName(key)) { out.set(key, key); used.add(key); continue; }
    let idx = (i * 37 + 11) % CN_NAME_POOL.length;
    while (used.has(CN_NAME_POOL[idx] ?? "")) idx = (idx + 1) % CN_NAME_POOL.length;
    const name = CN_NAME_POOL[idx] ?? `小伙伴${i + 1}`;
    used.add(name);
    out.set(key, name);
    i += 1;
  }
  return out;
}
// A name outside the known universe (rare: a sender with no roster row)
// still gets a stable Chinese name from its hash — never the raw code.
function fallbackCnName(key: string): string {
  if (key === "我") return "我";
  if (key.includes("总指挥")) return "小总";
  let h = 2166136261;
  for (let i = 0; i < key.length; i++) {
    h ^= key.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return CN_NAME_POOL[Math.abs(h) % CN_NAME_POOL.length] ?? "小伙伴";
}

// Feed heartbeat is naive UTC ISO; treat missing tz as UTC.
function parseTime(value: string): number | null {
  if (!value) return null;
  const hasTz = /Z$|[+-]\d{2}:?\d{2}$/.test(value);
  const ms = Date.parse(hasTz ? value : `${value}Z`);
  return Number.isNaN(ms) ? null : ms;
}
// A message still waiting this long gets a 催一下 button (the server
// also re-wakes it on its own; this is her manual nudge).
function waitedLong(updatedAt: string): boolean {
  const t = parseTime(updatedAt);
  return t !== null && Date.now() - t > 2 * 60_000;
}
function ageText(ms: number): string {
  const sec = Math.max(0, Math.floor(ms / 1000));
  if (sec < 60) return `${sec} 秒前`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} 分钟前`;
  const hr = Math.floor(min / 60);
  if (hr < 48) return `${hr} 小时 ${min % 60} 分前`;
  return `${Math.floor(hr / 24)} 天前`;
}
// 拉取状态机（2026-12-18 急修「数据已过期，正在重新拉取」卡死）：
// 旧横条只看数据年龄、文案写死「正在重新拉取」，与真实请求无关——
// 送达断了也永远显示正在拉取，不超时、不报错、没重试入口。
// 现在分四态且每态有上限：dispatching 派拉取请求（15 秒超时）、
// waiting 已派等送达（60 秒没送达明标失败）、failed 明标原因+重试钮、
// idle 未派。成功只认数据时间戳真前进（baseline 对照），不认请求返回。
const PULL_DISPATCH_TIMEOUT_MS = 15_000;
const PULL_DELIVERY_TIMEOUT_MS = 60_000;
type PullPhase = "idle" | "dispatching" | "waiting" | "failed";
type PullState = {
  phase: PullPhase;
  startedAt: number;
  baselineMs: number | null;
  reason: string;
};
const PULL_IDLE: PullState = { phase: "idle", startedAt: 0, baselineMs: null, reason: "" };
function withPullTimeout<T>(promise: Promise<T>, ms: number, message: string): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | null = null;
  return Promise.race([
    promise,
    new Promise<never>((_resolve, reject) => {
      timer = setTimeout(() => reject(new Error(message)), ms);
    }),
  ]).finally(() => {
    if (timer) clearTimeout(timer);
  });
}
function clockText(value: string): string {
  if (!value) return "";
  if (!value.includes("T")) return value;
  const ms = parseTime(value);
  if (ms === null) return "";
  const d = new Date(ms);
  const hm = d.toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  return d.toDateString() === new Date().toDateString()
    ? hm
    : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}
// Chat time规范：气泡流里居中分隔（昨天 20:35），列表右上角短时间
// （今天只显时分、昨天显昨天、一周内显星期、更早显月/日）。
function chatTimeLabel(value: string): string {
  const ms = parseTime(value);
  if (ms === null) return "";
  const d = new Date(ms);
  const hm = d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const day = new Date(d); day.setHours(0, 0, 0, 0);
  const diff = Math.round((today.getTime() - day.getTime()) / 86400000);
  if (diff === 0) return hm;
  if (diff === 1) return `昨天 ${hm}`;
  if (d.getFullYear() === today.getFullYear()) return `${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
}
function listTimeLabel(value: string): string {
  const ms = parseTime(value);
  if (ms === null) return "";
  const d = new Date(ms);
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const day = new Date(d); day.setHours(0, 0, 0, 0);
  const diff = Math.round((today.getTime() - day.getTime()) / 86400000);
  if (diff === 0) return d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  if (diff === 1) return "昨天";
  if (diff > 1 && diff < 7) return `星期${"日一二三四五六"[d.getDay()]}`;
  return `${d.getMonth() + 1}/${d.getDate()}`;
}
// A centred time divider belongs before the first message and whenever
// half an hour (or a day) has passed since the previous one.
function showTimeDivider(prev: string, cur: string): boolean {
  const c = parseTime(cur);
  if (c === null) return false;
  const p = parseTime(prev);
  if (p === null) return true;
  return c - p > 30 * 60 * 1000 || new Date(c).toDateString() !== new Date(p).toDateString();
}
function useNow(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}

// ---------- small pieces ----------
function Icon({ d, size = 18 }: { d: string; size?: number }) {
  const solid = ICON_FILL[d];
  if (solid)
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" className="shrink-0">
        {solid.map((p, i) => <path key={i} d={p} fillRule="evenodd" clipRule="evenodd" />)}
      </svg>
    );
  const paths = ICON_PATHS[d];
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={paths ? 1.75 : 2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="shrink-0"
    >
      {paths ? paths.map((p, i) => <path key={i} d={p} />) : <path d={d} />}
    </svg>
  );
}

function TabIcon({ name, size = 24 }: { name: string; size?: number }) {
  const t = TAB_PATHS[name];
  if (!t) return <Icon d={name} size={size} />;
  const shape = (cls: string, ps: string[], stroke: number | null) =>
    stroke ? (
      <svg className={cls} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={stroke} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {ps.map((p, i) => <path key={i} d={p} />)}
      </svg>
    ) : (
      <svg className={cls} width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
        {ps.map((p, i) => <path key={i} d={p} fillRule="evenodd" clipRule="evenodd" />)}
      </svg>
    );
  const lineStroke = t.kind === "t" ? 1.75 : null;
  const on = t.fill.length ? shape("tg-fill", t.fill, null) : shape("tg-fill", t.line, 2.4);
  return (
    <span className="tab-glyph" style={{ width: size, height: size }}>
      {shape("tg-line", t.line, lineStroke)}
      {on}
    </span>
  );
}

const ICON = {
  search: "search",
  refresh: "refresh",
  back: "back",
  x: "x",
  up: "M12 19V5m-7 7 7-7 7 7",
  users: "users",
  tasks: "tasks",
  scale: "scale",
  replay: "replay",
  wallet: "wallet",
  play: "play",
  pause: "pause",
  pencil: "pencil",
  pin: "pin",
  eye: "eye",
  eyeOff: "eyeOff",
  chevUp: "chevUp",
  chevDown: "chevDown",
  chevRight: "chevRight",
  check: "check",
  chat: "chat",
  list: "list",
  dots: "dots",
  fleet: "fleet",
  branch: "branch",
  gate: "gate",
  plus: "plus",
  medal: "medal",
  template: "template",
  daily: "daily",
  feishu: "feishu",
  star: "star",
  handoff: "handoff",
  home: "home",
  menu: "menu",
  gear: "gear",
  grid: "grid",
  gridDots: "gridDots",
  folder: "folder",
  bell: "bell",
  shield: "shield",
  lock: "lock",
  mic: "mic",
  copy: "copy",
  reply: "reply",
  smile: "smile",
  info: "info",
  chart: "chart",
  sliders: "sliders",
  clock: "clock",
  compose: "compose",
  database: "database",
  wave: "wave",
  site: "site",
  records: "records",
  panorama: "panorama",
  waits: "waits",
  rank: "rank",
  vision: "vision",
  platform: "platform",
  disputes: "disputes",
  replay2: "replay2",
  cost: "cost",
  tmpl: "tmpl",
  daily2: "daily2",
  hsearch: "hsearch",
  feishu2: "feishu2",
  tabChat: "tabChat",
  tabGate: "tabGate",
  tabTasks: "tabTasks",
  tabAgents: "tabAgents",
  tabMore: "tabMore",
};

// Bot avatars: DS Bot's original character system, copied verbatim into
// src/dsbot/ (Apache-2.0, see src/dsbot/README.md) — flat art plus the
// live 3D animation engine (dsbot/avatar/). Assignment is upstream's:
// lookOf({id}) hashes the bot name (FNV-1a) into a character + ink, so
// faces scatter across the list yet each bot keeps its own; the chief
// wears MAIN_LOOK (the whale). Wiring mirrors upstream mark.js BotMark /
// useLive: the flat SVG paints first, a LiveMark canvas takes over from
// the same pose when the mark first moves; one shared clock animates
// only visible marks, off-screen and hidden-page marks are skipped, and
// prefers-reduced-motion holds them still. Running bots play the
// upstream 'working' state; resting bots are 'live' at the 'lively'
// motion level, so they blink and fidget like upstream's sidebar.
// Seat numbers stay in the text beside the avatar.
let dsMotionReady = false;
function ensureDsMotionSettings() {
  if (dsMotionReady || typeof document === "undefined") return;
  dsMotionReady = true;
  // Upstream reads its motion level from body[data-bt-motion]
  // (avatar/live.js motionSettings); 'lively' is what makes resting
  // marks blink and fidget. Dark mode reaches the engine the same way
  // upstream signals it: body[data-ds-dark-theme] flips the ink epoch.
  document.body.dataset.btMotion = "lively";
  const dark = window.matchMedia("(prefers-color-scheme: dark)");
  const syncDark = () => {
    if (dark.matches) document.body.dataset.dsDarkTheme = "";
    else delete document.body.dataset.dsDarkTheme;
  };
  syncDark();
  dark.addEventListener?.("change", syncDark);
}

function Avatar({
  name = "",
  running,
  chief,
  size: sizeProp = 36,
}: {
  name?: string;
  seat?: number;
  running?: boolean;
  chief?: boolean;
  size?: number;
}) {
  // The size asked for is the size shown (list 52, header 40, group
  // bubble 36) on a rice-yellow backdrop, the glyph optically centered
  // at ~84% so every face reads the same size and nothing stretches.
  // Status is only the small dot.
  const box = Math.min(72, Math.max(24, sizeProp));
  const size = Math.round(box * 0.84);
  const look = chief ? MAIN_LOOK : lookOf({ id: name });
  const state = running ? "working" : "idle";
  const maskId = useId().replace(/[^a-zA-Z0-9]/g, "");
  const markup = useMemo(
    () => characterMarkup(look.shape, look.color).replaceAll(MASK_ID, `bt-${maskId}`),
    [look.shape, look.color, maskId],
  );
  const hostRef = useRef<HTMLSpanElement>(null);
  const markRef = useRef<DsLiveMarkInstance | null>(null);
  // Made once per shape and kept until the mark goes, so it plays its
  // way back to rest instead of jumping there (upstream useLive).
  useEffect(() => {
    ensureDsMotionSettings();
    const node = hostRef.current;
    if (!node) return undefined;
    const mark = new LiveMark(node, {
      look: { shape: shapeId(look.shape), color: look.color },
      def: shapeOf(look.shape),
      size,
      seed: fnv1a(name || look.shape),
      live: true,
      state,
    });
    markRef.current = mark;
    return () => {
      mark.destroy();
      if (markRef.current === mark) markRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [look.shape]);
  useEffect(() => {
    markRef.current?.update({
      look: { shape: shapeId(look.shape), color: look.color },
      def: shapeOf(look.shape),
      size,
      live: true,
      state,
    });
  }, [look.shape, look.color, size, state]);
  return (
    <span
      aria-hidden="true"
      className="wx-avatar relative grid shrink-0 select-none place-items-center self-start bg-[var(--surface-alt)]"
      style={{ width: box, height: box, minWidth: box, minHeight: box, borderRadius: Math.round(box * 0.28) }}
    >
      <span
        ref={hostRef}
        className="bt-mark aspect-square shrink-0"
        data-shape={shapeId(look.shape)}
        data-state={state}
        style={{ width: size, height: size, minWidth: size, minHeight: size }}
        onPointerEnter={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          markRef.current?.act((engine) =>
            engine.pet(true, e.clientX < rect.left + rect.width / 2 ? -1 : 1),
          );
        }}
        onPointerLeave={() => markRef.current?.act((engine) => engine.pet(false))}
        onClick={() => markRef.current?.act((engine) => engine.poke())}
      >
        <svg
          width={size}
          height={size}
          viewBox="0 0 100 100"
          style={{ display: "block", overflow: "visible" }}
          dangerouslySetInnerHTML={{ __html: markup }}
        />
      </span>
      {running && (
        <span className="live-dot absolute -bottom-0.5 -right-0.5 z-10 h-2.5 w-2.5 rounded-full border-2 border-[var(--bg)] bg-[var(--green)]" />
      )}
    </span>
  );
}

function KindChip({ kind }: { kind: string }) {
  const danger = kind === "ruling" || kind === "review-request";
  return (
    <span
      className="shrink-0 rounded-full px-2 py-px text-[11px] font-medium leading-4"
      style={{
        background: "var(--surface-alt)",
        color: danger ? "var(--amber)" : "var(--dim)",
      }}
    >
      {kindLabel(kind)}
    </span>
  );
}

function StatusDot({ status, stale }: { status: Status; stale?: boolean }) {
  const color = stale
    ? "var(--amber)"
    : status === "RUNNING" || status === "MERGING"
      ? "var(--green)"
      : status === "BLOCKED" || status === "FAILED"
        ? "var(--red)"
        : status === "VERIFYING" || status === "待拍板" || status === "停滞/待输入"
          ? "var(--amber)"
          : "var(--faint)";
  return (
    <span
      aria-hidden="true"
      className={`h-2 w-2 shrink-0 rounded-full ${status === "RUNNING" && !stale ? "live-dot" : ""}`}
      style={{ background: color }}
    />
  );
}

// A RUNNING task with no recent real activity is not shown as live:
// 10 分钟内有活动才算真在干；超 10 分钟没动静（或没活动记录）标
// 可能卡住，超 30 分钟就是旧记录，不再算在干（见 buildBots 三档）。
function taskStale(t: Task, now: number): boolean {
  if (t.status !== "RUNNING" && t.status !== "MERGING") return false;
  const ms = parseTime(t.lastActivityAt);
  return ms === null || now - ms > 10 * 60 * 1000;
}
function activityText(t: Task, now: number): string {
  const ms = parseTime(t.lastActivityAt);
  if (ms === null) return "无活动记录";
  return `最后活动 ${ageText(now - ms)}`;
}

// Long messages never flood the feed: past ~240 chars the default is a
// short summary (the opening sentences, markdown stripped) with one big
// tap target to open the full text. Opening streams the text in like a
// chat reply arriving; tapping the text finishes it instantly. The full
// original is always one tap away, never truncated away.
function summaryOf(text: string, max = 90): string {
  const plain = text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/[#>*`_|-]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (plain.length <= max) return plain;
  const cut = plain.slice(0, max);
  const stop = Math.max(
    cut.lastIndexOf("。"),
    cut.lastIndexOf("；"),
    cut.lastIndexOf("！"),
    cut.lastIndexOf("？"),
  );
  return `${stop > 40 ? cut.slice(0, stop + 1) : cut}…`;
}

const prefersReducedMotion = () =>
  typeof window !== "undefined" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// Reveal text progressively (streaming显字）. Used when a long message is
// opened and when a fresh chief reply lands. Instant under reduced
// motion; `done` flips when the whole text is on screen.
function useStreamedText(text: string, active: boolean): { shown: string; done: boolean; finish: () => void } {
  const [count, setCount] = useState(0);
  const [finished, setFinished] = useState(false);
  useEffect(() => {
    if (!active) return;
    if (prefersReducedMotion() || text.length <= 240) {
      setCount(text.length);
      setFinished(true);
      return;
    }
    setCount(0);
    setFinished(false);
    const step = Math.max(8, Math.ceil(text.length / 45));
    const timer = setInterval(() => {
      setCount((c) => {
        const next = c + step;
        if (next >= text.length) {
          clearInterval(timer);
          setFinished(true);
          return text.length;
        }
        return next;
      });
    }, 24);
    return () => clearInterval(timer);
  }, [text, active]);
  return {
    shown: finished ? text : text.slice(0, count),
    done: finished,
    finish: () => {
      setCount(text.length);
      setFinished(true);
    },
  };
}

function ExpandableText({
  text,
  limit = 120,
  dim,
  tone = "plain",
  streamOnMount = false,
}: {
  text: string;
  limit?: number;
  dim?: boolean;
  // Inside her blue bubble the fold controls turn white; in a gray
  // bubble they take the chat blue. Plain keeps the console accent.
  tone?: "plain" | "me" | "other";
  // Fresh reply just landed: stream it in without waiting for a tap,
  // but still collapse to summary once it has been read (next mount).
  streamOnMount?: boolean;
}) {
  const [open, setOpen] = useState(streamOnMount);
  const long = text.length > limit;
  const [reader, setReader] = useState(false);
  const [animate, setAnimate] = useState(streamOnMount);
  const streamed = useStreamedText(text, open && long && animate);
  const full = !animate || streamed.done;
  if (!long) {
    return (
      <div className="min-w-0">
        <MarkdownText text={text} dim={dim} />
      </div>
    );
  }
  if (!open) {
    return (
      <div className="min-w-0">
        <p className={`line-clamp-4 text-[16px] leading-[1.55] ${tone === "me" ? "text-white" : dim ? "text-[var(--dim)]" : "text-[var(--text)]"}`}>
          {summaryOf(text, 220)}
        </p>
        <button
          type="button"
          aria-expanded={false}
          aria-label={`点开看全文，共 ${text.length} 字`}
          onClick={() => {setAnimate(false);setOpen(true);}}
          className={`mt-0.5 flex min-h-[44px] items-center gap-1.5 py-1 text-left text-sm font-medium ${tone === "me" ? "text-white/90 underline underline-offset-2" : tone === "other" ? "text-[var(--bubble-me)]" : "text-[var(--accent)]"}`}
        >
          <span>展开全文</span>
          <span className={`shrink-0 tabular-nums text-[13px] font-normal ${tone === "me" ? "text-white/70" : "text-[var(--faint)]"}`}>
            共 {text.length} 字 ▾
          </span>
        </button>
        <button type="button" className="min-h-[44px] text-sm underline" onClick={()=>setReader(true)}>独立阅读 ›</button>
        {reader&&<HomeSubpage title="全文阅读" nested onClose={()=>setReader(false)}><section className="grp p-4"><MarkdownText text={text}/></section></HomeSubpage>}
      </div>
    );
  }
  return (
    <div className="min-w-0">
      <div onClick={full ? undefined : streamed.finish}>
        <MarkdownText text={full ? text : streamed.shown} dim={dim} />
        {!full && (
          <span aria-hidden="true" className="think-cursor text-[var(--faint)]">▍</span>
        )}
      </div>
      <button
        type="button"
        aria-expanded={true}
        aria-label="收起这条长消息"
        onClick={() => {setAnimate(false);setOpen(false);}}
        className="mt-0.5 flex min-h-[44px] items-center gap-1.5 py-1 text-left text-sm font-medium text-[var(--accent)]"
      >
        <span>收起</span>
        <span className="shrink-0 tabular-nums text-[13px] font-normal text-[var(--faint)]">
          共 {text.length} 字 ▴
        </span>
      </button>
      <button type="button" className="min-h-[44px] text-sm underline" onClick={()=>setReader(true)}>独立阅读 ›</button>
      {reader&&<HomeSubpage title="全文阅读" nested onClose={()=>setReader(false)}><section className="grp p-4"><MarkdownText text={text}/></section></HomeSubpage>}
    </div>
  );
}


// ---------- chat规范：气泡 / 文件卡 / 时间分隔 ----------
// One bubble language everywhere she chats (single, group, chief,
// records): the other side sits left in a light-gray bubble, her own
// words sit right in blue. 16px/1.55, padding 10x14, radius 20,
// at most 78% wide on the phone. A file mentioned as an attachment
// (standalone line, 下载…, or with a size) lifts out of the text into
// its own card, like the reference screenshot; a code filename inside
// a sentence stays inline text and never becomes a fake attachment.
type FileMention = { name: string; ext: string; size: string; url: string };
const FILE_EXTS =
  "md|markdown|zip|rar|7z|tar|gz|pdf|docx?|xlsx?|pptx?|txt|csv|json|jsonl|tsx?|jsx?|css|html?|png|jpe?g|gif|webp|svg|mp3|mp4|mov|wav";
const FILE_TYPE_LABEL: Record<string, string> = {
  md: "Markdown 文件", markdown: "Markdown 文件", zip: "压缩包", rar: "压缩包",
  "7z": "压缩包", tar: "压缩包", gz: "压缩包", pdf: "PDF 文件",
  doc: "Word 文件", docx: "Word 文件", xls: "表格文件", xlsx: "表格文件",
  ppt: "幻灯片文件", pptx: "幻灯片文件", txt: "文本文件", csv: "表格文件",
  json: "数据文件", jsonl: "数据文件", ts: "代码文件", tsx: "代码文件",
  js: "代码文件", jsx: "代码文件", css: "样式文件", html: "网页文件",
  htm: "网页文件", png: "图片", jpg: "图片", jpeg: "图片", gif: "图片",
  webp: "图片", svg: "图片", mp3: "音频", wav: "音频", mp4: "视频", mov: "视频",
};
const FILE_TILE_COLOR: Record<string, string> = {
  md: "#5b8def", markdown: "#5b8def", zip: "#7c5cd6", rar: "#7c5cd6",
  "7z": "#7c5cd6", tar: "#7c5cd6", gz: "#7c5cd6", pdf: "#d64545",
  doc: "#9a4b27", docx: "#9a4b27", xls: "#1f9d66", xlsx: "#1f9d66",
  ppt: "#e07b39", pptx: "#e07b39", png: "#0e9f6e", jpg: "#0e9f6e",
  jpeg: "#0e9f6e", gif: "#0e9f6e", webp: "#0e9f6e", svg: "#0e9f6e",
};
function extractFiles(text: string): { rest: string; files: FileMention[] } {
  const files: FileMention[] = [];
  const seen = new Set<string>();
  const kept: string[] = [];
  const nameRe = new RegExp(
    `(https?:\\/\\/[^\\s)]+?\\.(${FILE_EXTS})\\b[^\\s)]*)|([^\\s，。；：、（）【】\\[\\]"'<>|/\\\\]{1,60}(?: [^\\s，。；：、（）【】\\[\\]"'<>|/\\\\]{1,40})?\\.(${FILE_EXTS}))\\b`,
    "gi",
  );
  // Screenshot shape: filename on one line, its size on the next.
  const joined = text.replace(
    new RegExp(`(\\.(?:${FILE_EXTS}))\\s*\\n\\s*(\\d+(?:\\.\\d+)?\\s*(?:KB|MB|GB|B|字节))`, "gi"),
    "$1 $2",
  );
  for (const line of joined.split("\n")) {
    let rest = line;
    for (const match of [...line.matchAll(nameRe)]) {
      const url = match[1] ?? "";
      let name = url
        ? decodeURIComponent(url.split("/").pop() ?? url)
        : (match[3] ?? "");
      const ext = (match[2] ?? match[4] ?? "").toLowerCase();
      name = name.replace(/^(下载|附件|文件)[:：]?\s*/, "").trim();
      if (!name || !ext) continue;
      const after = line.slice((match.index ?? 0) + match[0].length, (match.index ?? 0) + match[0].length + 24);
      const size = after.match(/^\s*[（(]?\s*(\d+(?:\.\d+)?\s*(?:KB|MB|GB|B|字节))/i)?.[1] ?? "";
      const bare = line.trim().replace(/[。.]$/, "");
      const standalone =
        bare === match[0].trim() ||
        bare === `${match[0].trim()} ${size}`.trim() ||
        new RegExp(`^下载\\s*${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`).test(bare);
      // A card means an attachment: it needs a size or a real link as
      // evidence. A bare filename mention stays in the text bubble.
      const attachmentLike =
        (Boolean(size) || Boolean(url)) &&
        (standalone || Boolean(size) || /下载|附件|发给你|发给我/.test(line));
      if (!attachmentLike) continue;
      if (!seen.has(name)) {
        seen.add(name);
        files.push({ name, ext, size: size.replace(/\s+/g, " ").toUpperCase(), url });
      }
      // Only a standalone file line leaves the text; a sentence that
      // mentions the file keeps its words whole, card underneath.
      if (standalone) rest = rest.replace(match[0], "").replace(size, "");
    }
    rest = rest.replace(/^\s*下载\s*$/, "").trim();
    if (rest && !/^[，。；：、·\-—（）()【】\s]+$/.test(rest)) kept.push(rest);
    else if (!files.length && line.trim()) kept.push(line);
  }
  return { rest: kept.join("\n").trim(), files };
}

function FileCard({ file }: { file: FileMention }) {
  const [details,setDetails]=useState(false); const [feedback,setFeedback]=useState("");
  const inner = (
    <>
      <span
        aria-hidden="true"
        className="grid h-12 w-10 shrink-0 place-items-center rounded-[10px] text-[11px] font-bold uppercase tracking-wide text-white"
        style={{ background: FILE_TILE_COLOR[file.ext] ?? "#8a7a5c" }}
      >
        {file.ext}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block break-all text-[16px] font-medium leading-6 text-[var(--text)]">
          {file.name}
        </span>
        <span className="block text-[13px] leading-5 text-[var(--chat-meta)]">
          {file.size || FILE_TYPE_LABEL[file.ext] || "文件"}
          {file.url ? "" : " · 没有附件，点不开"}
        </span>
      </span>
    </>
  );
  const cls =
    "flex w-[min(320px,78vw)] items-center gap-3 rounded-[18px] border border-[var(--chat-line)] bg-[var(--chat-bg)] px-3.5 py-3 text-left";
  return <div className="max-w-full">{file.url ? (
    <a href={file.url} target="_blank" rel="noreferrer" className={cls} aria-label={`打开文件 ${file.name}`}>
      {inner}
    </a>
  ) : (
    <div className={cls} role="group" aria-label={`文件 ${file.name}${file.size ? `，${file.size}` : ""}，没有附件，点不开`}>
      {inner}
    </div>
  )}<button type="button" className="min-h-[44px] text-sm text-[var(--dim)]" onClick={(e)=>{if(details)returnFocusFromCollapse(e.currentTarget);setDetails(v=>!v)}} aria-expanded={details}>文件详情 {details?"▴":"›"}</button>{details&&<div data-collapse-panel className="grp p-3 break-all"><p className="text-sm">{file.name}</p><p className="wx3-meta">{file.url?"已登记附件地址，是否可访问以打开结果为准":"未登记附件地址，暂不能下载"}</p><button type="button" className="min-h-[44px] text-sm" onClick={async()=>{try{await navigator.clipboard.writeText(file.name);setFeedback("已复制文件名")}catch{setFeedback("复制失败，请手动选择文件名")}}}>复制文件名</button>{feedback&&<p role="status" className="wx3-meta">{feedback}</p>}</div>}</div>;
}

// Long-press message actions （照截图）: reaction bar + 回复/复制/选择文本.
// Reactions persist server-side (message_key -> emoji); the reply target
// depends on the surface — a room quotes into its own composer, every
// other surface quotes into the chief composer. RoomView overrides
// onReply through this same context.
type MsgActions = {
  reactions: Record<string, string>;
  toggleReaction: (key: string, emoji: string) => void;
  onReply: ((who: string, text: string) => void) | null;
};
const MsgActionsContext = createContext<MsgActions>({
  reactions: {},
  toggleReaction: () => {},
  onReply: null,
});
const REACTION_BAR = ["❤️", "👍", "👎", "‼️", "😂", "✅"];
const REACTION_MORE = ["🔥", "👏", "🙏", "😮", "😢", "🎉", "💯", "👀"];
const msgHashKey = (who: string, text: string) => {
  let h = 5381;
  const src = `${who}\n${text}`;
  for (let i = 0; i < src.length; i++) h = ((h << 5) + h + src.charCodeAt(i)) | 0;
  return `h:${(h >>> 0).toString(36)}:${text.length}`;
};

function LongPressMenu({
  text,
  who,
  mine,
  msgKey,
  onClose,
  onFavorite,
  anchor,
}: {
  anchor: { x: number; y: number };
  text: string;
  who: string;
  mine: boolean;
  msgKey: string;
  onClose: () => void;
  onFavorite?: () => void;
}) {
  const { reactions, toggleReaction, onReply } = useContext(MsgActionsContext);
  const [more, setMore] = useState(false);
  const [copied, setCopied] = useState(false);
  const [copyError,setCopyError]=useState(false);
  const [selecting, setSelecting] = useState(false);
  const current = reactions[msgKey] ?? "";
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  // 菜单是 portal 条件渲染，关闭即卸载：焦点在菜单内时掉 body（真渲染13
  // 三档实测）。打开时记下原焦点，卸载时若焦点仍在菜单内（或已掉 body）
  // 还给原处（如输入框）；回复等动作已把焦点移走时不抢。
  const rootRef = useRef<HTMLDivElement>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    prevFocusRef.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    const root = rootRef.current;
    return () => {
      const prev = prevFocusRef.current;
      const ae = document.activeElement;
      if (
        root &&
        (ae === document.body || (ae instanceof Node && root.contains(ae)))
      ) {
        if (prev && prev !== document.body && prev.isConnected && !root.contains(prev)) {
          // 原焦点随后同批卸载时走兜底链（真渲染14）。
          focusWithUnmountFallback(prev, [root]);
        } else if (prev && prev !== document.body && !prev.isConnected) {
          // 原焦点已卸载：以菜单为锚还同作用域最近可聚焦/标题/主区。
          focusWithUnmountFallback(root, [root], { anchorGone: true });
        }
      }
    };
  }, []);
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); closeRef.current(); } };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, []);
  const copy = async (value = text) => {
    setCopyError(false);
    try {
      await navigator.clipboard.writeText(value);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = value;
      document.body.appendChild(ta);
      ta.select();
      let ok=false;try{ok=document.execCommand("copy");}catch{}finally{ta.remove();}
      if(!ok){setCopyError(true);return;}
    }
    setCopied(true);
    setTimeout(onClose, 650);
  };
  const reactBtn = (emoji: string) => (
    <button
      key={emoji}
      type="button"
      aria-label={current === emoji ? `取消反应 ${emoji}` : `反应 ${emoji}`}
      aria-pressed={current === emoji}
      onClick={() => {
        toggleReaction(msgKey, emoji);
        onClose();
      }}
      className={`grp-react-btn grid h-12 w-12 shrink-0 place-items-center rounded-full text-[26px] leading-none ${
        current === emoji ? "bg-[var(--hover)] ring-2 ring-[var(--text)]" : ""
      }`}
    >
      <span aria-hidden="true">{emoji}</span>
    </button>
  );
  const menuRow = (
    label: string,
    icon: string,
    run: () => void,
  ) => (
    <button
      type="button"
      aria-label={label}
      onClick={run}
      className="grp-menu-row flex min-h-[56px] w-full items-center gap-4 px-5 py-3 text-left text-[17px] text-[var(--text)] hover:bg-[var(--surface-alt)]"
    >
      <Icon d={icon} size={22} />
      <span className="flex-1">{label}</span>
    </button>
  );
  return createPortal(
    <div
      ref={rootRef}
      className="wx-message-menu wx5-message-menu fixed inset-0 z-50"
      role="dialog"
      aria-modal="true"
      aria-label={`消息菜单：${who}的话`}
      onClick={onClose}
    >
      <div
        className="wx5-message-pop flex flex-col gap-2"
        style={{left: Math.max(8, Math.min(anchor.x - 152, window.innerWidth - 312)), top: selecting ? 12 : Math.max(8, Math.min(anchor.y + 12, window.innerHeight - (more ? 330 : 270)))}}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="obs-item flex max-w-full items-center gap-0.5 overflow-x-auto rounded-full bg-[var(--surface)] px-2 py-1.5 shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
          {REACTION_BAR.map(reactBtn)}
          <button
            type="button"
            aria-label={more ? "收起更多表情" : "更多表情"}
            aria-expanded={more}
            onClick={(e) => {
              if (more) returnFocusFromCollapse(e.currentTarget);
              setMore((v) => !v);
            }}
            className={`grid h-12 w-12 shrink-0 place-items-center rounded-full ${
              more ? "bg-[var(--hover)] text-[var(--text)]" : "text-[var(--dim)]"
            }`}
          >
            <Icon d={ICON.smile} size={26} />
          </button>
        </div>
        {more && (
          <div data-collapse-panel className="obs-item flex max-w-full items-center gap-0.5 overflow-x-auto rounded-full bg-[var(--surface)] px-2 py-1.5 shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
            {REACTION_MORE.map(reactBtn)}
          </div>
        )}
        {selecting && <div
          className={`max-h-[34dvh] w-full overflow-y-auto rounded-[24px] px-4 py-3 text-[16px] leading-[1.55] shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)] ${
            mine
              ? "bg-[var(--bubble-me)] text-white"
              : "bg-[var(--surface)] text-[var(--text)]"
          } ${selecting ? "select-text" : "select-none"}`}
        >
          {selecting ? (
            <p className="whitespace-pre-wrap break-words">{text}</p>
          ) : (
            <p className="line-clamp-6 whitespace-pre-wrap break-words">{text}</p>
          )}
        </div>}
        {selecting ? (
          <div className="obs-item w-full overflow-hidden rounded-[24px] bg-[var(--surface)] shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
            <p className="px-5 pb-1 pt-4 text-[14px] leading-5 text-[var(--dim)]">
              在上面的文字上长按，选好要复制的那段。
            </p>
            {menuRow("复制选中文字", ICON.copy, ()=>{const selected=window.getSelection()?.toString();if(selected)void copy(selected);else setCopyError(true);})}
            {menuRow("复制全部", ICON.copy, ()=>void copy())}
            {menuRow("完成", ICON.check, onClose)}
          </div>
        ) : (
          <div className="obs-item wx5-menu-actions w-full overflow-hidden rounded-[24px] bg-[var(--surface)] py-1.5 shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
            {onReply &&
              menuRow("回复", ICON.reply, () => {
                onReply(who, text);
                onClose();
              })}
            {menuRow(copied ? "已复制" : "复制", ICON.copy, ()=>void copy())}
            {menuRow("选择文本", ICON.list, () => setSelecting(true))}
            {onFavorite &&
              menuRow("收藏为模板", ICON.template, () => {
                onFavorite();
                onClose();
              })}
          </div>
        )}
        {copyError && <p role="alert" className="wx5-copy-error">复制未完成，请选择文字后重试。</p>}
      </div>
    </div>, document.body
  );
}

// The bubble itself: text (long ones fold) plus any file cards lifted
// out of it, all aligned to the sender's side. Long-press (or right
// click) opens the reaction + reply/copy/select menu; a chosen
// reaction stays pinned to the bubble's lower corner, tap to cancel.
function ChatBubble({
  text,
  mine,
  streamOnMount = false,
  msgKey,
  who = "",
  onFavorite,
}: {
  text: string;
  mine: boolean;
  streamOnMount?: boolean;
  msgKey?: string;
  who?: string;
  onFavorite?: () => void;
}) {
  const { rest, files } = useMemo(() => extractFiles(text), [text]);
  const { reactions, toggleReaction } = useContext(MsgActionsContext);
  const [menuOpen, setMenuOpen] = useState(false);
  const [pressing, setPressing] = useState(false);
  const [menuAnchor, setMenuAnchor] = useState({x: 160, y: 200});
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const startXY = useRef<{ x: number; y: number } | null>(null);
  const openedAt = useRef(0);
  const key = msgKey ?? msgHashKey(who, text);
  // 长篇 AI 汇报走 GPT 式自然正文（全宽、无窄白卡）；短消息保留气泡。
  const prose = !mine && rest.length > 360;
  const reaction = reactions[key] ?? "";
  const clearTimer = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    setPressing(false);
  };
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  const openMenu = () => {
    setPressing(false);
    try { navigator.vibrate?.(10); } catch { /* 无震动硬件时静默 */ }
    setMenuAnchor(startXY.current ?? {x: window.innerWidth / 2, y: window.innerHeight / 3});
    openedAt.current = Date.now();
    setMenuOpen(true);
  };
  return (
    <div className={`flex w-full min-w-0 flex-col gap-1.5 ${mine ? "items-end" : "items-start"}`}>
      {rest && (
        <div className="relative max-w-full">
          <div
            className={`chat-bubble grp-bubble ${pressing ? "grp-pressing" : ""} ${menuOpen ? "grp-menu-open" : ""} ${prose ? "chat-prose" : mine ? "chat-bubble-me" : "chat-bubble-other"} max-w-full rounded-[20px] px-4 py-3 text-left ${prose ? "select-text" : "select-none [-webkit-touch-callout:none]"} ${
              mine
                ? "bg-[var(--bubble-me)] text-[var(--on-bubble-me)]"
                : "bg-[var(--bubble-other)] text-[var(--text)]"
            } ${reaction ? "mb-3" : ""}`}
            onPointerDown={(e) => {
              if (e.button !== 0 || (e.target as HTMLElement).closest("button,a,input,textarea")) return;
              startXY.current = { x: e.clientX, y: e.clientY };
              clearTimer();
              setPressing(true);
              timer.current = setTimeout(openMenu, 450);
            }}
            onPointerMove={(e) => {
              const s = startXY.current;
              if (s && Math.hypot(e.clientX - s.x, e.clientY - s.y) > 10) clearTimer();
            }}
            onPointerUp={clearTimer}
            onPointerCancel={clearTimer}
            onPointerLeave={clearTimer}
            onContextMenu={(e) => {
              e.preventDefault();
              startXY.current = {x:e.clientX,y:e.clientY};
              clearTimer();
              openMenu();
            }}
            onClickCapture={(e) => {
              // The click that ends a long-press must not also expand
              // the folded text underneath the menu.
              if (Date.now() - openedAt.current < 600) {
                e.preventDefault();
                e.stopPropagation();
              }
            }}
          >
            <ExpandableText
              text={rest}
              limit={prose ? 1600 : 360}
              tone={mine ? "me" : "other"}
              streamOnMount={streamOnMount}
            />
          </div>
          {reaction && (
            <button
              type="button"
              aria-label={`取消反应 ${reaction}`}
              onClick={() => toggleReaction(key, reaction)}
              className={`grp-reaction-pin absolute -bottom-3 grid h-8 min-w-8 place-items-center rounded-full border border-[var(--border)] bg-[var(--surface)] px-1.5 text-[15px] leading-none shadow-[0_4px_14px_rgba(0,0,0,0.14)] ${
                mine ? "right-2" : "left-2"
              }`}
            >
              <span aria-hidden="true">{reaction}</span>
            </button>
          )}
        </div>
      )}
      {files.map((f) => (
        <FileCard key={f.name} file={f} />
      ))}
      {menuOpen && (
        <LongPressMenu
          anchor={menuAnchor}
          text={text}
          who={who || (mine ? "我" : "对方")}
          mine={mine}
          msgKey={key}
          onClose={() => setMenuOpen(false)}
          onFavorite={onFavorite}
        />
      )}
    </div>
  );
}

function ChatTimeDivider({ value }: { value: string }) {
  const label = chatTimeLabel(value);
  if (!label) return null;
  return (
    <p aria-hidden="true" className="py-3 text-center text-[12px] leading-4 tabular-nums text-[var(--chat-meta)]">
      {label}
    </p>
  );
}

function CapBar({ shown, total, label }: { shown: number; total: number; label: string }) {
  const pct = total > 0 ? Math.min(100, Math.round((shown / total) * 100)) : 0;
  return (
    <div className="flex items-center gap-2.5">
      <span className="text-[22px] font-semibold leading-none tabular-nums text-[var(--text)]">
        {shown}
      </span>
      <span className="text-sm text-[var(--faint)]">/ {total} {label}</span>
      <span
        className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"
        role="img"
        aria-label={`已显示 ${shown}，共 ${total} ${label}`}
      >
        <span className="bar-fill block h-full bg-[var(--accent)]" style={{ width: `${pct}%` }} />
      </span>
    </div>
  );
}

function Plaque({ value, label, danger }: { value: string; label: string; danger?: boolean }) {
  return (
    <div className="rounded-[18px] border border-[var(--border)] bg-[var(--surface)] px-4 py-3.5">
      <p
        className="plaque-num font-bold leading-none tabular-nums"
        style={{ color: danger ? "var(--red)" : "var(--text)" }}
      >
        {value}
      </p>
      <p className="mt-1.5 text-[13px] text-[var(--dim)]">{label}</p>
    </div>
  );
}

// ---------- conversation rows ----------

function ActivityRow({
  label,
  time,
  text,
}: {
  label: ReactNode;
  time: string;
  text: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="obs-item">
      <button
        type="button"
        aria-expanded={open}
        onClick={(e) => {
          if (open) returnFocusFromCollapse(e.currentTarget);
          setOpen((v) => !v);
        }}
        className="flex min-h-[48px] w-full min-w-0 items-center gap-2 rounded-lg px-2 py-2 text-left text-[15px] leading-6 text-[var(--dim)] hover:bg-[var(--surface-alt)]"
      >
        <span aria-hidden="true" className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--faint)]" />
        <span className="min-w-0 flex-1 truncate">{label}</span>
        <span className="shrink-0 tabular-nums text-[var(--faint)]">{clockText(time)}</span>
        <span aria-hidden="true" className={`chevron shrink-0 ${open ? "open" : ""}`}>▾</span>
      </button>
      <div className={`obs-collapse ${open ? "open" : ""}`} inert={!open} aria-hidden={!open}>
        <div>
          <div className="px-2 pb-3 pl-6">
            <ExpandableText text={text} />
          </div>
        </div>
      </div>
    </div>
  );
}

function MessageRow({
  m,
  onBot,
  continued = false,
  runEnd = true,
  conversationView = false,
}: {
  m: Message;
  onBot: (name: string) => void;
  // Same sender as the message above: no repeated avatar/name, tight
  // 6px spacing; a new sender gets 18px of air. runEnd carries the
  // quiet meta line (kind / who it was for / time) under the bubble.
  continued?: boolean;
  runEnd?: boolean;
  conversationView?: boolean;
}) {
  const { displayName } = usePrefsCtx();
  if (ACTIVITY_KINDS.has(m.kind)) {
    return (
      <ActivityRow
        time={m.time}
        text={m.text}
        label={
          <>
            <span className="font-medium text-[var(--text)]">
              {displayName(m.from)}
            </span>{" "}
            {m.to ? <span className="text-[var(--faint)]"> 对 </span> : null}
            {m.to ? <span className="font-medium text-[var(--text)]">{displayName(m.to)}</span> : null}
            <span className="text-[var(--faint)]">：</span>
            {cleanRecordText(m.text).slice(0, 40)}
          </>
        }
      />
    );
  }
  const mine = m.from === "我";
  // AI 之间互发的话不当聊天气泡：缩成一行旁白「谁 对 谁：一句话」，点开看原文。
  if (!conversationView && !mine && m.to && m.to !== "我") {
    const body = cleanRecordText(m.text);
    const first = (body.split(/(?<=[。！？!?\n])/)[0] ?? body).trim();
    const gist = first.length > 36 ? `${first.slice(0, 36)}…` : first;
    const full = [body, m.causedBy ? `因：${m.causedBy}` : "", m.evidence ? `证据：${m.evidence}` : ""]
      .filter(Boolean)
      .join("\n");
    return (
      <ActivityRow
        time={m.time}
        text={full}
        label={
          <>
            <span className="font-medium text-[var(--text)]">{displayName(m.from)}</span>
            <span className="text-[var(--faint)]"> 对 </span>
            <span className="font-medium text-[var(--text)]">{displayName(m.to)}</span>
            <span className="text-[var(--faint)]">：</span>
            {gist}
          </>
        }
      />
    );
  }
  const meta = (
    <p className={`mt-1 flex flex-wrap items-center gap-x-1.5 px-1 text-[12px] leading-4 text-[var(--chat-meta)] ${mine ? "justify-end" : ""}`}>
      <span className="tabular-nums">{clockText(m.time)}</span>
    </p>
  );
  if (mine) {
    return (
      <div className={`obs-item flex flex-col items-end ${continued ? "mt-1.5" : "mt-[18px]"}`}>
        <div className="max-w-[78%] sm:max-w-[68%]">
          <ChatBubble text={cleanRecordText(m.text)} mine msgKey={`rec:${m.id}`} who="我" />
        </div>
        {runEnd && meta}
      </div>
    );
  }
  return (
    <div className={`obs-item flex items-start gap-2.5 ${continued ? "mt-1.5" : "mt-[18px]"}`}>
      {continued ? (
        <span aria-hidden="true" className="w-9 shrink-0" />
      ) : (
        <button
          type="button"
          aria-label={`打开 ${displayName(m.from)} 的对话`}
          onClick={() => onBot(m.from)}
          className="grp-avatar-btn grid min-h-[44px] min-w-[44px] shrink-0 place-items-start justify-items-start"
        >
          <Avatar name={m.from} chief={isChief(m.from, m.fn)} size={36} />
        </button>
      )}
      <div className="min-w-0 max-w-[78%] sm:max-w-[68%]">
        {!continued && (
          <p className="mb-1 px-1 text-[13px] font-medium leading-4 text-[var(--dim)]">
            <button type="button" onClick={() => onBot(m.from)} className="grp-name-btn min-h-0 hover:underline">
              {displayName(m.from)}
            </button>
          </p>
        )}
        {conversationView && m.to && m.to !== "我" && <p className="wx3-message-to">发给 {displayName(m.to)}</p>}
        <ChatBubble text={cleanRecordText(m.text)} mine={false} msgKey={`rec:${m.id}`} who={displayName(m.from)} />
        {(m.causedBy || m.evidence) && (
          <div className="mt-2 space-y-1 border-l-2 border-[var(--chat-line)] pl-3 text-[13px] leading-5 text-[var(--dim)]">
            {m.causedBy && (
              <p className="break-words">
                <span className="text-[var(--faint)]">因 </span>
                {m.causedBy}
              </p>
            )}
            {m.evidence && (
              <p className="break-words">
                <span className="text-[var(--faint)]">证据 </span>
                {m.evidence}
              </p>
            )}
          </div>
        )}
        {runEnd && meta}
      </div>
    </div>
  );
}

function LoadEarlier({shown,total,label,onMore,loading=false,error=false,onRetry,limitReached=false}: {shown:number;total:number;label:string;onMore:()=>void;loading?:boolean;error?:boolean;onRetry?:()=>void;limitReached?:boolean}) {
  if(total<=shown&&!error)return null;
  return <div className="flex items-center gap-2 py-2" aria-busy={loading}><span className="h-px flex-1 bg-[var(--border)]"/><button type="button" disabled={loading||limitReached&&!error} onClick={error&&onRetry?onRetry:onMore} className="min-h-[44px] text-sm text-[var(--dim)] disabled:opacity-60">{loading?"读取历史中…":error?"读取失败 · 重试":limitReached?"已达到当前查询上限":"看更早的"} · {shown} / {total} {label}</button><span className="h-px flex-1 bg-[var(--border)]"/></div>;
}
// ---------- console ↔ chief thread （传话） ----------
// The user talks to the chief (the scheduling lead); the chief answers
// here or delegates to a workstation and reports back. Status is real:
// pending = stored, delivered = chief woken, replied = chief wrote back,
// failed = reason shown, resend available. No fake replies.

// Replies already on screen this session don't re-stream on re-render;
// a reply that lands while watching streams in like a chat answer.
const seenReplyIds = new Set<string>();

function InboxThread({
  messages,
  chiefName,
  onResend,
  resendingId,
  emptyText,
}: {
  messages: InboxMessage[];
  chiefName: string;
  onResend: (id: string) => void;
  resendingId: string;
  emptyText?: string;
}) {
  const { displayName } = usePrefsCtx();
  useEffect(() => {
    for (const m of messages) if (m.reply) seenReplyIds.add(m.id);
  }, [messages]);
  if (messages.length === 0) {
    return emptyText ? (
      <div className="flex flex-col items-center px-6 pb-4 pt-10 text-center">
        <Avatar name={chiefName} chief size={64} />
        <p className="mt-3 text-[17px] font-semibold leading-6 text-[var(--text)]">
          {displayName(chiefName)}
        </p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">{emptyText}</p>
      </div>
    ) : null;
  }
  // Flatten to one bubble stream: her message, then his reply, each
  // with its own time. Status sits quietly under her bubble, the way
  // 已读 sits under the blue bubble in the reference.
  type Entry =
    | { kind: "me"; m: InboxMessage; at: string }
    | { kind: "chief"; m: InboxMessage; at: string };
  const entries: Entry[] = [];
  for (const m of messages) {
    entries.push({ kind: "me", m, at: m.createdAt });
    if (m.reply) entries.push({ kind: "chief", m, at: m.repliedAt ?? m.createdAt });
  }
  return (
    <div>
      {entries.map((e, i) => {
        const prev = entries[i - 1];
        const next = entries[i + 1];
        const continued = Boolean(prev && prev.kind === e.kind);
        const runEnd = !next || next.kind !== e.kind;
        const divider = showTimeDivider(prev?.at ?? "", e.at);
        if (e.kind === "chief") {
          return (
            <div key={`${e.m.id}-reply`}>
              {divider && <ChatTimeDivider value={e.at} />}
              <div className={`obs-item flex flex-col items-start ${continued ? "mt-1.5" : divider ? "" : "mt-[18px]"}`}>
                <div className="max-w-[78%] sm:max-w-[68%]">
                  <ChatBubble
                    msgKey={`inbox:${e.m.id}:reply`}
                    who={displayName(chiefName)}
                    text={e.m.reply}
                    mine={false}
                    streamOnMount={Boolean(
                      e.m.repliedAt &&
                        !seenReplyIds.has(e.m.id) &&
                        Date.now() - (parseTime(e.m.repliedAt) ?? 0) < 5 * 60 * 1000,
                    )}
                  />
                </div>
              </div>
            </div>
          );
        }
        const m = e.m;
        return (
          <div key={m.id}>
            {divider && <ChatTimeDivider value={e.at} />}
            <div className={`obs-item flex flex-col items-end ${continued ? "mt-1.5" : divider ? "" : "mt-[18px]"}`}>
              {m.contextName && (
                <p className="mb-1 px-1 text-[12px] leading-4 text-[var(--chat-meta)]">
                  关于{displayName(m.contextName)}
                  {m.contextFn ? `（做${fnLabel(m.contextFn)}这块）` : ""}
                </p>
              )}
              <div className="max-w-[78%] sm:max-w-[68%]">
                <ChatBubble text={m.text} mine msgKey={`inbox:${m.id}`} who="我" />
              </div>
              {(runEnd || m.status === "failed") && (
                <p className="mt-1 flex flex-wrap items-center justify-end gap-x-2 px-1 text-[12px] leading-4 text-[var(--chat-meta)]">
                  {m.status === "failed" ? (
                    <>
                      <span className="font-medium text-[var(--red)]">{m.error || "没发出去"}</span>
                      <button
                        type="button"
                        disabled={resendingId === m.id}
                        onClick={() => onResend(m.id)}
                        className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                      >
                        {resendingId === m.id ? "重发中…" : "重发"}
                      </button>
                    </>
                  ) : (
                    <>
                      <span>
                        {m.status === "replied"
                          ? "已读"
                          : m.status === "delivered"
                            ? "已送到总指挥，等回复"
                            : "送到未确认（Not confirmed）"}
                      </span>
                      {m.status !== "replied" && waitedLong(m.updatedAt) && (
                        <button
                          type="button"
                          aria-label="催一下总指挥回复这条"
                          disabled={resendingId === m.id}
                          onClick={() => onResend(m.id)}
                          className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                        >
                          {resendingId === m.id ? "催中…" : "催一下"}
                        </button>
                      )}
                    </>
                  )}
                </p>
              )}
            </div>
          </div>
        );
      })}
      {(() => {
        const last = messages[messages.length - 1];
        if (!last || (last.status !== "pending" && last.status !== "delivered"))
          return null;
        return (
          <div className="obs-item mt-[18px] flex" role="status" aria-label="等总指挥回复中">
            <p className="flex items-center gap-2 rounded-[20px] bg-[var(--bubble-other)] px-3.5 py-2.5 text-[14px] leading-6 text-[var(--dim)]">
              <span aria-hidden="true" className="live-dot h-2 w-2 rounded-full bg-[var(--green)]" />
              {last.status === "delivered"
                ? "总指挥已收到，正在处理，回复会直接出现在这里…"
                : "正在送到总指挥…"}
            </p>
          </div>
        );
      })()}
    </div>
  );
}

// ---------- group chat ----------

function GroupChat({
  queryText,
  kind,
  onResetFilters,
  auto,
  chiefName,
  onBot,
  onKinds,
  onResend,
  resendingId,
  scrollRef,
}: {
  queryText: string;
  kind: string;
  onResetFilters: () => void;
  auto: boolean;
  chiefName: string;
  onBot: (name: string) => void;
  onKinds: (kinds: { name: string; count: number }[], total: number, source: string) => void;
  onResend: (id: string) => void;
  resendingId: string;
  scrollRef: React.RefObject<HTMLDivElement | null>;
}) {
  const [limit, setLimit] = useState(60);
  // 微信式记录（2026-12-15 绽令）：顶部「查找聊天记录」入口，点开是
  // 搜索框+搜索指定内容分类，结果微信式行，点行跳回上下文高亮。
  const [searchOpen, setSearchOpen] = useState(false);
  const [focusId, setFocusId] = useState("");
  const pendingRecordJump = useRef("");
  const { displayName } = usePrefsCtx();
  const searchQ = useQuery({
    queryKey: ["messages", "record-search"],
    queryFn: () => api.getMessages({ offset: 0, limit: 200, query: "", kind: "", agent: "" }),
    enabled: searchOpen,
    refetchInterval: false,
  });
  const deferred = useDeferredValue(queryText);
  const q = useQuery({
    queryKey: ["messages", "group", deferred, kind, limit],
    placeholderData: (previous, query) => query && JSON.stringify(query.queryKey.slice(0,-1))===JSON.stringify(["messages", "group", deferred, kind, limit].slice(0,-1)) ? previous : undefined,
    queryFn: () =>
      api.getMessages({ offset: 0, limit, query: deferred, kind, agent: "" }),
    refetchInterval: auto ? 8000 : false,
    refetchIntervalInBackground: false,
  });
  const lastGroupData=useRef<{key:string;data:typeof q.data}|null>(null); const groupKey=JSON.stringify([deferred,kind]);
  if(q.data)lastGroupData.current={key:groupKey,data:q.data};
  const data=q.data??(lastGroupData.current?.key===groupKey?lastGroupData.current.data:undefined);
  useEffect(() => {
    if (data) onKinds(data.kinds, data.total, data.source);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data?.total, data?.source]);
  const messages = useMemo(
    () => [...(data?.messages ?? [])].reverse(),
    [data?.messages],
  );
  const inboxQ = useQuery({
    queryKey: ["inbox"],
    queryFn: () => api.getInbox({ limit: 100 }),
    refetchInterval: auto ? 5000 : false,
    refetchIntervalInBackground: false,
  });
  const inboxMessages = inboxQ.data?.messages ?? [];
  const showInbox = !deferred && !kind && inboxMessages.length > 0;
  useStickToBottom(
    scrollRef,
    messages.length + (showInbox ? inboxMessages.length : 0),
    `group-${kind}-${deferred}`,
  );

  useEffect(()=>{const id=pendingRecordJump.current;if(!id)return;const el=scrollRef.current?.querySelector(`[data-record-id="${CSS.escape(id)}"]`);if(el){pendingRecordJump.current="";el.scrollIntoView({block:"center",behavior:"auto"});}},[focusId,messages,searchOpen]);
  if (q.isPending && !data && !searchOpen) return <p className="py-16 text-center text-sm text-[var(--dim)]">读取群聊…</p>;

  const pickRecord = (id: string) => {
    setSearchOpen(false);
    pendingRecordJump.current=id;
    setFocusId(id);
    onResetFilters();
    if (!messages.some(m=>m.id===id)) setLimit(200);
  };
  return (
    <div>
      <div className="flex items-center justify-between gap-2 pb-2 pt-1">
        <p className="text-[13px] text-[var(--dim)]">大家的往来记录</p>
        <button
          type="button"
          aria-expanded={searchOpen}
          onClick={(e) => {
            if (searchOpen) returnFocusFromCollapse(e.currentTarget);
            setSearchOpen((v) => !v);
          }}
          className="wx3-text-button shrink-0"
        >
          {searchOpen ? "收起查找" : "查找聊天记录"}
        </button>
      </div>
      {searchOpen && (
        <section data-collapse-panel aria-label="查找聊天记录" className="mb-3 rounded-[20px] bg-[var(--surface)] p-3 ring-1 ring-[var(--border)]">
          {searchQ.isPending ? (
            <p className="py-6 text-center text-sm text-[var(--dim)]">读取记录…</p>
          ) : (
            <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><RecordSearch
              items={[...(searchQ.data?.messages ?? [])]
                .sort((a: Message, b: Message) => String(b.time).localeCompare(String(a.time)))
                .map((m: Message) => ({ id: m.id, from: m.from, to: m.to, time: m.time, kind: m.kind, text: m.text }))}
              kinds={searchQ.data?.kinds ?? data?.kinds ?? []}
              onPick={pickRecord}
              renderAvatar={(name) => <Avatar name={name} size={44} />}
              displayName={displayName}
              cleanText={cleanRecordText}
              kindLabel={kindLabel}
            /></Suspense></ChunkBoundary>
          )}
          <p className="px-1 pt-2 text-[12px] leading-5 text-[var(--faint)]">
            先搜最近 200 条；更早的用下面的类型筛选翻。
          </p>
        </section>
      )}
      {!searchOpen && !messages.length && !showInbox && <p className="py-12 text-center text-sm text-[var(--dim)]">{q.isError ? "记录读取失败，请刷新重试。" : deferred || kind ? "没有符合的消息，换个词试试。" : "还没有通信记录。"}</p>}
      {data && messages.length > 0 && (
        <>
          <LoadEarlier
            shown={messages.length} loading={q.isFetching} error={q.isError} onRetry={()=>void q.refetch()} limitReached={limit>=200}
            total={data.matched}
            label="条"
            onMore={() => {
              keepScrollAnchor(scrollRef);
              setLimit((v) => Math.min(200, v + 60));
            }}
          />
          {messages.map((m, i) => {
            const prev = messages[i - 1];
            const next = messages[i + 1];
            const continued = Boolean(
              prev &&
                prev.from === m.from &&
                !ACTIVITY_KINDS.has(m.kind) &&
                !ACTIVITY_KINDS.has(prev.kind),
            );
            const runEnd = !next || next.from !== m.from || ACTIVITY_KINDS.has(next.kind);
            return (
              <div
                key={m.id}
                data-record-id={m.id}
                className={focusId === m.id ? "rounded-[20px] ring-2 ring-[var(--accent)]" : ""}
              >
                {showTimeDivider(prev?.time ?? "", m.time) && <ChatTimeDivider value={m.time} />}
                <MessageRow m={m} onBot={onBot} continued={continued} runEnd={runEnd} conversationView />
              </div>
            );
          })}
        </>
      )}
      {showInbox && (
        <>
          <div className="mt-4 flex items-center gap-3" aria-hidden="true">
            <span className="h-px flex-1 bg-[var(--border)]" />
            <span className="text-[12px] font-medium text-[var(--chat-meta)]">与总指挥的传话</span>
            <span className="h-px flex-1 bg-[var(--border)]" />
          </div>
          <InboxThread
            messages={inboxMessages}
            chiefName={chiefName}
            onResend={onResend}
            resendingId={resendingId}
          />
        </>
      )}
    </div>
  );
}

// Keep the reading position when older messages prepend, and stick to the
// newest message while the reader is already at the bottom.
const anchorStore = new WeakMap<object, number>();
function keepScrollAnchor(ref: React.RefObject<HTMLDivElement | null>) {
  const el = ref.current;
  if (el) anchorStore.set(el, el.scrollHeight - el.scrollTop);
}
function useStickToBottom(
  ref: React.RefObject<HTMLDivElement | null>,
  count: number,
  viewKey: string,
) {
  const stick = useRef(true);
  const lastKey = useRef("");
  const lastCount = useRef(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onScroll = () => {
      stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 160;
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, [ref]);
  useEffect(() => {
    const el = ref.current;
    if (!el || count === 0) return;
    const anchor = anchorStore.get(el);
    if (anchor !== undefined) {
      anchorStore.delete(el);
      el.scrollTop = el.scrollHeight - anchor;
      lastCount.current = count;
      return;
    }
    const viewChanged = lastKey.current !== viewKey;
    if (viewChanged) {
      lastKey.current = viewKey;
      stick.current = true;
    }
    if (stick.current) {
      // First paint / view switch: land at the newest message at once.
      // New message while already at the bottom: glide, never jump.
      // Reading older messages (not sticking): never yank the reader.
      if (viewChanged || lastCount.current === 0 || prefersReducedMotion()) {
        el.scrollTop = el.scrollHeight;
      } else if (count !== lastCount.current) {
        el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
      }
    }
    lastCount.current = count;
  }, [ref, count, viewKey]);
}

// ---------- one bot's continuous conversation ----------

function BotChat({
  bot,
  sameModel,
  queryText,
  auto,
  chiefBot,
  tabRequest,
  onBot,
  onSingle,
  onProfile,
  onResend,
  resendingId,
  scrollRef,
}: {
  bot: Bot;
  sameModel: { index: number; total: number } | null;
  queryText: string;
  auto: boolean;
  chiefBot: boolean;
  tabRequest: { tab: "inbox" | "route" | "traffic"; nonce: number } | null;
  onBot: (name: string) => void;
  onSingle: (bot: Bot) => void;
  onProfile: (bot: Bot) => void;
  onResend: (id: string) => void;
  resendingId: string;
  scrollRef: React.RefObject<HTMLDivElement | null>;
}) {
  const { displayName, noteOf } = usePrefsCtx();
  // The chief's conversation opens on the 传话 thread — that's where the
  // user talks to the scheduling lead and reads replies.
  const [tab, setTab] = useState<"inbox" | "route" | "traffic">(
    chiefBot ? "inbox" : "route",
  );
  useEffect(() => {
    if (tabRequest && (tabRequest.tab !== "inbox" || chiefBot)) {
      setTab(tabRequest.tab);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tabRequest?.nonce]);
  const [limit, setLimit] = useState(60);
  const deferred = useDeferredValue(queryText);
  const route = useQuery({
    queryKey: ["agent-route", bot.name, deferred, limit],
    placeholderData: (previous, query) => query && JSON.stringify(query.queryKey.slice(0,-1))===JSON.stringify(["agent-route", bot.name, deferred, limit].slice(0,-1)) ? previous : undefined,
    queryFn: () => api.getAgentRoute({ name: bot.name, query: deferred, limit }),
    refetchInterval: auto ? 10000 : false,
    refetchIntervalInBackground: false,
    enabled: tab === "route",
  });
  const traffic = useQuery({
    queryKey: ["messages", "bot", bot.name, deferred, limit],
    placeholderData: (previous, query) => query && JSON.stringify(query.queryKey.slice(0,-1))===JSON.stringify(["messages", "bot", bot.name, deferred, limit].slice(0,-1)) ? previous : undefined,
    queryFn: () =>
      api.getMessages({ offset: 0, limit, query: deferred, kind: "", agent: bot.name }),
    refetchInterval: auto ? 10000 : false,
    refetchIntervalInBackground: false,
    enabled: tab === "traffic",
  });
  const routeLast=useRef<{key:string;data:typeof route.data}|null>(null), trafficLast=useRef<{key:string;data:typeof traffic.data}|null>(null);const historyKey=JSON.stringify([bot.name,deferred]);
  if(route.data)routeLast.current={key:historyKey,data:route.data}; if(traffic.data)trafficLast.current={key:historyKey,data:traffic.data};
  const routeData=route.data??(routeLast.current?.key===historyKey?routeLast.current.data:undefined),trafficData=traffic.data??(trafficLast.current?.key===historyKey?trafficLast.current.data:undefined);
  const nodes = routeData?.nodes ?? [];
  const trafficMsgs = useMemo(()=>[...(trafficData?.messages??[])].reverse(),[trafficData?.messages]);
  const inboxQ = useQuery({
    queryKey: ["inbox"],
    queryFn: () => api.getInbox({ limit: 100 }),
    refetchInterval: auto ? 5000 : false,
    refetchIntervalInBackground: false,
    enabled: chiefBot,
  });
  const inboxMessages = inboxQ.data?.messages ?? [];
  useStickToBottom(
    scrollRef,
    tab === "route"
      ? nodes.length
      : tab === "traffic"
        ? trafficMsgs.length
        : inboxMessages.length,
    `bot-${bot.name}-${tab}-${deferred}`,
  );

  // The chief's page IS the chat: bubbles full-screen, nothing else.
  // His records live one tap away behind 记录, not as tabs over the talk.
  if (chiefBot && tab === "inbox") {
    return (
      <div>
        <div className="flex justify-center pb-1 pt-1">
          <button
            type="button"
            aria-label="看总指挥说过的话和往来记录"
            onClick={() => setTab("route")}
            className="flex min-h-[44px] items-center rounded-full bg-[var(--bubble-other)] px-4 py-1.5 text-[13px] font-medium text-[var(--dim)]"
          >
            记录
          </button>
        </div>
        {inboxQ.isPending ? (
          <p className="py-16 text-center text-[15px] text-[var(--dim)]">正在打开…</p>
        ) : (
          <InboxThread
            messages={inboxMessages}
            chiefName={bot.name}
            onResend={onResend}
            resendingId={resendingId}
            emptyText="有事在下面打字发给他就行，他会回复，或者转给干活的人。"
          />
        )}
      </div>
    );
  }
  return (
    <div>
      {chiefBot ? (
        <div className="flex justify-center pb-2 pt-1">
          <button
            type="button"
            aria-label="回到跟总指挥的聊天"
            onClick={() => setTab("inbox")}
            className="flex min-h-[44px] items-center gap-1 rounded-full bg-[var(--bubble-me)] px-4 py-1.5 text-[13px] font-medium text-white"
          >
            <Icon d={ICON.back} size={14} />
            回到聊天
          </button>
        </div>
      ) : (
        <>
          <div className="flex items-center gap-3 pb-3 pt-1">
            <Avatar name={bot.name} running={bot.running} chief={isChief(bot.name, bot.fn)} size={52} />
            <div className="min-w-0 flex-1">
              <p className="truncate text-[17px] font-semibold leading-6 text-[var(--text)]">
                {displayName(bot.name)}
              </p>
              <p className="one-line text-[13px] leading-5 text-[var(--dim)]">
                {noteOf(bot.name) || `做${fnLabel(bot.fn)}这块`}
                {bot.running ? " · 正在干活" : bot.stale ? " · 可能卡住了" : ""}
                {bot.last ? ` · 最近 ${clockText(bot.last)}` : ""}
              </p>
              <p className="one-line hidden text-[12px] leading-4 text-[var(--faint)] md:block">
                {modelText(bot.model)} · {effortText(bot.effort)} · 共 {bot.count} 条记录
                {sameModel && sameModel.total > 1
                  ? ` · 同模型还有 ${sameModel.total - 1} 个人，各聊各的互不通`
                  : ""}
              </p>
            </div>
          </div>
          <div className="compact-profile-actions">
            <button
              type="button"
              aria-label={`跟${displayName(bot.name)}单聊派活`}
              onClick={() => onSingle(bot)}
              className="compact-profile-main"
            >
              <Icon d={ICON.chat} size={18} />
              发消息 / 派活
            </button>
            <button
              type="button"
              aria-label={`看${displayName(bot.name)}的档案`}
              onClick={() => onProfile(bot)}
              className="compact-action"
            >
              档案
            </button>
          </div>
        </>
      )}
      <div className="sticky top-0 z-10 -mt-1 bg-[var(--chat-bg)] py-2">
        <div className="compact-profile-tabs" role="tablist" aria-label="看他的哪部分">
          {(
            [
              ["route", "发言记录"],
              ["traffic", "协作记录"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              onClick={() => {
                setTab(id);
                setLimit(60);
              }}
              className={`flex min-h-[44px] flex-1 items-center justify-center whitespace-nowrap rounded-full px-3.5 py-2 text-[15px] font-medium sm:flex-none ${
                tab === id
                  ? "bg-[var(--surface)] text-[var(--text)] shadow-sm"
                  : "text-[var(--dim)]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {(bot.running || bot.stale) && bot.thinking && (
        <div className="mt-4 max-w-[78%] rounded-[20px] bg-[var(--bubble-other)] px-3.5 py-2.5 sm:max-w-[68%]">
          <p className="text-sm font-medium text-[var(--dim)]">
            {bot.running ? "正在想" : "最后记录的想法"}<span className="think-cursor">▍</span>
          </p>
          <div className="mt-1.5">
            <ExpandableText text={cleanRecordText(bot.thinking)} dim />
          </div>
        </div>
      )}

      {tab === "route" || tab === "inbox" ? (
        route.isPending && !routeData ? (
          <p className="py-16 text-center text-sm text-[var(--dim)]">读取对话…</p>
        ) : nodes.length === 0 ? (
          <p className="py-16 text-center text-sm text-[var(--dim)]">
            {deferred ? "没有找到这样的话。" : "他还没有留下记录。"}
          </p>
        ) : (
          <div>
            <LoadEarlier
              shown={nodes.length} loading={route.isFetching} error={route.isError} onRetry={()=>void route.refetch()} limitReached={limit>=1000}
              total={routeData?.matched ?? nodes.length}
              label="条"
              onMore={() => {
                keepScrollAnchor(scrollRef);
                setLimit((v) => Math.min(1000, v + 120));
              }}
            />
            {nodes.map((n, i) => {
              if (ACTIVITY_KINDS.has(n.kind)) {
                return (
                  <ActivityRow
                    key={`${n.time}-${i}`}
                    time={n.time}
                    text={n.text}
                    label={
                      <>
                        {kindLabel(n.kind)}
                        {n.to ? ` → ${displayName(n.to)}` : ""} · {cleanRecordText(n.text).slice(0, 60)}
                      </>
                    }
                  />
                );
              }
              const prev = nodes[i - 1];
              const next = nodes[i + 1];
              const continued = Boolean(prev && !ACTIVITY_KINDS.has(prev.kind));
              const runEnd = !next || ACTIVITY_KINDS.has(next.kind);
              return (
                <div key={`${n.time}-${i}`}>
                  {showTimeDivider(prev?.time ?? "", n.time) && <ChatTimeDivider value={n.time} />}
                  <div className={`obs-item flex flex-col items-start ${continued ? "mt-1.5" : "mt-[18px]"}`}>
                    <div className="max-w-[78%] sm:max-w-[68%]">
                      <ChatBubble text={cleanRecordText(n.text)} mine={false} msgKey={`route:${bot.name}:${n.time}`} who={displayName(bot.name)} />
                    </div>
                    {(n.causedBy || n.evidence) && (
                      <div className="mt-2 max-w-[78%] space-y-1 border-l-2 border-[var(--chat-line)] pl-3 text-[13px] leading-5 text-[var(--dim)]">
                        {n.causedBy && (
                          <p className="break-words">
                            <span className="text-[var(--faint)]">因 </span>
                            {n.causedBy}
                          </p>
                        )}
                        {n.evidence && (
                          <p className="break-words">
                            <span className="text-[var(--faint)]">证据 </span>
                            {n.evidence}
                          </p>
                        )}
                      </div>
                    )}
                    {runEnd && (
                      <p className="mt-1 flex flex-wrap items-center gap-x-1.5 px-1 text-[12px] leading-4 text-[var(--chat-meta)]">
                        <span>{kindLabel(n.kind)}</span>
                        {n.to && (
                          <button type="button" onClick={() => onBot(n.to)} className="min-h-0 hover:underline">
                            说给{displayName(n.to)}
                          </button>
                        )}
                        <span className="tabular-nums">{clockText(n.time)}</span>
                      </p>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )
      ) : traffic.isPending && !trafficData ? (
        <p className="py-16 text-center text-[15px] text-[var(--dim)]">正在打开…</p>
      ) : trafficMsgs.length === 0 ? (
        <p className="py-16 text-center text-sm text-[var(--dim)]">没有他跟别人的往来记录。</p>
      ) : (
        <div>
          <LoadEarlier
            shown={trafficMsgs.length} loading={traffic.isFetching} error={traffic.isError} onRetry={()=>void traffic.refetch()} limitReached={limit>=200}
            total={trafficData?.matched ?? trafficMsgs.length}
            label="条"
            onMore={() => {
              keepScrollAnchor(scrollRef);
              setLimit((v) => Math.min(200, v + 60));
            }}
          />
          {trafficMsgs.map((m, i) => {
            const prev = trafficMsgs[i - 1];
            const next = trafficMsgs[i + 1];
            const continued = Boolean(
              prev && prev.from === m.from && !ACTIVITY_KINDS.has(m.kind) && !ACTIVITY_KINDS.has(prev.kind),
            );
            const runEnd = !next || next.from !== m.from || ACTIVITY_KINDS.has(next.kind);
            return (
              <div key={m.id}>
                {showTimeDivider(prev?.time ?? "", m.time) && <ChatTimeDivider value={m.time} />}
                <MessageRow m={m} onBot={onBot} continued={continued} runEnd={runEnd} />
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ---------- quiet panels: tasks / disputes / replay / budget ----------

// Orca-style task board: state-machine status + last real activity per
// task, decision gates pinned on top, parallel tasks compared side by
// side, and per-task branch / worktree / filesModified / diff. Fields the
// data source has not provided read 数据源未接 — never invented.
function TaskFields({ t, now }: { t: Task; now: number }) {
  const [selected,setSelected]=useState("");
  const rows: { label: string; value: string; mono?: boolean }[] = [
    { label: "现在怎样", value: plainTaskSentence(t, now) },
    {
      label: "最后动静",
      value: t.lastActivityAt
        ? `${clockText(t.lastActivityAt)} · ${activityText(t, now)}`
        : "无活动记录",
    },
    { label: "分支", value: t.branch || "暂无", mono: !!t.branch },
    { label: "单独的工作间", value: t.worktree || "暂无", mono: !!t.worktree },
    {
      label: "改过的文件",
      value:
        t.filesModified.length > 0
          ? `${t.filesModified.length} 个文件`
          : "暂无",
    },
    { label: "改动大概", value: t.diffSummary || "暂无" },
    { label: "预览", value: t.previewUrl || "暂无", mono: !!t.previewUrl },
  ];
  return (
    <div className="space-y-1.5">
      {rows.slice(0,2).map(r=><DetailLine key={r.label} label={r.label} value={r.value}/>)}
      <div className="grp p-3 space-y-2" aria-label="任务详情"><div className="flex justify-between"><b>详情</b><span className="wx3-meta">{rows.slice(2).filter(r=>r.value!=="暂无").length}/5 项有记录</span></div><div className="grid grid-cols-2 gap-2">{rows.slice(2).map(r=><button type="button" key={r.label} aria-pressed={selected===r.label} onClick={()=>setSelected(r.label)} className="min-h-[48px] border border-[var(--border)] rounded-lg p-2 text-left text-sm"><span style={{color:r.value==="暂无"?"var(--dim)":"var(--accent)"}}>{r.value==="暂无"?"○":"●"}</span> {r.label}</button>)}</div></div><BottomSheet open={!!selected} title={selected||"技术证据"} onClose={()=>setSelected("")}><div className="space-y-3"><p className="break-all">{rows.find(r=>r.label===selected)?.value}</p>{selected==="改过的文件"&&t.filesModified.map((f,i)=><CopyPathRow key={`${f}-${i}`} path={f}/>)}{rows.find(r=>r.label===selected)?.mono&&<CopyPathRow path={rows.find(r=>r.label===selected)!.value}/>}</div></BottomSheet>
      {taskStale(t, now) && (
        <p className="text-sm font-medium text-[var(--amber)]">
          记着在做，但{t.lastActivityAt ? "最后动静已超过半小时" : "一直没有动静记录"}
          ，可能卡住，我没把它算成正在做。
        </p>
      )}
      {t.statusNote && (
        <div>
          <p className="text-[15px] font-medium text-[var(--text)]">备注</p>
          <ExpandableText text={t.statusNote} />
        </div>
      )}
    </div>
  );
}

// ---------- Orca composition (≥60%): worktree cards, pane tabs, ----------
// ---------- orchestration, decision gates ----------
// Layout language follows Orca (worktree sidebar + status dots, pane tabs
// for terminal/diff/browser, orchestration Run/Task/decision gates,
// pinned + waiting-on-you). On a phone the split panes become single-
// column tab switches. Fields Orca has not fed yet （分支/worktree/diff/
// 预览） read 数据源未接 — never invented. Retained own 35%: budget,
// thinking routes, two-way 传话， rice-yellow + white.

const waitingLabel = (t: Task, now: number): string =>
  taskStale(t, now)
    ? "可能卡住"
    : t.status === "待拍板"
      ? "等你拍板"
      : t.status === "VERIFYING"
        ? "等验收"
        : t.status === "停滞/待输入"
          ? "停住等补充"
          : STATUS_LABEL[t.status];

function OrcaSourceLine({ snap }: { snap: Snapshot }) {
  const now = useNow(60000);
  const readMs = parseTime(snap.orca.readAt);
  const age = readMs !== null ? now - readMs : null;
  const expired = age !== null && age > 30 * 60 * 1000;
  const live = snap.orca.connected && !expired && snap.orca.serverRunning === true;
  return (
    <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-[var(--dim)]">
      <span
        aria-hidden="true"
        className="h-2 w-2 shrink-0 rounded-full"
        style={{ background: live ? "var(--green)" : "var(--faint)" }}
      />
      <span className={expired ? "text-[var(--faint)]" : ""}>
        
        {!snap.orca.connected
          ? " · 分支、工作间、改动、预览暂无"
          : expired
            ? ` · 数据已过期（停在 ${clockText(snap.orca.readAt)}，${ageText(age ?? 0)}），暂未运行`
            : ` · Orca 已连接，里面有 ${snap.orca.tasks.length} 件活（聊天页能看）${age !== null ? ` · 数据 ${ageText(age)}` : ""}`}
      </span>
    </p>
  );
}

function TaskCard({
  snap,
  t,
  now,
  pinned,
  decided,
  onOpen,
  onPin,
}: {
  snap: Snapshot;
  t: Task;
  now: number;
  pinned: boolean;
  decided?: boolean;
  onOpen: (t: Task) => void;
  onPin: (t: Task) => void;
}) {
  const stale = taskStale(t, now);
  const waiting = (t.status === "待拍板" && !decided) || t.status === "VERIFYING" || stale;
  const lastMs = parseTime(t.lastActivityAt);
  void snap;
  return (
    <div className="obs-item flex items-stretch gap-1 rounded-[24px] bg-[var(--surface)] px-2">
      <button
        type="button"
        aria-label={`打开任务 ${plainTaskTitle(t)}`}
        onClick={() => onOpen(t)}
        className="flex min-h-[56px] min-w-0 flex-1 items-center gap-2.5 rounded-xl px-2 py-2 text-left hover:bg-[var(--surface-alt)]"
      >
        <StatusDot status={t.status} stale={stale} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[16px] font-semibold leading-6 text-[var(--text)]">
            {plainTaskTitle(t)}
          </span>
          <span className="block truncate text-sm leading-5 text-[var(--dim)]">
            {decided
              ? "你已经定了，等总指挥往下派。"
              : plainTaskSentence(t, now)}
          </span>
        </span>
        <span className="shrink-0 text-right">
          <span
            className={`block rounded-full px-2 py-0.5 text-xs font-medium ${
              waiting
                ? "bg-[var(--accent)] text-[var(--on-accent)]"
                : "bg-[var(--surface-alt)] text-[var(--dim)]"
            }`}
          >
            {decided ? "已定" : waitingLabel(t, now)}
          </span>
          {lastMs !== null && (
            <span className="mt-0.5 block text-xs tabular-nums text-[var(--faint)]">
              {ageText(now - lastMs)}
            </span>
          )}
        </span>
      </button>
      <button
        type="button"
        aria-label={pinned ? `取消置顶任务 ${plainTaskTitle(t)}` : `置顶任务 ${plainTaskTitle(t)}`}
        aria-pressed={pinned}
        onClick={() => onPin(t)}
        className={`grid w-11 shrink-0 place-items-center rounded-xl ${
          pinned ? "bg-[var(--accent)] text-[var(--on-accent)]" : "text-[var(--faint)] hover:bg-[var(--surface-alt)]"
        }`}
      >
        <Icon d={ICON.pin} size={17} />
      </button>
    </div>
  );
}

const PINNED_TASKS_KEY = "u05-pinned-tasks";
function usePinnedTasks(): [Set<string>, (t: Task) => void] {
  const [pinned, setPinned] = useState<Set<string>>(() => {
    try {
      const raw = localStorage.getItem(PINNED_TASKS_KEY);
      const list = raw ? (JSON.parse(raw) as unknown) : [];
      return new Set(Array.isArray(list) ? list.filter((x): x is string => typeof x === "string") : []);
    } catch {
      return new Set();
    }
  });
  const toggle = (t: Task) =>
    setPinned((cur) => {
      const next = new Set(cur);
      if (next.has(t.id)) next.delete(t.id);
      else next.add(t.id);
      try {
        localStorage.setItem(PINNED_TASKS_KEY, JSON.stringify([...next]));
      } catch {
        // storage unavailable: pin still holds for this session
      }
      return next;
    });
  return [pinned, toggle];
}

function TasksPage({
  snap,
  bots,
  chiefName,
  onOpenTask,
  onDecision,
}: {
  snap: Snapshot;
  bots: Bot[];
  chiefName: string;
  onOpenTask: (t: Task) => void;
  onDecision: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const [filter, setFilter] = useState<Status | "">("");
  const [query, setQuery] = useState("");
  const [showDone, setShowDone] = useState(false);
  // 已完成展开/收起是两颗不同位置的钮，互换卸载时焦点掉 body（真渲染13
  // 768/1280 实测）：动作前置标记，换钮后把焦点接到新钮。
  const doneBtnRef = useRef<HTMLButtonElement>(null);
  const doneFocusPendingRef = useRef(false);
  useLayoutEffect(() => {
    if (!doneFocusPendingRef.current) return;
    doneFocusPendingRef.current = false;
    // 新钮随后又卸载（数据刷新）时走兜底链（真渲染14）。
    if (doneBtnRef.current) focusWithUnmountFallback(doneBtnRef.current);
  }, [showDone]);
  const [pinned, togglePin] = usePinnedTasks();
  const counts = useMemo(() => {
    const c = new Map<Status, number>();
    for (const t of snap.tasks) c.set(t.status, (c.get(t.status) ?? 0) + 1);
    return c;
  }, [snap.tasks]);
  const done = counts.get("DONE") ?? 0;
  const { hidden: decidedHidden, decided } = useDecisionsCtx();
  const gates = waitingDecisionCount(snap, decidedHidden, decided, now);
  const running = snap.tasks.filter((t) => t.status === "RUNNING" && !taskStale(t, now)).length;
  const stuck =
    (counts.get("停滞/待输入") ?? 0) +
    (counts.get("BLOCKED") ?? 0) +
    (counts.get("FAILED") ?? 0) +
    snap.tasks.filter((t) => taskStale(t, now)).length;
  const q = query.trim().toLowerCase();
  const hasActiveFilter = filter !== "" || q !== "";
  const matches = (t: Task) =>
    (!filter ||
      (filter === "待拍板"
        ? t.status === "待拍板" && !decidedHidden.has(t.id)
        : t.status === filter)) &&
    (!q || `${t.id} ${t.title} ${t.owner} ${t.branch} ${t.worktree}`.toLowerCase().includes(q));
  const sortTasks = (list: Task[]) =>
    [...list].sort((a, b) => {
      const pa = pinned.has(a.id) ? 0 : 1;
      const pb = pinned.has(b.id) ? 0 : 1;
      if (pa !== pb) return pa - pb;
      const sa = BOARD_ORDER.indexOf(a.status);
      const sb = BOARD_ORDER.indexOf(b.status);
      if (sa !== sb) return sa - sb;
      return (parseTime(b.lastActivityAt) ?? 0) - (parseTime(a.lastActivityAt) ?? 0);
    });
  const pinnedList = sortTasks(snap.tasks.filter((t) => pinned.has(t.id) && matches(t)));
  const rest = sortTasks(snap.tasks.filter((t) => !pinned.has(t.id) && matches(t)));
  const activeList = rest.filter((t) => t.status !== "DONE");
  const doneList = rest.filter((t) => t.status === "DONE");
  // 性能（加速前端37）：置顶段同款限量 initial=20（承加速前端29/30）。
  // pinnedList 已先经置顶分流/搜索/状态筛选/排序，页脚 total=筛选后
  // 置顶数，置顶段标题计数仍全量不藏件；筛选/搜索一变复位展开态。
  const pinnedBoardList = useListLimit(pinnedList.length);
  const resetPinnedBoard = pinnedBoardList.reset;
  // 性能（加速前端29）：桌面看板未完成件先经搜索/状态筛选/排序再限量
  // initial=20（桌面口径同任务树/决策页），标题与筛选牌计数仍全量；
  // 筛选/搜索一变复位展开态，不沿用旧筛选的展开件数（加速前端26）。
  const activeBoardList = useListLimit(activeList.length);
  const resetActiveBoard = activeBoardList.reset;
  // 性能（加速前端30）：已完成段同款限量 initial=20。doneList 已先经
  // 搜索/状态筛选/排序/置顶分流，页脚 total=筛选后未置顶 DONE 数
  // （置顶 DONE 在置顶段另列）；标题「做完 M 件」与筛选牌计数仍全量。
  // 筛选/搜索一变复位展开态；「展开/收起已完成」只管整段显隐，
  // 页脚只在展开态出现，收起整段时一并复位件数。
  const doneBoardList = useListLimit(doneList.length);
  const resetDoneBoard = doneBoardList.reset;
  useEffect(() => { resetPinnedBoard(); resetActiveBoard(); resetDoneBoard(); }, [filter, query, resetPinnedBoard, resetActiveBoard, resetDoneBoard]);
  const card = (t: Task) => (
    <TaskCard
      key={t.id}
      snap={snap}
      t={t}
      now={now}
      pinned={pinned.has(t.id)}
      decided={decidedHidden.has(t.id)}
      onOpen={onOpenTask}
      onPin={togglePin}
    />
  );

  return (
    <div>
      <div className="mb-3">
        <OrcaStatusCard snap={snap} />
      </div>
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-[15px] leading-6 text-[var(--text)]">
        <span className="tabular-nums">
          {tasksUnwiredOf(snap) ? "任务还没接通新数据，空着不等于没活干" : `共 ${snap.tasks.length} 件 · 做完 ${done} 件`}
        </span>
        <span
          className="h-1 min-w-16 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"
          role="img"
          aria-label={`做完 ${done} 件，一共 ${snap.tasks.length} 件`}
        >
          <span
            className="bar-fill block h-full rounded-full bg-[var(--accent)]"
            style={{
              width: `${snap.tasks.length > 0 ? Math.round((done / snap.tasks.length) * 100) : 0}%`,
            }}
          />
        </span>
        <button
          type="button"
          onClick={onDecision}
          aria-label="打开沟通"
          className="flex min-h-[48px] items-center rounded-full px-2 font-medium text-[var(--accent)] hover:bg-[var(--surface-alt)]"
        >
          {gates} 件等你拍板
        </button>
        <span className="text-sm text-[var(--dim)]">
          {tasksUnwiredOf(snap) ? "正在做几件还看不到（任务未接通）" : `${running} 件正在做 · ${stuck} 件停滞或等前置`}
        </span>
      </p>
      <div className="mt-2"><DispositionCards snap={snap} bots={bots} chiefCn={displayName(chiefName)} /></div>
      <section aria-label="任务树" className="grp mb-3 mt-2 px-2 py-2.5">
        <TaskTree snap={snap} onOpenTask={onOpenTask} />
      </section>
      <div className="relative mt-1.5">
        <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--faint)]">
          <Icon d={ICON.search} size={16} />
        </span>
        <input
          type="search"
          aria-label="找任务"
          placeholder="找任务，或找负责的人"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="w-full rounded-[20px] bg-[var(--surface)] py-2.5 pl-9 pr-3 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)] md:text-sm"
        />
      </div>
      <div className="sticky top-0 z-10 mt-1.5 flex flex-wrap gap-1.5 bg-[var(--bg)] py-1.5">
        <button
          type="button"
          aria-pressed={filter === ""}
          onClick={() => setFilter("")}
          className={`min-h-[44px] shrink-0 whitespace-nowrap rounded-full px-3.5 py-1.5 text-sm font-medium ${
            filter === "" ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"
          }`}
        >
          {tasksUnwiredOf(snap) ? "未做完（未接通）" : `未做完 ${snap.tasks.length - done}`}
        </button>
        {BOARD_ORDER.filter((s) => (s === "待拍板" ? gates : counts.get(s) ?? 0) > 0).map((s) => (
          <button
            key={s}
            type="button"
            aria-pressed={filter === s}
            onClick={() => setFilter(filter === s ? "" : s)}
            className={`flex min-h-[44px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-3.5 py-1.5 text-sm font-medium ${
              filter === s ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"
            }`}
          >
            <StatusDot status={s} />
            {STATUS_LABEL[s]} {s === "待拍板" ? gates : counts.get(s)}
          </button>
        ))}
      </div>

      {pinnedList.length > 0 && (
        <section aria-label="置顶任务" className="mt-2">
          <h3 className="text-sm font-semibold text-[var(--dim)]">
            置顶 <span className="font-normal tabular-nums text-[var(--faint)]">{pinnedList.length}</span>
          </h3>
          <div className="mt-2 space-y-1.5">{pinnedList.slice(0, pinnedBoardList.limit).map(card)}</div>
          <ListMoreFooter label="置顶任务" total={pinnedList.length} list={pinnedBoardList} />
        </section>
      )}
      <section aria-label="任务列表" className="mt-3">
        <div className="space-y-1.5">{activeList.slice(0, activeBoardList.limit).map(card)}</div>
        <ListMoreFooter label="任务看板" total={activeList.length} list={activeBoardList} />
        {activeList.length === 0 && pinnedList.length === 0 && doneList.length === 0 && (
          <div className="py-12 text-center">
            <p role="status" className="text-sm text-[var(--dim)]">
              {hasActiveFilter ? "当前筛选没有符合的任务。" : snap.dataStatus?.tasksNote ? `${snap.dataStatus.tasksNote}——这里看不到任务，不等于现在没活干。` : "没有符合的任务。"}
            </p>
            {hasActiveFilter && (
              <button
                type="button"
                aria-label="清除任务搜索和状态筛选"
                onClick={() => { setQuery(""); setFilter(""); }}
                className="mt-2 min-h-[44px] rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
              >
                清除筛选
              </button>
            )}
          </div>
        )}
        {doneList.length > 0 &&
          (filter === "DONE" || showDone ? (
            <>
              <div className="mt-2 space-y-1.5">{doneList.slice(0, doneBoardList.limit).map(card)}</div>
              <ListMoreFooter label="已完成任务" total={doneList.length} list={doneBoardList} />
            </>
          ) : (
            <button
              ref={doneBtnRef}
              type="button"
              aria-expanded={false}
              onClick={() => { doneFocusPendingRef.current = true; resetDoneBoard(); setShowDone(true); }}
              className="mt-3 flex min-h-[44px] w-full items-center justify-center gap-2 rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-sm font-medium text-[var(--dim)]"
            >
              已完成 {doneList.length} 个，展开
              <span aria-hidden="true">▾</span>
            </button>
          ))}
        {showDone && filter !== "DONE" && doneList.length > 0 && (
          <button
            ref={doneBtnRef}
            type="button"
            aria-expanded={true}
            onClick={() => { doneFocusPendingRef.current = true; setShowDone(false); resetDoneBoard(); }}
            className="mt-3 flex min-h-[44px] w-full items-center justify-center gap-2 rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-sm font-medium text-[var(--dim)]"
          >
            收起已完成
            <span aria-hidden="true">▴</span>
          </button>
        )}
      </section>
    </div>
  );
}

function TaskDetail({
  snap,
  task,
  onBot,
  onOpenTask,
  onBack,
  onDecide,
  onAnnotate,
  onTalk,
}: {
  snap: Snapshot;
  task: Task;
  onBot: (name: string) => void;
  onOpenTask: (t: Task) => void;
  onBack: () => void;
  onDecide: (t: Task) => void;
  onAnnotate: (t: Task, file: string, text: string) => void;
  onTalk: (t: Task) => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const [annotateFile, setAnnotateFile] = useState("");
  const [annotateText, setAnnotateText] = useState("");
  const [annotateError, setAnnotateError] = useState("");
  const t = task;
  const stale = taskStale(t, now);
  const related = useMemo(
    () => snap.messages.filter((m) => m.taskId === t.id),
    [snap.messages, t.id],
  );
  const ownerAgent = snap.agents.find((a) => a.legion === t.owner);
  const sendAnnotate = () => {
    const text = annotateText.trim();
    if (!text) {
      setAnnotateError("先写要改的地方再发。");
      return;
    }
    setAnnotateError("");
    onAnnotate(t, annotateFile, text);
  };

  const waitingYou = t.status === "待拍板";
  const fileBtn = (f: string) => (
    <button
      type="button"
      aria-pressed={annotateFile === f}
      onClick={() => setAnnotateFile(annotateFile === f ? "" : f)}
      className={`inline-flex min-h-[44px] shrink-0 items-center rounded-full px-3 py-1 text-[13px] ${
        annotateFile === f ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"
      }`}
    >
      {annotateFile === f ? "已选" : "说这个"}
    </button>
  );
  return (
    <div className="moment">
      <button
        type="button"
        onClick={onBack}
        className="max-md:hidden flex min-h-[44px] items-center gap-1 rounded-full px-2 text-[15px] text-[var(--dim)]"
      >
        <Icon d={ICON.back} size={18} />
        任务
      </button>

      {/* 帖子：谁、什么事、要你做什么 */}
      <article className="moment-post">
        <div className="flex items-start gap-3">
          <button type="button" aria-label={`打开 ${displayName(t.owner || "总指挥")} 的对话`} onClick={() => t.owner && onBot(t.owner)} className="shrink-0">
            <Avatar name={t.owner || "总指挥"} size={42} />
          </button>
          <div className="min-w-0 flex-1">
            <p className="flex items-baseline gap-2">
              <button type="button" onClick={() => t.owner && onBot(t.owner)} className="text-[15px] font-semibold text-[var(--text)]">
                {t.owner ? displayName(t.owner) : "还没人负责"}
              </button>
              <span className="text-[12px] text-[var(--faint)]">{activityText(t, now)}</span>
            </p>
            <h2 className="mt-1 break-words text-[17px] font-semibold leading-6 text-[var(--text)]">{plainTaskTitle(t)}</h2>
            <p className={`mt-1 text-[14px] leading-6 ${waitingYou || stale ? "text-[var(--text)]" : "text-[var(--dim)]"}`}>
              {waitingYou ? "要你拍板：同意就按这个做，不同意就先停。" : plainTaskSentence(t, now)}
            </p>
            {t.acceptance && (
              <div className="mt-1.5 text-[14px]">
                <ExpandableText text={cleanRecordText(t.acceptance)} />
              </div>
            )}
            {t.previewUrl && (
              <a href={t.previewUrl} target="_blank" rel="noreferrer" className="moment-link">
                <Icon d={ICON.chevRight} size={16} />
                打开预览看效果
              </a>
            )}
            {t.dependsOn.length > 0 && (
              <p className="mt-2 flex flex-wrap items-center gap-1.5 text-[13px] text-[var(--dim)]">
                先等：
                {t.dependsOn.map((d) => {
                  const dep = snap.tasks.find((x) => x.id === d);
                  return (
                    <button
                      key={d}
                      type="button"
                      disabled={!dep}
                      title={!dep ? "这件前置的事还没登记，暂时打不开" : undefined}
                      onClick={() => dep && onOpenTask(dep)}
                      className="inline-flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-2.5 py-1 text-[13px] text-[var(--text)]"
                    >
                      {dep ? `${plainTaskTitle(dep)} · ${STATUS_LABEL[dep.status]}` : "还没登记的事"}
                    </button>
                  );
                })}
              </p>
            )}
            <div className="mt-3 flex gap-2">
              {waitingYou && (
                <button
                  type="button"
                  onClick={() => onDecide(t)}
                  className="flex min-h-[44px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 text-[15px] font-semibold text-[var(--on-accent)]"
                >
                  我来定
                </button>
              )}
              <button
                type="button"
                onClick={() => onTalk(t)}
                className="flex min-h-[44px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 text-[15px] font-medium text-[var(--text)]"
              >
                问总指挥
              </button>
            </div>
          </div>
        </div>

        {/* 评论区：进展一条条往下排 */}
        <div className="moment-comments">
          {t.evidence && (
            <div className="moment-c">
              <span className="moment-who">{t.owner ? displayName(t.owner) : "负责的人"}</span>
              <span className="text-[var(--faint)]">交了：</span>
              <ExpandableText text={cleanRecordText(t.evidence)} />
            </div>
          )}
          {related.map((m) => (
            <div key={m.id} className="moment-c">
              <button type="button" onClick={() => onBot(m.from)} className="moment-who">
                {displayName(m.from)}
              </button>
              {m.to && m.to !== m.from && (
                <>
                  <span className="text-[var(--faint)]"> 回复 </span>
                  <button type="button" onClick={() => onBot(m.to)} className="moment-who">
                    {displayName(m.to)}
                  </button>
                </>
              )}
              <span className="text-[var(--faint)]">：</span>
              <ExpandableText text={cleanRecordText(m.text)} />
              <span className="moment-time">{clockText(m.time)}</span>
            </div>
          ))}
          {ownerAgent?.thinking && (
            <div className="moment-c">
              <span className="moment-who">{displayName(t.owner)}</span>
              <span className="text-[var(--faint)]"> 正在想：</span>
              <ExpandableText text={ownerAgent.thinking} dim />
            </div>
          )}
          {!t.evidence && related.length === 0 && !ownerAgent?.thinking && (
            <p className="moment-c text-[var(--faint)]">还没有进展。</p>
          )}
          <form
            className="moment-reply"
            onSubmit={(e) => {
              e.preventDefault();
              sendAnnotate();
            }}
          >
            <input
              aria-label="对这件事说点什么"
              value={annotateText}
              onChange={(e) => {
                setAnnotateText(e.target.value);
                setAnnotateError("");
              }}
              placeholder={annotateFile ? `说说 ${annotateFile.split("/").pop()}…` : "说点什么，转给负责的人…"}
            />
            <button type="submit" disabled={!annotateText.trim()}>发送</button>
          </form>
          {annotateError && (
            <p role="alert" className="px-1 text-[13px] text-[var(--red)]">{annotateError}</p>
          )}
        </div>
      </article>

      {/* 技术细节：分支、工作间、文件、检查办法，平时收起 */}
      <details className="fold grp mt-3">
        <summary className="fold-head">技术细节</summary>
        <div className="space-y-3 px-4 pb-4 text-[13px]">
          <TaskFields t={t} now={now} />
          {t.testCommands.length > 0 && (
            <p className="break-all text-[var(--dim)]">检查办法：{t.testCommands.join("  ")}</p>
          )}
          {t.diffSummary && <ExpandableText text={t.diffSummary} dim />}
          {t.filesModified.length > 0 && (
            <div className="divide-y divide-[var(--border)]">
              {t.filesModified.map((f) => (
                <div key={f} className="flex items-center gap-2 py-1.5">
                  <span className="min-w-0 flex-1 break-all font-mono text-[12px] text-[var(--text)]">{f}</span>
                  {fileBtn(f)}
                </div>
              ))}
            </div>
          )}
          {t.writePaths.length > 0 && (
            <p className="break-all font-mono text-[12px] text-[var(--dim)]">能改的地方：{t.writePaths.join("  ")}</p>
          )}
        </div>
      </details>
    </div>
  );
}

function OrchestrationPage({
  snap,
  onBot,
  onOpenTask,
  onDecision,
  onFleet,
}: {
  snap: Snapshot;
  onBot: (name: string) => void;
  onOpenTask: (t: Task) => void;
  onDecision: () => void;
  onFleet: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const [compare, setCompare] = useState<string[]>([]);
  const done = snap.tasks.filter((t) => t.status === "DONE").length;
  const { hidden: decidedHidden } = useDecisionsCtx();
  const gates = openGates(snap.tasks, decidedHidden);
  const active = snap.tasks.filter((t) =>
    ["RUNNING", "VERIFYING", "MERGING", "READY", "停滞/待输入"].includes(t.status),
  );
  const withDeps = snap.tasks
    .filter((t) => t.dependsOn.length > 0)
    .sort((a, b) => {
      const da = a.status === "DONE" ? 1 : 0;
      const db = b.status === "DONE" ? 1 : 0;
      return da - db || BOARD_ORDER.indexOf(a.status) - BOARD_ORDER.indexOf(b.status);
    });
  const byId = new Map<string, Task>(snap.tasks.map((t) => [t.id, t]));
  const resolved = withDeps.filter(t => t.status === "DONE" || t.dependsOn.every(id => byId.get(id)?.status === "DONE"));
  const waiting = withDeps.filter(t => !resolved.includes(t));
  const compared = compare
    .map((id) => byId.get(id))
    .filter((t): t is Task => !!t);
  const toggleCompare = (id: string) =>
    setCompare((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id].slice(-4)));

  const dependencyRows = (items: Task[]) => (<div className="wx4-dep-list">
            {items.map((t) => {
              const deps = t.dependsOn.map((d) => byId.get(d)).filter((d): d is Task => !!d);
              const blockers = deps.filter((d) => d.status !== "DONE");
              const doneDeps = deps.filter((d) => d.status === "DONE");
              return (
                <div key={t.id} className={t.status === "DONE" ? "opacity-55" : ""}>
                  <p className="dep-up">先做完这些{doneDeps.length > 0 ? `（已解除 ${doneDeps.length} 条）` : ""}</p>
                  <div className="mt-1.5 space-y-2">
                    {deps.map((dep) => (
                      <button key={dep.id} type="button" onClick={() => onOpenTask(dep)}
                        aria-label={`前置任务 ${plainTaskTitle(dep)}，${STATUS_LABEL[dep.status]}`}
                        className={`dep-node flex min-h-[56px] w-full items-center gap-2.5 text-left ${dep.status === "DONE" ? "done" : "waiting"}`}>
                        <StatusDot status={dep.status} stale={taskStale(dep, now)} />
                        <span className="min-w-0 flex-1 text-[15px] font-semibold leading-5 text-[var(--text)]">{plainTaskTitle(dep)}</span>
                        <span className={`status-word ${dep.status === "DONE" ? "done" : "wait"}`}>{dep.status === "DONE" ? "已解除" : STATUS_LABEL[dep.status]}</span>
                      </button>
                    ))}
                    {deps.length === 0 && <p className="dep-node text-[14px] text-[var(--dim)]">前置还没登记</p>}
                  </div>
                  <div aria-hidden="true" className="dep-link" />
                  <div className="dep-down">
                    <p className="dep-up">等它的</p>
                    <button type="button" onClick={() => onOpenTask(t)}
                      aria-label={`等待中的任务 ${plainTaskTitle(t)}`}
                      className="dep-node mt-1.5 flex min-h-[60px] w-full items-center gap-2.5 text-left">
                      <StatusDot status={t.status} stale={taskStale(t, now)} />
                      <span className="min-w-0 flex-1">
                        <span className="block text-[16px] font-bold leading-6 text-[var(--text)]">{plainTaskTitle(t)}</span>
                        <span className="block text-[13px] leading-5 text-[var(--dim)]">
                          {waitingLabel(t, now)}{blockers.length > 0 && t.status !== "DONE" ? ` · 还差 ${blockers.length} 条线` : t.status === "DONE" ? " · 已做完" : " · 前置已齐"}
                        </span>
                      </span>
                      <span aria-hidden="true" className="text-[var(--faint)]">›</span>
                    </button>
                  </div>
                </div>
              );
            })}
</div>);

  return (
    <div>
      <OrcaSourceLine snap={snap} />
      <div className="wx4-dep-stats">
        <Plaque value={String(snap.tasks.length)} label="全部任务" />
        <Plaque value={String(active.length)} label="进行中" />
        <button type="button" onClick={onDecision} aria-label="打开决策页" className="text-left">
          <Plaque value={String(gates.length)} label="等你拍板" danger={gates.length > 0} />
        </button>
        <Plaque value={`${done}/${snap.tasks.length}`} label="任务完成" />
      </div>
      <div className="mt-3">
        <CapBar shown={done} total={snap.tasks.length} label="个任务已完成" />
      </div>
      <button
        type="button"
        onClick={onFleet}
        className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
      >
        所有人全景（所有人 · 任务 · 往来）
      </button>

      <section aria-label="依赖关系" className="mt-5">
        <h3 className="text-base font-semibold text-[var(--text)]">
          谁在等谁{" "}
          <span className="font-normal tabular-nums text-[var(--faint)]">{waiting.length} 件正在等待</span>
        </h3>
        {withDeps.length === 0 ? (
          <p className="py-3 text-sm text-[var(--dim)]">现在没有谁在等谁。</p>
        ) : (
          <div className="space-y-3 mt-3">
            {waiting.length ? dependencyRows(waiting) : <p className="text-sm text-[var(--dim)]">目前没有未解除的依赖。</p>}
            {resolved.length > 0 && <details className="grp wx4-disclosure"><summary className="px-3">已解除或完成的依赖（{resolved.length}）<span aria-hidden="true">›</span></summary><div className="px-3 pb-3">{dependencyRows(resolved)}</div></details>}

          </div>
        )}
      </section>

      <details className="fold grp mt-5" aria-label="对比几件在做的事">
        <summary className="fold-head">对比几件在做的事</summary>
        <div className="px-4 pb-4">
        <h3 className="text-base font-semibold text-[var(--text)]">
          
          <span className="font-normal tabular-nums text-[var(--faint)]">
            进行中 {active.length} · 已选 {compared.length}/4
          </span>
        </h3>
        {active.length === 0 ? (
          <p className="py-3 text-sm text-[var(--dim)]">现在没有进行中的任务。</p>
        ) : (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {active.map((t) => (
              <button
                key={t.id}
                type="button"
                aria-pressed={compare.includes(t.id)}
                aria-label={`对照 ${plainTaskTitle(t)}`}
                onClick={() => toggleCompare(t.id)}
                className={`flex min-h-[48px] max-w-full items-center gap-1.5 rounded-full px-3 py-1.5 text-left text-sm font-medium leading-5 ${
                  compare.includes(t.id)
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--dim)]"
                }`}
              >
                <StatusDot status={t.status} stale={taskStale(t, now)} />
                <span className="min-w-0 break-words">{plainTaskTitle(t)}</span>
                {waitingLabel(t, now)}
              </button>
            ))}
          </div>
        )}
        {compared.length >= 2 ? (
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            {compared.map((t) => (
              <div key={t.id} className="rounded-2xl bg-[var(--surface-alt)] p-3.5">
                <p className="flex flex-wrap items-center gap-2">
                  <StatusDot status={t.status} stale={taskStale(t, now)} />
                  <button
                    type="button"
                    onClick={() => onOpenTask(t)}
                    className="text-left text-[15px] font-semibold text-[var(--text)] hover:underline"
                  >
                    {plainTaskTitle(t)}
                  </button>
                  <span className="text-[13px] text-[var(--dim)]">{waitingLabel(t, now)}</span>
                </p>
                {t.owner && (
                  <p className="mt-1 text-[13px] text-[var(--dim)]">
                    负责{" "}
                    <button type="button" onClick={() => onBot(t.owner)} className="font-medium text-[var(--text)] hover:underline">
                      {displayName(t.owner)}
                    </button>
                  </p>
                )}
                <div className="mt-2">
                  <TaskFields t={t} now={now} />
                </div>
                {t.evidence && (
                  <div className="mt-2">
                    <p className="text-[15px] font-medium text-[var(--text)]">已经交出的</p>
                    <ExpandableText text={t.evidence} />
                  </div>
                )}
              </div>
            ))}
          </div>
        ) : (
          active.length > 0 && <p className="py-2 text-sm text-[var(--faint)]">选两个以上任务并排对照。</p>
        )}
        </div>
      </details>
    </div>
  );
}

// 性能（加速前端24/25）：长列表初始只渲染 initial 件、每次「显示更多」
// +initial、「展开全部」到全部、「收起」回 initial——件数口径不变
// （标题/牌面仍全量），不藏件（剩余件数明标、可展开到全部）；件数回落
// 到 ≤initial 时上限复位，新一批长列表仍从 initial 起。桌面决策页
// initial=20（24 口径不变）；手机桌面共用的顶部决策卡每卡多按钮、
// 一卡近一屏，initial=10（25）；手机 orca 待定卡/工作间/差异/预览/
// 文件 chips 同 10（26），orca 任务卡沿既有首看 5 件改可展开（26）。
const DESKTOP_LIST_INITIAL = 20;
const TOP_CARD_INITIAL = 10;
const ORCA_TASK_INITIAL = 5;
function useListLimit(total: number, initial: number = DESKTOP_LIST_INITIAL) {
  const [limit, setLimit] = useState(initial);
  useEffect(() => {
    if (total <= initial && limit !== initial) setLimit(initial);
  }, [total, limit, initial]);
  const more = useCallback(() => setLimit((n) => n + initial), [initial]);
  const all = useCallback(() => setLimit(Number.POSITIVE_INFINITY), []);
  const collapse = useCallback(() => setLimit(initial), [initial]);
  return {
    limit,
    initial,
    shown: Math.min(limit, total),
    more,
    all,
    collapse,
    reset: collapse,
  };
}
function ListMoreFooter({
  label,
  total,
  list,
}: {
  label: string;
  total: number;
  list: ReturnType<typeof useListLimit>;
}) {
  // 焦点管理（加速前端24刑部条件C1）：展开全部/显示更多恰补满/收起后，
  // 被点按钮随条件卸载，焦点会落回 body——动作前置 pending 标记，
  // shown 变化后把焦点移到本段页脚（优先收起按钮，无则计数 span）。
  const countRef = useRef<HTMLSpanElement>(null);
  const collapseRef = useRef<HTMLButtonElement>(null);
  const focusPendingRef = useRef(false);
  useLayoutEffect(() => {
    if (!focusPendingRef.current) return;
    focusPendingRef.current = false;
    // preventScroll：展开全部后页脚沉到长列表末尾，不把阅读位置拽走。
    (collapseRef.current ?? countRef.current)?.focus({ preventScroll: true });
  }, [list.shown]);
  if (total <= list.initial) return null;
  const remaining = total - list.shown;
  const expanded = list.shown > list.initial;
  const btn =
    "flex min-h-[44px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]";
  return (
    <div className="flex flex-wrap items-center gap-2 py-3">
      <span
        ref={countRef}
        tabIndex={-1}
        className="text-sm tabular-nums text-[var(--dim)]"
        role="status"
      >
        已显示 {list.shown} / 共 {total} 件
      </span>
      {remaining > 0 && (
        <>
          <button
            type="button"
            onClick={() => {
              // 恰补满时本按钮卸载，须接焦点；未补满按钮留位焦点不丢。
              if (remaining <= list.initial)
                focusPendingRef.current = true;
              list.more();
            }}
            aria-expanded={expanded}
            aria-label={`${label}显示更多，已显示 ${list.shown} / 共 ${total} 件`}
            className={btn}
          >
            显示更多（再 {Math.min(list.initial, remaining)} 件）
          </button>
          <button
            type="button"
            onClick={() => {
              focusPendingRef.current = true;
              list.all();
            }}
            aria-expanded={expanded}
            aria-label={`${label}展开全部，共 ${total} 件`}
            className={btn}
          >
            展开全部（共 {total} 件）
          </button>
        </>
      )}
      {expanded && (
        <button
          ref={collapseRef}
          type="button"
          onClick={() => {
            focusPendingRef.current = true;
            list.collapse();
          }}
          aria-expanded={true}
          aria-label={`${label}收起，只显示前 ${list.initial} 件`}
          className={btn}
        >
          收起
        </button>
      )}
    </div>
  );
}

function DecisionPage({
  snap,
  chiefName,
  unreplied,
  onBot,
  onOpenTask,
  onDecide,
  onChiefInbox,
}: {
  snap: Snapshot;
  chiefName: string;
  unreplied: number;
  onBot: (name: string) => void;
  onOpenTask: (t: Task) => void;
  onDecide: (t: Task) => void;
  onChiefInbox: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const { hidden: decidedHidden, decided, justDecided } = useDecisionsCtx();
  const gates = openGates(snap.tasks, decidedHidden);
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  // 先筛可见件再限量（加速前端27，同手机端26返工）：本地已决定隐藏件
  // 不占初始20/显示更多名额、不入页脚共N，与 OrcaGateCard 渲染谓词一致；
  // 刚点件保留「已定+撤销」卡。total/slice/页脚同用筛后数组同口径。
  const orcaGates = snap.orca.gates.filter(
    (g) =>
      g.status !== "resolved" &&
      (justDecided[orcaDecisionKey(g.id)] ||
        !orcaGateDecided(g, decidedHidden)),
  );
  const verifying = snap.tasks.filter((t) => t.status === "VERIFYING");
  const stalled = snap.tasks.filter(
    (t) => t.status === "停滞/待输入" || taskStale(t, now),
  );
  const orcaList = useListLimit(orcaGates.length);
  const gatesList = useListLimit(gates.length);
  const verifyingList = useListLimit(verifying.length);
  const stalledList = useListLimit(stalled.length);
  const row = (t: Task, action?: ReactNode) => (
    <div key={t.id} className="obs-item decision-row py-3">
      <p className="flex flex-wrap items-center gap-2">
        <StatusDot status={t.status} stale={taskStale(t, now)} />
        <button
          type="button"
          onClick={() => onOpenTask(t)}
          className="min-w-0 text-left text-base font-medium text-[var(--text)] hover:underline"
        >
          {plainTaskTitle(t)}
        </button>
        <span className="rounded-full bg-[var(--accent)] px-2 py-0.5 text-xs font-medium text-[var(--on-accent)]">
          {waitingLabel(t, now)}
        </span>
        <span className="text-[13px] text-[var(--faint)]">{activityText(t, now)}</span>
        {t.owner && (
          <button type="button" onClick={() => onBot(t.owner)} className="text-[13px] text-[var(--dim)] hover:underline">
            {displayName(t.owner)}
          </button>
        )}
      </p>
      {t.acceptance && (
        <div className="mt-1.5">
          <ExpandableText text={t.acceptance} />
        </div>
      )}
      {t.evidence && (
        <div className="mt-1.5">
          <ExpandableText text={t.evidence} dim />
        </div>
      )}
      {action}
    </div>
  );

  return (
    <div>
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        <Plaque value={String(waiting)} label="等你拍板" danger={waiting > 0} />
        <Plaque value={String(verifying.length)} label="待验收" danger={verifying.length > 0} />
        <Plaque value={String(stalled.length)} label="停滞 / 可能卡住" danger={stalled.length > 0} />
        <button type="button" onClick={onChiefInbox} aria-label="打开传话" className="text-left">
          <Plaque value={String(unreplied)} label="传话待回复" danger={unreplied > 0} />
        </button>
      </div>

      <div className="mt-5 space-y-3">
        <ContextApprovalCards snap={snap} />
        <ApprovalCards snap={snap} chiefCn={chiefName} />
        <InfraDecisionCard snap={snap} />
        <QuotaAlertCards snap={snap} />
        {orcaGates.slice(0, orcaList.limit).map((g) => (
          <OrcaGateCard key={g.id} gate={g} />
        ))}
        <ListMoreFooter label="待定卡片" total={orcaGates.length} list={orcaList} />
      </div>

      <section aria-label="决策门" className="mt-5">
        <h3 className="text-base font-semibold text-[var(--text)]">
          决策门 <span className="font-normal tabular-nums text-[var(--faint)]">{gates.length}</span>
        </h3>
        {gates.length === 0 ? (
          <p className="py-3 text-sm text-[var(--dim)]">没有等你拍板的任务。</p>
        ) : (
          <div className="mt-1 divide-y divide-[var(--border)]">
            {gates.slice(0, gatesList.limit).map((t) =>
              row(
                t,
                <div className="mt-2 flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => onDecide(t)}
                    className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-base font-semibold text-[var(--on-accent)] sm:flex-none sm:px-6"
                  >
                    传话拍板
                  </button>
                  <button
                    type="button"
                    onClick={() => onOpenTask(t)}
                    className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-3 text-base font-medium text-[var(--text)] sm:flex-none sm:px-6"
                  >
                    看详情
                  </button>
                </div>,
              ),
            )}
          </div>
        )}
        <ListMoreFooter label="决策门" total={gates.length} list={gatesList} />
      </section>

      {verifying.length > 0 && (
        <section aria-label="待验收" className="mt-5">
          <h3 className="text-base font-semibold text-[var(--text)]">
            待验收 <span className="font-normal tabular-nums text-[var(--faint)]">{verifying.length}</span>
          </h3>
          <div className="mt-1 divide-y divide-[var(--border)]">
            {verifying.slice(0, verifyingList.limit).map((t) => row(t))}
          </div>
          <ListMoreFooter label="待验收" total={verifying.length} list={verifyingList} />
        </section>
      )}

      {stalled.length > 0 && (
        <section aria-label="停滞与可能卡住" className="mt-5">
          <h3 className="text-base font-semibold text-[var(--text)]">
            停滞 / 可能卡住{" "}
            <span className="font-normal tabular-nums text-[var(--faint)]">{stalled.length}</span>
          </h3>
          <p className="mt-0.5 text-[13px] text-[var(--dim)]">
            记着在做、但超过 10 分钟没动静的，按可能卡住算；超 30 分钟是旧记录。
          </p>
          <div className="mt-1 divide-y divide-[var(--border)]">
            {stalled.slice(0, stalledList.limit).map((t) => row(t))}
          </div>
          <ListMoreFooter label="停滞 / 可能卡住" total={stalled.length} list={stalledList} />
        </section>
      )}
    </div>
  );
}


// ---------- phone-first chat surfaces ----------
// On a phone the console reads like a chat: one plain sentence per task,
// decisions as tappable options in the feed, big touch targets, and the
// Orca details (branch / worktree / diff / preview) folded inside each
// card until tapped. Desktop keeps the complex views above.

function plainTaskSentence(t: Task, now: number): string {
  const ms = parseTime(t.lastActivityAt);
  const ago = ms !== null ? ageText(now - ms) : "";
  if (taskStale(t, now))
    return ms !== null
      ? `记着在做，但最后动静是${ago}，可能卡住了。`
      : "记着在做，但一直没有动静记录，可能卡住了。";
  switch (t.status) {
    case "DONE":
      return "已经做完了。";
    case "RUNNING":
      return ago ? `正在做，最后动静是${ago}。` : "正在做。";
    case "MERGING":
      return "正在把做好的部分合到一起。";
    case "待拍板":
      return "停在这里，等你拍板才能往下走，不算卡住。";
    case "VERIFYING":
      return "做完了，等验收过关。";
    case "BLOCKED":
      return "等汇合，要等前面的事做完，不算卡住。";
    case "READY":
      return "准备好了，还没派出去。";
    case "FAILED":
      return "没做成，需要看看怎么办。";
    case "待补登记":
      return "还差登记，没正式排上。";
    case "停滞/待输入":
      return "停住了，等补充信息。";
    case "CANCELLED":
      return "已经取消了，不再推进。";
  }
}

// Record text is full of codes and file paths. The phone feed shows a
// cleaned reading; the original stays in the detail views.
function cleanRecordText(text: string): string {
  return text
    // Numbers stay private: seat numbers, record codes and internal
    // workstation codes never reach her screen.
    .replace(/工位\s*\d+/g, "他")
    .replace(/编号\s*[A-Za-z0-9][A-Za-z0-9-]*/g, "这件事")
    .replace(/\b[A-Z]\d{2}[A-Z]\b/g, "这件事")
    .replace(/\b(?:U05|P1|K3)-[A-Za-z0-9-]+\b/g, "这件事")
    .replace(/\bK3\b/g, "表达内核")
    .replace(/\bU05\b/g, "工程")
    .replace(/\bEGI\b/g, "表达智能")
    .replace(/\bFAST\b/g, "")
    .replace(/\s{2,}/g, " ")
    .replace(/^\s*Done[:：]\s*/gim, "已做完：")
    .replace(/\d{4}-\d{2}-\d{2}T[\d:.]+Z?/g, "")
    .replace(/\bstatusNote\b/g, "备注")
    .replace(/\bpending\b/gi, "等待中")
    .replace(/\bworker_done\b/g, "交活")
    .replace(/\bfilesModified\b/g, "改过的文件")
    .replace(/[\w@./-]+\.(?:md|json|tsx?|jsx?|css|html|jsonl)\b/g, "一份记录文件")
    .replace(/\b[\w-]+(?:\/[\w.-]+)+\/?/g, "记录文件")
    .replace(/\bwork\/[\w./-]+/g, "记录文件")
    .replace(/\bDONE\b/g, "已做完")
    .replace(/\bREADY\b/g, "准备好待派")
    .replace(/\bBLOCKED\b/g, "等前面的事")
    .replace(/\bRUNNING\b/g, "正在做")
    .replace(/\bVERIFYING\b/g, "等验收")
    .replace(/\bMERGING\b/g, "正在合并")
    .replace(/\bFAILED\b/g, "没做成")
    .replace(/\bfeed\b/gi, "记录")
    .replace(/\bAgent\b/g, "干活的人")
    .replace(/\bdiff\b/gi, "改动")
    .replace(/\bworktree\b/gi, "工作间")
    .replace(/\bbranch\b/gi, "分支");
}
function plainTaskTitle(t: Task): string {
  // 施工09：不许大量「一件事」——标题无信息时从验收/备注/证据真实内容提取，
  // 还没有就「未命名任务」带编号，不虚构。原始名称编号在详情完整保留。
  const cleaned = /[\u4e00-\u9fff]/.test(t.title)
    ? cleanRecordText(t.title)
        .replace(/^[A-Za-z]{1,4}-?\d+[A-Za-z]?\s*[·:：-]\s*/, "")
        .replace(/\b[A-Z]\d{2}[A-Z]\b/g, "")
        .replace(/\bV\d+\b/g, "新版")
        .replace(/^这件事\s+/, "")
        .replace(/\bcomms\b/gi, "通信记录")
        .replace(/\bmodel\b/gi, "模型")
        .trim()
    : "";
  if (cleaned && !/^(一件事|这件事|任务|未命名)$/.test(cleaned)) return cleaned;
  for (const src of [t.acceptance, t.statusNote, t.evidence]) {
    const first = cleanRecordText(src ?? "").split(/[；。\n]/)[0]?.trim();
    if (first && /[\u4e00-\u9fff]/.test(first) && first.length >= 4)
      return first.length > 42 ? `${first.slice(0, 42)}…` : first;
  }
  return `未命名任务${t.id ? ` · ${String(t.id).slice(0, 8)}` : ""}`;
}

type TaskGroup = "gate" | "running" | "stuck" | "verify" | "blocked" | "waiting" | "done";
function taskGroup(t: Task, now: number): TaskGroup {
  if (t.status === "待拍板") return "gate";
  if (t.status === "DONE" || t.status === "CANCELLED") return "done";
  if (t.status === "VERIFYING") return "verify";
  if (taskStale(t, now) || t.status === "停滞/待输入" || t.status === "FAILED")
    return "stuck";
  if (t.status === "RUNNING" || t.status === "MERGING") return "running";
  // 刑部审加速前端12条件1：BLOCKED 单列 blocked（卡住了），不再混进
  // waiting 显「还没开始」——阻塞多为已干过等前面的事，与卡面
  // 「等前面的事」一致；waiting 只剩 READY（待派）显「还没开始」，
  // 旧快照的「待补登记」未正式排上、同属还没开始（账本映射不产此态）。
  if (t.status === "BLOCKED") return "blocked";
  return "waiting";
}

function DecisionOptionCard({
  t,
  now,
  chiefName,
  onChoose,
  onUndo,
  onWriteOwn,
  onOpen,
}: {
  t: Task;
  now: number;
  chiefName: string;
  onChoose: (t: Task, option: string) => Promise<void>;
  onUndo: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpen: (t: Task) => void;
}) {
  const { displayName } = usePrefsCtx();
  const { justDecided } = useDecisionsCtx();
  const [sending, setSending] = useState("");
  const [pendingChoice,setPendingChoice]=useState("");
  const [sent, setSent] = useState(justDecided[t.id] ?? "");
  const [undoing, setUndoing] = useState(false);
  const [error, setError] = useState("");
  const [showDetail, setShowDetail] = useState(false);
  // One tap decides and saves; no second 发送 button to miss.
  const choose = async (option: string) => {
    if (sending || sent) return false;
    setSending(option);
    setError("");
    try {
      await onChoose(t, option);
      setSent(option);
      return true;
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。再点一次。`,
      );
      return false;
    } finally {
      setSending("");
    }
  };
  const undo = async () => {
    if (!sent || undoing) return;
    setUndoing(true);
    setError("");
    try {
      await onUndo(t, sent);
      setSent("");
    } catch (e) {
      setError(
        `撤销没成：${e instanceof Error ? e.message : "网络或服务异常"}。决定还在。`,
      );
    } finally {
      setUndoing(false);
    }
  };
  // Approval/question card (Agent HUD design): approve / reject / hold,
  // answer the question inline, or jump back into the conversation.
  // Stored option values stay the recorded ones the refresh reads.
  const options = [
    { value: "就按这个做", label: "批准 · 就按这个做" },
    { value: "先别做", label: "拒绝 · 先别做" },
    { value: "先放着，我再想想", label: "先放着，我再想想" },
  ];
  const [answer, setAnswer] = useState("");
  const [more, setMore] = useState(false);
  // 后果预览：手指碰到/聚焦选项先展开「点了会怎样」，不改变点选流程。
  const [preview, setPreview] = useState("");
  const effectOf = (v: string) =>
    v === "就按这个做"
      ? "点了会怎样：先核对一次，确认后存好并发给总指挥，他按这个接着干。"
      : v === "先别做"
        ? "点了会怎样：先核对一次，确认后这件事停下，他换办法或等指示。"
        : "点了会怎样：先核对一次，确认后先搁置，其他活不受影响，你想好了再定。";
  const quick = options.slice(0, 2);
  const rest = options.slice(2);
  return (
    <div className="decision-card approve-card obs-item bg-[var(--surface)] ring-1 ring-[var(--accent)]">
      <div className="flex items-center gap-2.5">
        <Avatar name={chiefName} chief size={36} />
        <p className="min-w-0 flex-1 text-[15px] font-semibold text-[var(--text)]">
          {t.owner ? `${displayName(t.owner)}在等你定` : "有件事等你定"}
        </p>
        <span className="shrink-0 text-[13px] tabular-nums text-[var(--faint)]">
          {activityText(t, now)}
        </span>
      </div>
      <p className="decision-kicker mt-3">{STATUS_LABEL[t.status] ?? t.status}</p>
      <p className="decision-title mt-1 text-[var(--text)]">
        {plainTaskTitle(t)}
      </p>
      {t.acceptance && plainTaskTitle(t) !== cleanRecordText(t.acceptance).split(/[；。]/)[0]?.trim() && (
        <div className="decision-advice mt-3">
          <p className="text-[12px] font-bold tracking-wide text-[var(--accent)]">建议依据 · 要做到什么样</p>
          <div className="mt-1"><ExpandableText text={cleanRecordText(t.acceptance)} /></div>
        </div>
      )}
      {sent ? (
        <div className="mt-3 rounded-2xl bg-[var(--surface-alt)] px-4 py-3">
          <p className="text-[15px] font-medium text-[var(--text)]">
            已定：{sent}。存好了，也发给总指挥了，这张卡马上消失。
          </p>
          <button
            type="button"
            aria-label={`撤销决定：${sent}（${plainTaskTitle(t)}）`}
            disabled={undoing}
            onClick={() => void undo()}
            className="approve-act mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-60"
          >
            {undoing ? "撤销中…" : "点错了，撤销"}
          </button>
          {error && (
            <p role="alert" className="mt-2 text-sm text-[var(--red)]">
              {error}
            </p>
          )}
        </div>
      ) : (
        <>
          <div className="mt-3 flex gap-2">
            {quick.map((option) => (
              <button
                key={option.value}
                type="button"
                aria-label={`决定：${option.label}（${plainTaskTitle(t)}）`}
                disabled={!!sending}
                onClick={() => setPendingChoice(option.value)}
                onFocus={() => setPreview(effectOf(option.value))}
                onMouseEnter={() => setPreview(effectOf(option.value))}
                onTouchStart={() => setPreview(effectOf(option.value))}
                className={`approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full px-5 py-3 text-center text-[16px] font-medium disabled:opacity-60 ${
                  sending === option.value
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : option.value === "就按这个做"
                      ? "bg-[var(--accent)] text-[var(--on-accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}
              >
                {sending === option.value ? "保存中…" : option.value === "就按这个做" ? "批准" : "先别做"}
              </button>
            ))}
          </div>
          <div className={`approve-consequence ${preview ? "open" : ""}`} aria-live="polite">
            <div className="approve-consequence-inner">
              <p className="text-[13px] leading-5 text-[var(--dim)]">{preview}</p>
            </div>
          </div>
          <button
            type="button"
            aria-expanded={more}
            onClick={(e) => {
              if (more) returnFocusFromCollapse(e.currentTarget);
              setMore((v) => !v);
            }}
            className="mt-1 flex min-h-[48px] w-full items-center justify-start gap-1 text-[14px] font-medium text-[var(--dim)]"
          >
            {more ? "收起" : "其他回答"}
            <span aria-hidden="true" className={`chevron ${more ? "open" : ""}`}>▾</span>
          </button>
          <div className={`approve-expand ${more ? "open" : ""}`} aria-hidden={!more} inert={!more}>
          <div className="approve-expand-inner obs-item space-y-2">
            {rest.map((option) => (
              <button
                key={option.value}
                type="button"
                aria-label={`决定：${option.label}（${plainTaskTitle(t)}）`}
                disabled={!!sending}
                onClick={() => setPendingChoice(option.value)}
                onFocus={() => setPreview(effectOf(option.value))}
                onMouseEnter={() => setPreview(effectOf(option.value))}
                onTouchStart={() => setPreview(effectOf(option.value))}
                className={`approve-act flex min-h-[56px] w-full items-center justify-center rounded-full px-5 py-3 text-center text-[16px] font-medium disabled:opacity-60 ${
                  sending === option.value
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : option.value === "就按这个做"
                      ? "bg-[var(--accent)] text-[var(--on-accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}
              >
                {sending === option.value ? `${option.label}（保存中…）` : option.label}
              </button>
            ))}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const v = answer.trim();
                if (!v) return;
                setPendingChoice(`我的回答：${v}`);
              }}
              className="flex gap-1.5"
            >
              <input
                type="text"
                aria-label={`回答提问（${plainTaskTitle(t)}）`}
                placeholder="直接回答这个问题…"
                value={answer}
                onChange={(e) => setAnswer(e.target.value)}
                className="min-h-[52px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
              />
              <button
                type="submit"
                aria-label={`提交回答（${plainTaskTitle(t)}）`}
                disabled={!!sending || !answer.trim()}
                className="approve-act flex min-h-[52px] shrink-0 items-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
              >
                回答
              </button>
            </form>
            <button
              type="button"
              aria-label={`回会话里聊这件事（${plainTaskTitle(t)}）`}
              disabled={!!sending}
              onClick={() => onWriteOwn(t)}
              className="approve-act flex min-h-[56px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-5 py-3 text-center text-[16px] font-medium text-[var(--dim)] ring-1 ring-[var(--border)] disabled:opacity-60"
            >
              回会话里聊这件事…
            </button>
          </div>
          </div>
          {error && (
            <p role="alert" className="mt-2 text-sm text-[var(--red)]">
              {error}
            </p>
          )}
        </>
      )}
      <button
        type="button"
        aria-expanded={showDetail}
        aria-label={`${showDetail ? "收起" : "看看"}这件事的细节：${plainTaskTitle(t)}`}
        onClick={(e) => {
          if (showDetail) returnFocusFromCollapse(e.currentTarget);
          setShowDetail((v) => !v);
        }}
        className="mt-1 flex min-h-[48px] w-full items-center px-1 text-[15px] font-medium text-[var(--dim)] underline-offset-2 hover:underline"
      >
        {showDetail ? "收起细节" : "看细节"}
      </button>
      {pendingChoice && <HomeSubpage title="核对任务决定" nested onClose={()=>{if(!sending)setPendingChoice("")}}><section className="grp p-4 space-y-3"><p className="font-semibold">{plainTaskTitle(t)}</p><p>拟提交：{pendingChoice}</p><p className="wx3-meta">{t.owner?`负责人：${displayName(t.owner)}`:"负责人未记录"}</p>{t.acceptance&&<MarkdownText text={cleanRecordText(t.acceptance)}/>}{t.evidence&&<MarkdownText text={cleanRecordText(t.evidence)}/>}<button type="button" disabled={!!sending||!!sent} className="approve-act min-h-[48px] w-full rounded-xl bg-[var(--accent)] text-[var(--on-accent)]" onClick={async()=>{if(await choose(pendingChoice))setPendingChoice("")}}>确认提交决定</button>{error&&<p role="alert">{error}</p>}</section></HomeSubpage>}
      <div className={`approve-expand ${showDetail ? "open" : ""}`} aria-hidden={!showDetail} inert={!showDetail}>
          <div className="approve-expand-inner obs-item space-y-2 border-t border-[var(--border)] pt-3 text-[15px] leading-6 text-[var(--dim)]">
            {t.acceptance && <p>要定的是：{cleanRecordText(t.acceptance)}</p>}
            {t.evidence && <p>已经做到哪了：{cleanRecordText(t.evidence)}</p>}
            <button
              type="button"
              aria-label={`打开完整页：${plainTaskTitle(t)}`}
              onClick={() => onOpen(t)}
              className="approve-act flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
            >
              打开完整页
            </button>
          </div>
      </div>
    </div>
  );
}

function TaskChatCard({
  snap,
  t,
  now,
  decided,
  onOpen,
  onTalk,
}: {
  snap: Snapshot;
  t: Task;
  now: number;
  decided?: boolean;
  onOpen: (t: Task) => void;
  onTalk: (t: Task) => void;
}) {
  const [open, setOpen] = useState(false);
  const stale = taskStale(t, now);
  const notConnected = "暂无";
  const detailRows: { label: string; value: string }[] = [
    { label: "谁在做", value: t.owner || "还没定" },
    ...(t.dependsOn.length > 0
      ? [
          {
            label: "等谁先做完",
            value: t.dependsOn
              .map((id) => snap.tasks.find((x) => x.id === id)?.title || id)
              .join("、"),
          },
        ]
      : []),
    ...(t.acceptance ? [{ label: "要做到什么样", value: cleanRecordText(t.acceptance) }] : []),
    ...(t.evidence ? [{ label: "已经交出的", value: cleanRecordText(t.evidence) }] : []),
    ...(t.statusNote ? [{ label: "备注", value: cleanRecordText(t.statusNote) }] : []),
    { label: "代码分支", value: t.branch || notConnected },
    { label: "单独的工作间", value: t.worktree || notConnected },
    {
      label: "改过的文件",
      value:
        t.filesModified.length > 0
          ? t.filesModified.join("、")
          : notConnected,
    },
    { label: "改动大概", value: t.diffSummary || notConnected },
    { label: "预览", value: t.previewUrl || notConnected },
    {
      label: "哪条线",
      value:
        LINES.find((l) => l.id === t.line)?.name ??
        "还没按线路登记",
    },
  ].filter((r) => r.value !== notConnected);
  // Compact row: title + one plain sentence + last activity. Owner,
  // branch, worktree, notes and the raw record live in the tap-open
  // detail, so a screen holds ten-plus tasks.
  const lastMs = parseTime(t.lastActivityAt);
  return (
    <div className="obs-item px-5">
      <button
        type="button"
        aria-expanded={open}
        aria-label={`${open ? "收起" : "看看"}细节：${plainTaskTitle(t)}`}
        onClick={(e) => {
          if (open) returnFocusFromCollapse(e.currentTarget);
          setOpen((v) => !v);
        }}
        className="flex min-h-[68px] w-full items-center gap-3 py-3 text-left"
      >
        <StatusDot status={t.status} stale={stale} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[16px] font-semibold leading-6 text-[var(--text)]">
            {plainTaskTitle(t)}
          </span>
          <span className="block truncate text-sm leading-5 text-[var(--dim)]">
            {decided
              ? "你已经定了，等总指挥往下派。"
              : plainTaskSentence(t, now)}
          </span>
        </span>
        <span className="shrink-0 text-right">
          <span
            className={`block rounded-full px-2 py-0.5 text-xs font-medium ${
              (t.status === "待拍板" && !decided) || stale
                ? "bg-[var(--accent)] text-[var(--on-accent)]"
                : "bg-[var(--surface-alt)] text-[var(--dim)]"
            }`}
          >
            {decided ? "已定" : stale ? "可能卡住" : STATUS_LABEL[t.status]}
          </span>
          {lastMs !== null && (
            <span className="mt-0.5 block text-xs tabular-nums text-[var(--faint)]">
              {ageText(now - lastMs)}
            </span>
          )}
        </span>
        <span aria-hidden="true" className={`chevron shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}>
          ▾
        </span>
      </button>
      {open && (
        <div data-collapse-panel className="obs-item space-y-2 border-t border-[var(--border)] pb-4 pt-3">
          {detailRows.map((r) => (
            <p key={r.label} className="text-[15px] leading-6">
              <span className="text-[var(--faint)]">{r.label}：</span>
              <span className="break-words text-[var(--text)]">{r.value}</span>
            </p>
          ))}
          {!snap.orca.connected && (
            <p className="text-sm leading-6 text-[var(--dim)]">
              分支、工作间、改动暂无记录。
            </p>
          )}
          <div className="flex gap-2 pt-1">
            <button
              type="button"
              aria-label={`问总指挥这件事：${plainTaskTitle(t)}`}
              onClick={() => onTalk(t)}
              className="flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-3 py-2 text-sm font-semibold text-[var(--accent)]"
            >
              问总指挥
            </button>
            <button
              type="button"
              aria-label={`打开完整页：${plainTaskTitle(t)}`}
              onClick={() => onOpen(t)}
              className="flex min-h-[48px] flex-1 items-center justify-center rounded-xl bg-[var(--surface-alt)] px-3 py-2 text-sm font-medium text-[var(--text)]"
            >
              打开完整页
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

// ---------- Orca in the chat feed ----------
// Orca's own tasks as chat cards: status in plain words, branch and
// worktree, files it changed, and its report folded to a summary.
// Values are Orca's recorded ones; absent stays absent.
type OrcaTask = Snapshot["orca"]["tasks"][number];
type OrcaGate = Snapshot["orca"]["gates"][number];

const ORCA_STATUS_LABEL: Record<string, string> = {
  completed: "已做完",
  succeeded: "已做完",
  running: "正在做",
  dispatched: "已派出去",
  pending: "还没开始",
  queued: "排队等着",
  failed: "没做成",
  cancelled: "已取消",
  blocked: "卡住了",
};
const orcaStatusLabel = (s: string) =>
  ORCA_STATUS_LABEL[s] ??
  (s ? `状态没认出来（Orca 记的是 ${s}）` : "状态未记录");

function OrcaTaskCard({ t }: { t: OrcaTask }) {
  const [open, setOpen] = useState(false); const [tab,setTab]=useState("task"); const [filter,setFilter]=useState("");
  const filteredFiles = t.filesModified.filter(f=>f.toLowerCase().includes(filter.toLowerCase()));
  const fileList = useListLimit(filteredFiles.length, TOP_CARD_INITIAL);
  // 筛选一变复位展开态，不沿用旧筛选的展开件数（加速前端26）。
  const resetFiles = fileList.reset;
  useEffect(() => { resetFiles(); }, [filter, resetFiles]);
  const done = t.status === "completed" || t.outcome === "succeeded";
  return (
    <div className="obs-item rounded-[24px] bg-[var(--surface)] px-4 py-3">
      <div className="flex items-start gap-2.5">
        <span className="mt-2">
          <span
            aria-hidden="true"
            className={`block h-2 w-2 rounded-full ${done ? "" : "live-dot"}`}
            style={{ background: done ? "var(--faint)" : "var(--green)" }}
          />
        </span>
        <div className="min-w-0 flex-1">
          <p className="line-clamp-2 text-[15px] font-semibold leading-5 text-[var(--text)]">
            {t.title || "Orca 里的活"}
          </p>
          <p className="mt-0.5 text-sm leading-5 text-[var(--dim)]">
            {orcaStatusLabel(t.outcome || t.status)}
            {t.completedAt ? ` · ${clockText(t.completedAt)} 交的活` : ""}
            {t.updatedAt && !t.completedAt ? ` · 最后动静 ${clockText(t.updatedAt)}` : ""}
          </p>
        </div>
        <span className="shrink-0 rounded-full bg-[var(--surface-alt)] px-2.5 py-1 text-[13px] font-medium text-[var(--dim)]">
          Orca
        </span>
      </div>
      {(t.subject || t.branch || t.worktree || t.spec || t.body || t.diffText || t.filesModified.length > 0) && (
        <>
          <button
            type="button"
            aria-expanded={open}
            aria-label={`${open ? "收起" : "看看"} Orca 这件活的细节：${t.title}`}
            onClick={() => setOpen((v) => !v)}
            className="mt-2 flex min-h-[44px] w-full items-center justify-center rounded-xl bg-[var(--surface-alt)] px-3 py-2 text-sm font-medium text-[var(--text)]"
          >
            {open ? "收起细节" : "看看细节（派的活和回报）"}
          </button>
          {open && (
            <HomeSubpage title={t.title||"Orca 任务详情"} nested onClose={()=>setOpen(false)}><ApprovedTabs label="Orca 任务详情分类" value={tab} onChange={setTab} items={[{id:"task",label:"任务"},{id:"files",label:"文件"},{id:"diff",label:"差异"}]}/><div className="grp p-4 space-y-3">{tab==="task"&&<>
      {t.subject && (
        <div className="mt-2.5">
          <ExpandableText text={cleanRecordText(t.subject)} />
        </div>
      )}
      {(t.branch || t.worktree) && (
        <p className="mt-2 break-words text-sm leading-6 text-[var(--dim)]">
          {t.branch && (
            <>
              分支 <span className="font-medium text-[var(--text)]">{t.branch}</span>
            </>
          )}
          {t.branch && t.worktree ? " · " : ""}
          {t.worktree && <>单独的工作间 {t.worktree}</>}
        </p>
      )}
      </>}{tab==="files"&&<>
      <input aria-label="筛选改动文件" placeholder="搜索文件名" value={filter} onChange={e=>setFilter(e.target.value)} className="w-full min-h-[44px] bg-[var(--surface-alt)] rounded-lg px-3"/>
      <p className="wx3-meta">{filteredFiles.length} / {t.filesModified.length} 个文件</p>
      {t.filesModified.length > 0 && (
        <div className="mt-2.5">
          <p className="text-sm font-medium text-[var(--dim)]">
            改过的文件（{t.filesModified.length}）
          </p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {filteredFiles.slice(0, fileList.limit).map((f) => (
              <span
                key={f}
                className="max-w-full break-all rounded-lg bg-[var(--surface-alt)] px-2.5 py-1.5 text-[13px] leading-5 text-[var(--text)]"
              >
                {f}
              </span>
            ))}
          </div>
          <ListMoreFooter label="改过的文件" total={filteredFiles.length} list={fileList} />
        </div>
      )}
              </>}{tab==="task"&&<>{t.spec && (
                <div>
                  <p className="text-sm font-medium text-[var(--faint)]">派给它的活</p>
                  <ExpandableText text={cleanRecordText(t.spec)} />
                </div>
              )}
              {t.body && (
                <div>
                  <p className="text-sm font-medium text-[var(--faint)]">它的回报</p>
                  <ExpandableText text={cleanRecordText(t.body)} />
                </div>
              )}
              </>}{tab==="diff"&&<div>
                <p className="text-sm font-medium text-[var(--faint)]">
                  改动（diff）
                </p>
                {t.diffText ? (
                  <pre className="thin-scroll mt-1.5 overflow-auto rounded-xl bg-[var(--surface-alt)] p-3 text-[13px] leading-5 text-[var(--text)]">
                    {t.diffText}
                  </pre>
                ) : (
                  <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
                    工作间里现在没有没提交的改动，或者改动读不到。
                  </p>
                )}
              </div>}</div></HomeSubpage>
          )}
        </>
      )}
    </div>
  );
}

function OrcaGateCard({ gate }: { gate: OrcaGate }) {
  const { hidden, justDecided, decide, undo } = useDecisionsCtx();
  const key = orcaDecisionKey(gate.id);
  const [sending, setSending] = useState("");
  const [error, setError] = useState("");
  const chosen = justDecided[key] ?? "";
  if (!chosen && orcaGateDecided(gate, hidden)) return null;
  const choose = async (option: string) => {
    if (sending || chosen) return;
    setSending(option);
    setError("");
    try {
      await decide({
        key,
        title: gate.question.slice(0, 200),
        option,
        messageText: `【Orca 等我定的事】${gate.question} 我的决定：${option}`,
      });
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。卡还在，再点一次。`,
      );
    } finally {
      setSending("");
    }
  };
  return (
    <div className="obs-item rounded-[24px] bg-[var(--surface)] ring-1 ring-[var(--accent)] px-4 py-3">
      <p className="text-[15px] font-semibold text-[var(--text)]">
        Orca 里有件事等你定
      </p>
      <div className="mt-1.5">
        <ExpandableText text={gate.question} />
      </div>
      {chosen ? (
        <DecidedRow
          option={chosen}
          onUndo={() =>
            undo({
              key,
              altKeys: [orcaAltKey(gate.question)],
              title: gate.question.slice(0, 200),
              option: chosen,
              messageText: `【Orca 等我定的事】${gate.question} 刚才点的「${chosen}」作废，我撤销了，等我重新定。`,
            })
          }
        />
      ) : (
        <div className="mt-3 space-y-2">
          {(gate.options.length > 0 ? gate.options : ["就按这个做", "先别做"]).map(
            (option) => (
              <button
                key={option}
                type="button"
                aria-label={`决定：${option}`}
                disabled={!!sending}
                onClick={() => void choose(option)}
                className="flex min-h-[52px] w-full items-center rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-left text-base font-medium text-[var(--text)] disabled:opacity-60"
              >
                {sending === option ? `${option}（保存中…）` : option}
              </button>
            ),
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </div>
  );
}

// ---------- sessions-live / cost-live 真数据上屏 ----------
// 直读数据目录的 sessions-live.json 与 cost-live.json（服务端合并
// 进快照）。没读到就明说还没读到，不显假数；数据时刻常显，超 30
// 分钟明标已过期。编号（sessionId 等）服务端已丢弃，不露给我。
const SESSION_AGENT_LABEL: Record<string, string> = {
  "claude-code": "Claude Code",
  qoder: "Qoder",
  "qoder-cn": "Qoder CN",
  codex: "Codex",
  opencode: "OpenCode",
  zcode: "ZCode",
  "muse-activity": "Muse",
  muse: "Muse",
  gemini: "Gemini CLI",
};
const sessionAgentLabel = (a: string) => SESSION_AGENT_LABEL[a] ?? a;
const sessionStateLabel = (s: string) =>
  s === "running" || s === "active"
    ? "在干"
    : s === "unverified"
      ? "可能卡住"
    : s === "waiting"
      ? "等你"
      : s === "idle"
        ? "闲着"
        : s === "error"
          ? "出错了"
          : s || "状态未记录";

function LiveFreshLine({ iso, label, staleMin = 30 }: { iso: string; label: string; staleMin?: number }) {
  const now = useNow(30000);
  const ms = parseTime(iso);
  if (ms === null)
    return (
      <p className="text-[13px] leading-5 text-[var(--dim)]">
        {label}时刻未记录
      </p>
    );
  const age = now - ms;
  return (
    <p className="text-[13px] leading-5 tabular-nums text-[var(--dim)]">
      {label} {clockText(iso)} · {ageText(age)}
      {age > staleMin * 60 * 1000 ? " · 已过期，下面的数可能不准" : ""}
    </p>
  );
}

// 谁在干页顶部：会话实时态 + 真上下文水位。有 context-live 就按
// 真水位一行一条（已归档折叠不占首屏，闲着的折叠靠后）；只有
// sessions-live 时明标水位未连接，只显示累计用量不冒充上下文。
function SessionsLiveCard({ snap }: { snap: Snapshot }) {
  const live = snap.sessionsLive;
  const ctx = snap.contextLive;
  const [sessionTab,setSessionTab]=useState("all"); const [sessionDetail,setSessionDetail]=useState<ReactNode>(null);
  // 加速前端32：会话列表真数据59件（当前28+归档31）原全量渲染，
  // 每行带水位+详情按钮，照顶部卡口径 initial=10 限量；先按状态
  // tab 筛选再限量，标题/tab 计数全量不变，页脚 total 与筛选同源。
  const sessionVisibleTotal = ctx.generatedAt && ctx.sessions.length > 0
    ? sessionTab === "all"
      ? ctx.sessions.length
      : sessionTab === "archived"
        ? ctx.sessions.filter((s) => s.action === "archived").length
        : ctx.sessions.filter((s) => s.action !== "archived" && (sessionTab === "other" ? !["running", "active", "waiting", "idle"].includes(s.state) : sessionTab === "running" ? s.state === "running" || s.state === "active" : s.state === sessionTab)).length
    : live.sessions.filter((s) => sessionTab === "all" || (sessionTab === "other" ? !["running", "waiting", "idle"].includes(s.state) : s.state === sessionTab)).length;
  const sessionList = useListLimit(sessionVisibleTotal, TOP_CARD_INITIAL);
  if (!live.generatedAt && !ctx.generatedAt) {
    return (
      <section aria-label="会话实时态" className="grp px-5 py-4">
        <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
          暂无会话数据
        </p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          下面按活动记录统计人数。
        </p>
      </section>
    );
  }
  const stateSpan = (state: string) => (
    <span
      className={
        state === "running"
          ? "shrink-0 font-semibold text-[var(--green)]"
          : state === "waiting"
            ? "shrink-0 font-semibold text-[var(--amber)]"
            : state === "error"
              ? "shrink-0 font-semibold text-[var(--red)]"
              : "shrink-0 text-[var(--dim)]"
      }
    >
      {sessionStateLabel(state)}
    </span>
  );
  if (ctx.generatedAt && ctx.sessions.length > 0) {
    const archived = ctx.sessions.filter((s) => s.action === "archived");
    const current = ctx.sessions.filter((s) => s.action !== "archived");
    const primary = current.filter(
      (s) =>
        s.state !== "idle" ||
        s.overLine ||
        s.action === "queued" ||
        s.action === "compact-pending" ||
        s.action === "compacting" ||
        s.action === "approval" ||
        s.action === "awaiting-approval",
    );
    const idle = current.filter((s) => !primary.includes(s));
    const running = current.filter((s) => s.state === "running" || s.state === "active").length;
    const over = current.filter((s) => s.overLine).length;
    const row = (s: ContextSession, i: number) => (
      <li
        key={`${s.agent}-${s.sessionId || s.title}-${i}`}
        className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 py-2 text-[14px] leading-5"
      >
        <span className="shrink-0 font-semibold text-[var(--text)]">
          {sessionAgentLabel(s.agent)}
        </span>
        <span className="min-w-0 flex-1 text-[var(--text)]">
          {s.title || "（没标题）"}
          {s.model ? (
            <span className="text-[var(--dim)]"> · {s.model}</span>
          ) : null}
        </span>
        {stateSpan(s.state)}
        {s.lastActivityAt && (
          <span className="shrink-0 tabular-nums text-[12px] text-[var(--dim)]">
            {listTimeLabel(s.lastActivityAt)}
          </span>
        )}
        <span className="w-full">
          <ContextWaterLine s={s} autoCompact={ctx.policy.autoCompact} /><button type="button" className="min-h-[44px] text-[var(--accent)] text-sm" onClick={()=>setSessionDetail(<><p>{sessionAgentLabel(s.agent)} · {s.title}</p><DetailLine label="状态" value={sessionStateLabel(s.state)}/><ContextWaterLine s={s} autoCompact={ctx.policy.autoCompact}/></>)}>会话详情 ›</button>
        </span>
      </li>
    );
    return (
      <section aria-label="会话实时态" className="grp px-5 py-4">
        <p className="text-[17px] font-bold leading-6 text-[var(--text)]">
          {current.length} 个会话 · {running} 在干
          {over > 0 ? ` · ${over} 过提醒线` : ""}
          {archived.length > 0 ? ` · ${archived.length} 已归档` : ""}
          {ctx.sessionsTruncated > 0 ? ` · 还有 ${ctx.sessionsTruncated} 条水位没显示` : ""}
        </p>
        {current.some((s) => s.contextTokens < 0) && (
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
            其中 {current.filter((s) => s.contextTokens < 0).length} 条读不到当前水位，原因写在各自那一行，不编数字。
          </p>
        )}
        <div className="mt-1">
          <LiveFreshLine iso={ctx.generatedAt} label="水位数据" staleMin={3} />
        </div>
        {/* 逐席水位 (2026-12-18 水位B): 14 席逐席显示, 有归属会话给真值+
            活动时间, 读不到明标原因, 不拿 0/空白/同平台会话冒充本席。 */}
        <div className="mt-3" aria-label="逐席水位">
          <p className="text-[15px] font-semibold leading-6 text-[var(--text)]">
            {(ctx.seats?.length ?? 0) > 0
              ? `${ctx.seats.length} 席水位 · ${ctx.seats.filter((s: any) => s.contextTokens >= 0).length} 席有真值 · ${ctx.seats.filter((s: any) => s.contextTokens < 0).length} 席读不到（原因逐席写明）`
              : "逐席水位读不到"}
          </p>
          {ctx.seatsReadError ? (
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--amber)]">{ctx.seatsReadError}</p>
          ) : (
            <ul className="grp-divide">
              {(ctx.seats ?? []).map((s: any) => (
                <li key={s.seatId || s.name} className="py-2 text-[14px] leading-5">
                  <span className="font-semibold text-[var(--text)]">{s.name}</span>
                  <span className="text-[var(--dim)]"> · {s.fn}{s.channel ? ` · ${s.channel}` : ""}</span>
                  <span className="block tabular-nums text-[13px] leading-5 text-[var(--dim)]">
                    {s.contextTokens >= 0
                      ? `${fmtTokens(s.contextTokens)}${s.windowTokens > 0 ? ` / ${fmtTokens(s.windowTokens)}` : ""} token${s.usedPct >= 0 ? ` · ${Math.round(s.usedPct * 10) / 10}%` : " · 窗口未知，占比算不出"}${s.contextEstimated ? " · 占比反推估算" : ""}${s.lastActivityAt ? ` · 最后活动 ${listTimeLabel(s.lastActivityAt)}` : ""}${s.source ? ` · ${s.source}` : ""}`
                      : `读不到当前水位：${s.reasonText || "采集器没给出读数"}`}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <ApprovedTabs label="会话状态" value={sessionTab} onChange={(v)=>{setSessionTab(v);sessionList.reset();}} items={[{id:"all",label:`全部 ${current.length+archived.length}`},{id:"running",label:`运行 ${running}`},{id:"waiting",label:`等待 ${current.filter(s=>s.state==="waiting").length}`},{id:"idle",label:`空闲 ${current.filter(s=>s.state==="idle").length}`},{id:"archived",label:`归档 ${archived.length}`},{id:"other",label:"其他"}]}/><ul className="grp-divide">{(sessionTab==="all"?[...primary,...idle,...archived]:sessionTab==="archived"?archived:current.filter(s=>sessionTab==="other"?!["running","active","waiting","idle"].includes(s.state):sessionTab==="running"?(s.state==="running"||s.state==="active"):s.state===sessionTab)).slice(0,sessionList.limit).map(row)}</ul><ListMoreFooter label="会话列表" total={sessionVisibleTotal} list={sessionList} /><BottomSheet open={!!sessionDetail} title="会话详情" onClose={()=>setSessionDetail(null)}>{sessionDetail}</BottomSheet>
      </section>
    );
  }
  const active = live.sessions.filter((s) => s.state !== "idle");
  const idle = live.sessions.filter((s) => s.state === "idle");
  const row = (s: Snapshot["sessionsLive"]["sessions"][number], i: number) => (
    <li
      key={`${s.agent}-${s.title}-${i}`}
      className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 py-2 text-[14px] leading-5"
    >
      <span className="shrink-0 font-semibold text-[var(--text)]">
        {sessionAgentLabel(s.agent)}
      </span>
      <span className="min-w-0 flex-1 text-[var(--text)]">
        {s.title || "（没标题）"}
        {s.model ? (
          <span className="text-[var(--dim)]"> · {s.model}</span>
        ) : null}
      </span>
      {stateSpan(s.state)}
      {s.lastActivityAt && (
        <span className="shrink-0 tabular-nums text-[12px] text-[var(--dim)]">
          {listTimeLabel(s.lastActivityAt)}
        </span>
      )}
      <span className="w-full">
        <WaterLine total={s.tokens.total} /><button type="button" className="min-h-[44px] text-[var(--accent)] text-sm" onClick={()=>setSessionDetail(<><p>{sessionAgentLabel(s.agent)} · {s.title}</p><DetailLine label="状态" value={sessionStateLabel(s.state)}/><WaterLine total={s.tokens.total}/></>)}>会话详情 ›</button>
      </span>
    </li>
  );
  return (
    <section aria-label="会话实时态" className="grp px-5 py-4">
      <p className="text-[17px] font-bold leading-6 text-[var(--text)]">
        {live.counts.sessions} 个会话 · {live.counts.running} 在干 ·{" "}
        {live.counts.waitingForYou ?? live.counts.waiting} 件事等你
      </p>
      {live.byAgent.length > 0 && (
        <p className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
          {live.byAgent.map((b) => (
            <span key={b.agent}>
              {sessionAgentLabel(b.agent)} {b.count}
            </span>
          ))}
        </p>
      )}
      <div className="mt-1">
        <LiveFreshLine iso={live.generatedAt} label="会话数据" />
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--amber)]">
        {ctx.readError || (ctx.generatedAt ? "水位数据到了但一条会话水位都没有，下面是会话累计用量，不是当前上下文。" : "上下文水位暂无数据，下面是会话累计用量。")}
      </p>
      <ApprovedTabs label="会话状态" value={sessionTab} onChange={(v)=>{setSessionTab(v);sessionList.reset();}} items={[{id:"all",label:`全部 ${live.sessions.length}`},{id:"running",label:`运行 ${live.sessions.filter(s=>s.state==="running").length}`},{id:"waiting",label:`等待 ${live.sessions.filter(s=>s.state==="waiting").length}`},{id:"idle",label:`空闲 ${idle.length}`},{id:"other",label:"其他"}]}/><ul className="grp-divide">{live.sessions.filter(s=>sessionTab==="all"||(sessionTab==="other"?!["running","waiting","idle"].includes(s.state):s.state===sessionTab)).slice(0,sessionList.limit).map(row)}</ul><ListMoreFooter label="会话列表" total={sessionVisibleTotal} list={sessionList} /><BottomSheet open={!!sessionDetail} title="会话详情" onClose={()=>setSessionDetail(null)}>{sessionDetail}</BottomSheet>
    </section>
  );
}

// 费用页：cost-live 按人真口径。真账有数按人列金额；真账为空如实
// 说按人费用还没账 + verdict 人话 + 活动量（明标活动量不等于
// 费用），不把活动量算成钱、不显假 0 元。
function CostLiveCard({ snap }: { snap: Snapshot }) {
  const live = snap.costLive;
  if (!live.generatedAt) {
    return (
      <section aria-label="按人费用" className="grp px-5 py-4">
        <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">
          按人费用
        </h3>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          暂无按人费用，下面是按模型费用。
        </p>
      </section>
    );
  }
  const topActivity = live.activity.byPerson.slice(0, 8);
  return (
    <section aria-label="按人费用" className="grp px-5 py-4">
      <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">
        "按人费用"
      </h3>
      <div className="mt-1">
        <LiveFreshLine iso={live.generatedAt} label="费用数据" />
      </div>
      {live.byPerson.length > 0 ? (
        <ul className="grp-divide mt-2 border-t border-[var(--border)]">
          {live.byPerson.map((p) => (
            <li
              key={p.name}
              className="flex items-baseline gap-x-2 py-2 text-[15px] leading-6"
            >
              <span className="min-w-0 flex-1 font-medium text-[var(--text)]">
                {p.name}
              </span>
              <span className="shrink-0 tabular-nums text-[var(--text)]">
                ${p.usd.toFixed(2)}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <>
          {live.verdict && (
            <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
              {live.verdict}
            </p>
          )}
          <p className="mt-1 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
            共 {live.ledgerRows} 笔 · 活动量共 {live.activity.totalMessages}{" "}
            条消息
          </p>
          {topActivity.length > 0 && (
            <ul className="grp-divide mt-2 border-t border-[var(--border)]">
              {topActivity.map((p) => (
                <li
                  key={p.name}
                  className="flex items-baseline gap-x-2 py-2 text-[15px] leading-6"
                >
                  <span className="min-w-0 flex-1 font-medium text-[var(--text)]">
                    {p.name}
                  </span>
                  <span className="shrink-0 tabular-nums text-[var(--dim)]">
                    {p.messages} 条消息
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}

// Orca 状态卡（谁在干/任务页首屏）：六线真派活一行一线，中文名 +
// 状态 + 完成时刻，标读取时刻，过期明标。编号不露。
function OrcaStatusCard({ snap }: { snap: Snapshot }) {
  const now = useNow(30000);
  const orca = snap.orca;
  if (!orca.connected) return null;
  // 六线优先用 orca-live.json 的 sixLines 原样（名字/状态/完成时刻
  // 都是文件里的真值）；文件没读到才退回按任务推导。
  const liveRows = orca.sixLines.map((l) => ({
    id: l.line || l.name,
    name: l.name || l.line,
    done: l.status === "completed" || l.status === "succeeded",
    status: orcaStatusLabel(l.status),
    at: l.completedAt,
  }));
  const rows = liveRows.length > 0 ? liveRows : LINES.map((line) => {
    const lineTasks = orca.tasks.filter((t) => t.line === line.id);
    const done = lineTasks
      .filter((t) => t.status === "completed" || t.status === "succeeded")
      .sort(
        (a, b) =>
          (parseTime(b.completedAt) ?? 0) - (parseTime(a.completedAt) ?? 0),
      )[0];
    const latest = done ?? lineTasks[0];
    return {
      id: line.id,
      name: latest?.lineName || line.name,
      done: !!done,
      status: latest ? orcaStatusLabel(latest.status) : "还没派过活",
      at: done?.completedAt ?? "",
    };
  });
  const doneCount = rows.filter((r) => r.done).length;
  // 卡上的时刻/服务状态以 orca-live.json 为准（liveReadAt /
  // liveServerRunning），文件没读到才退回直读记录。
  const cardReadAt = orca.liveReadAt || orca.readAt;
  const cardServerRunning = orca.liveServerRunning ?? orca.serverRunning;
  const readMs = parseTime(cardReadAt);
  const stale = readMs !== null && now - readMs > 30 * 60 * 1000;
  const serverText =
    cardServerRunning === true
      ? "服务在跑"
      : cardServerRunning === false
        ? "服务没在跑，按需启停"
        : "服务状态未记录";
  const headline =
    doneCount === rows.length
      ? `派活通道六条线都通 · ${serverText}`
      : `派活通道 ${doneCount}/${rows.length} 条线已通 · ${serverText}`;
  const timeText = (iso: string) => {
    const ms = parseTime(iso);
    if (ms === null) return "";
    return new Date(ms).toLocaleTimeString("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  };
  return (
    <section aria-label="Orca 状态" className="grp px-5 py-4">
      <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span
          aria-hidden="true"
          className={`h-2.5 w-2.5 shrink-0 rounded-full ${cardServerRunning ? "bg-[var(--green)] live-dot" : "bg-[var(--faint)]"}`}
        />
        <span className="text-[16px] font-semibold leading-6 text-[var(--text)]">
          {headline}
        </span>
      </p>
      <ul className="mt-2 space-y-1">
        {rows.map((r) => (
          <li
            key={r.id}
            className="flex flex-wrap items-baseline gap-x-2 text-[15px] leading-6"
          >
            <span className="min-w-0 flex-1 font-medium text-[var(--text)]">
              {r.name}
            </span>
            <span className={r.done ? "text-[var(--green)]" : "text-[var(--dim)]"}>
              {r.done ? "已完成" : r.status}
            </span>
            {r.at && (
              <span className="tabular-nums text-[var(--dim)]">{timeText(r.at)}</span>
            )}
          </li>
        ))}
      </ul>
      <p className="mt-2 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
        {readMs !== null
          ? `通道状态读于 ${clockText(cardReadAt)} · ${ageText(now - readMs)}${stale ? " · 已过期，下面的状态可能不准" : ""}`
          : "通道状态读取时刻未记录"}
        {" · 这是统筹的派活通道, 不用你管"}
      </p>
    </section>
  );
}

// ---------- 多集群线路 / Orca 功能 / Git 标准 / 工程制度 ----------
// Institution (工程制度.md, 2026-12-14): six fixed lines, Orca as the
// execution layer, git standards visible, everything inside the chat
// feed as folded cards. Every number here is a real reading (task pool,
// Orca's own db, git itself); anything not connected says 未连接.
type GitRepo = Snapshot["git"]["repos"][number];

const LINES: {
  id: string;
  name: string;
  desc: string;
  gitKey: string;
  gitNote: string;
}[] = [
  {
    id: "main-project",
    name: "主线",
    desc: "游戏本体",
    gitKey: "main-project-copy",
    gitNote: "工作副本还不是 git 仓，建仓前按制度用文件租约加备份，建仓后再迁 Orca 的单独工作间。",
  },
  { id: "egi", name: "表达智能", desc: "模型自己创造交互", gitKey: "", gitNote: "" },
  { id: "k3", name: "表达内核", desc: "生成和传输的内核", gitKey: "", gitNote: "" },
  {
    id: "stream",
    name: "流式界面编译器",
    desc: "边生成边出界面，两边同时研发",
    gitKey: "",
    gitNote: "",
  },
  {
    id: "console",
    name: "工程控制台",
    desc: "你现在看的这个",
    gitKey: "console",
    gitNote: "控制台目录还不是 git 仓，改动靠构建和存档留底。",
  },
  {
    id: "infra",
    name: "基础设施",
    desc: "Orca、工具和通道",
    gitKey: "infra",
    gitNote: "",
  },
];

function FoldRow({
  title,
  badge,
  summary,
  children,
  page = false,
}: {
  title: string;
  badge?: string;
  summary: string;
  children: ReactNode;
  page?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border-t border-[var(--border)] first:border-t-0">
      <button
        type="button"
        aria-expanded={open}
        aria-label={`${open ? "收起" : "点开看"}：${title}`}
        onClick={(e) => {
          if (open && !page) returnFocusFromCollapse(e.currentTarget);
          setOpen((v) => !v);
        }}
        className="flex min-h-[48px] w-full items-center gap-2 py-2 text-left"
      >
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-baseline gap-x-2">
            <span className="text-[15px] font-semibold leading-5 text-[var(--text)]">
              {title}
            </span>
            {badge && (
              <span className="rounded-full bg-[var(--surface-alt)] px-1.5 py-px text-xs font-medium text-[var(--dim)]">
                {badge}
              </span>
            )}
          </span>
          <span className="mt-0.5 block text-sm leading-5 text-[var(--dim)]">
            {summary}
          </span>
        </span>
        <span aria-hidden="true" className="shrink-0 text-[var(--faint)]">
          {page?"›":open ? "▴" : "▾"}
        </span>
      </button>
      {open && (page?<HomeSubpage title={title} nested onClose={()=>setOpen(false)}>{children}</HomeSubpage>:<div data-collapse-panel className="obs-item pb-3">{children}</div>)}
    </div>
  );
}

function DetailLine({ label, value }: { label: string; value: string }) {
  return (
    <p className="text-sm leading-5">
      <span className="text-[var(--faint)]">{label}：</span>
      <span className="break-words text-[var(--text)]">{value}</span>
    </p>
  );
}

function gitShort(repo: GitRepo | undefined): string {
  if (!repo) return "暂无";
  if (!repo.exists) return "目录读不到";
  if (!repo.isRepo) return "还不是 git 仓";
  const dirty =
    repo.dirty < 0
      ? "改动数读不到"
      : repo.dirty === 0
        ? "没有没提交的改动"
        : `${repo.dirty} 个文件改了还没提交`;
  return `git 仓，分支 ${repo.branch || "未记录"}，${dirty}`;
}

function LinesSection({
  snap,
  now,
  onOpenTask,
  onGoTasks,
}: {
  snap: Snapshot;
  now: number;
  onOpenTask: (t: Task) => void;
  onGoTasks: () => void;
}) {
  const [selected,setSelected]=useState("");
  const { hidden: decidedHidden } = useDecisionsCtx();
  const unassigned = snap.tasks.filter(
    (t) => !LINES.some((l) => l.id === t.line),
  );
  return (
    <section
      aria-label="六条线路"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">六条线路</h2>
      <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
        按工程制度，一条线一个集群：任务、分支、单独的工作间都归到线里。点开一条看它的任务和
        Git 状态。
      </p>
      <div className="mt-2">
        {LINES.map((line) => {
          const tasks = snap.tasks.filter((t) => t.line === line.id);
          const done = tasks.filter((t) => t.status === "DONE").length;
          const gates = openGates(tasks, decidedHidden).length;
          const running = tasks.filter(
            (t) => taskGroup(t, now) === "running",
          ).length;
          const repo = line.gitKey
            ? snap.git.repos.find((r) => r.key === line.gitKey)
            : undefined;
          const summary =
            tasks.length === 0
              ? `还没任务登记到这条线。${line.gitKey ? gitShort(repo) + "。" : "还没登记 git 仓。"}`
              : `${tasks.length} 件任务，做完 ${done} 件${running > 0 ? `，正在做 ${running} 件` : ""}${gates > 0 ? `，${gates} 件等你拍板` : ""}。${line.gitKey ? gitShort(repo) + "。" : ""}`;
          return (
            <div key={line.id} className="border-b border-[var(--border)] py-2"><button type="button" aria-label={`查看线路 ${line.name}`} onClick={()=>setSelected(line.id)} className="w-full min-h-[48px] text-left"><div className="flex items-center gap-2"><b className="min-w-0 flex-1">{line.name}</b><span className="tabular-nums text-sm">{done}/{tasks.length} · {tasks.length?Math.round(done/tasks.length*100)+"%":"无任务"}</span><span>›</span></div><div style={{height:7,margin:"6px 0",borderRadius:4,background:"var(--surface-alt)",overflow:"hidden"}}><div style={{height:"100%",width:`${tasks.length?done/tasks.length*100:0}%`,background:"var(--accent)",transition:"width .2s"}}/></div><p className="wx3-meta">{summary}</p></button>{selected===line.id&&<HomeSubpage title={line.name} onClose={()=>setSelected("")} nested><p>{line.desc}</p>
              <div className="space-y-1.5">
                <DetailLine
                  label="任务怎么起名"
                  value="按「线路-序号-短名」起名，编号只在内部用"
                />
                <DetailLine
                  label="分支怎么起名"
                  value="分支按「task/线路/序号-短名」起名，单独的工作间同名；做完合回主干或本线分支"
                />
                <DetailLine
                  label="Orca 里"
                  value="一条线一个 Run，Run 里任务带先后依赖，依赖没做完不派活"
                />
                {line.gitKey ? (
                  <>
                    <DetailLine
                      label="Git 状态"
                      value={
                        repo
                          ? `${repo.name}（${repo.pathLabel}）：${gitShort(repo)}`
                          : "暂无"
                      }
                    />
                    {repo?.isRepo && repo.lastCommit && (
                      <DetailLine label="最近一次提交" value={repo.lastCommit} />
                    )}
                    {line.gitNote && (
                      <DetailLine label="说明" value={line.gitNote} />
                    )}
                  </>
                ) : (
                  <DetailLine
                    label="Git 状态"
                    value="暂无仓库记录"
                  />
                )}
              </div>
              {tasks.length > 0 ? (
                <div className="mt-3 space-y-2">
                  {tasks.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      aria-label={`打开任务：${plainTaskTitle(t)}`}
                      onClick={() => onOpenTask(t)}
                      className="flex min-h-[48px] w-full items-center gap-2 rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-left"
                    >
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[15px] font-medium text-[var(--text)]">
                          {plainTaskTitle(t)}
                        </span>
                        <span className="block text-sm text-[var(--dim)]">
                          {plainTaskSentence(t, now)}
                        </span>
                      </span>
                      <span className="shrink-0 text-sm text-[var(--faint)]">
                        {STATUS_LABEL[t.status]}
                      </span>
                    </button>
                  ))}

                </div>
              ) : (
                <p className="mt-2 text-[15px] leading-6 text-[var(--dim)]">
                  暂无任务。
                </p>
              )}
            </HomeSubpage>}</div>
          );
        })}
        {unassigned.length > 0 && (
          <FoldRow
            title="还没分线的旧任务"
            badge={`${unassigned.length} 件`}
            summary={`${unassigned.length} 件任务还没分线。`}
          >
            <p className="text-[15px] leading-6 text-[var(--dim)]">
              这些任务都在任务页里，状态照常看。以后新派的活会登记到线，旧的由总指挥逐步补登记。
            </p>
            <button
              type="button"
              onClick={onGoTasks}
              className="mt-3 flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
            >
              看全部任务
            </button>
          </FoldRow>
        )}
      </div>
    </section>
  );
}

function ApprovedOrcaDetail({active,title,badge,summary,children}:{active:boolean;title:string;badge?:string;summary:string;children:ReactNode}){return <div hidden={!active} className="space-y-2 border-t border-[var(--border)] pt-3"><div className="flex items-center justify-between gap-2"><strong>{title}</strong><span className="text-xs text-[var(--dim)]">{badge}</span></div><p className="text-sm text-[var(--dim)]">{summary}</p>{children}</div>}
function OrcaFeaturesSection({
  snap,
  onCompose,
}: {
  snap: Snapshot;
  onCompose: (text: string) => void;
}) {
  const [section,setSection]=useState("0"); const [diffId,setDiffId]=useState("");
  const { hidden: decidedHidden } = useDecisionsCtx();
  const orca = snap.orca;
  const openGates = orca.gates.filter(
    (g) => g.status !== "resolved" && !orcaGateDecided(g, decidedHidden),
  ).length;
  const gitWorktrees = snap.git.repos.flatMap((r) =>
    r.worktrees.map((w) => ({ repo: r.name, ...w })),
  );
  // Orca's own task records carry their worktree even when the git
  // reading is older/absent; merge both, dedupe by path.
  const worktrees = [...gitWorktrees];
  for (const t of orca.tasks) {
    if (
      t.worktree &&
      !worktrees.some(
        (w) => w.pathLabel === t.worktree || t.worktree.endsWith(w.pathLabel.replace(/^~/, "")),
      )
    ) {
      worktrees.push({
        repo: "Orca",
        pathLabel: t.worktree,
        branch: t.branch,
        head: "",
        dirty: t.filesModified.length > 0 ? t.filesModified.length : -1,
      });
    }
  }
  const withDiff = orca.tasks.filter((t) => t.diffText);
  const previews = snap.tasks.filter((t) => t.previewUrl);
  const diffFileTasks = orca.tasks.filter((t) => t.filesModified.length > 0);
  // 手机 orca 功能子列表限量（加速前端26）：页签 hidden 仍挂 DOM，
  // 工作间/改动行/差异按钮/预览各初始10，计数徽标全量不藏件。
  const worktreeList = useListLimit(worktrees.length, TOP_CARD_INITIAL);
  const diffFileList = useListLimit(diffFileTasks.length, TOP_CARD_INITIAL);
  const diffBtnList = useListLimit(withDiff.length, TOP_CARD_INITIAL);
  const previewList = useListLimit(previews.length, TOP_CARD_INITIAL);
  const serverText =
    orca.serverRunning === true
      ? "Orca 服务现在开着"
      : orca.serverRunning === false
        ? "Orca 服务现在没开，这是正常的：按需启停，派活前才起，闲时不占内存"
        : "未连接";
  return (
    <section
      aria-label="Orca 功能"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">Orca 功能</h2>
      <p className="mt-1 text-sm leading-5 text-[var(--dim)]">
        {orca.connected
          ? `已连接${orca.readAt ? `，数据读于 ${clockText(orca.readAt)}` : ""}。${serverText}。`
          : "Orca 是干活的执行层，控制台是给你看的这一层。"}
      </p>
      <div className="mt-2 space-y-3"><ApprovedTabs label="Orca 工作视图" items={[{"id": "0", "label": "编排"}, {"id": "1", "label": "工作间"}, {"id": "2", "label": "差异"}, {"id": "3", "label": "终端"}, {"id": "4", "label": "预览"}, {"id": "5", "label": "状态"}]} value={section} onChange={setSection}/><div className="grid grid-cols-3 gap-2 text-center text-sm"><button className="min-h-[48px]" onClick={()=>setSection("1")}><b className="block text-lg">{worktrees.length||(!orca.connected?"—":0)}</b>工作间</button><button className="min-h-[48px]" onClick={()=>setSection("2")}><b className="block text-lg">{withDiff.length||(!orca.connected?"—":0)}</b>有差异任务</button><button className="min-h-[48px]" onClick={()=>setSection("4")}><b className="block text-lg">{previews.length}</b>预览</button></div>
        <ApprovedOrcaDetail active={section==="0"}
          title="编排派活"
          badge={orca.connected ? "已连接" : "未连接"}
          summary={
            orca.connected
              ? `${orca.runCount >= 0 ? `${orca.runCount} 个 Run，` : ""}${orca.tasks.length} 件活${openGates > 0 ? `，${openGates} 件等你定` : "，没有等你定的"}。`
              : "Orca 的编排记录还读不到，派活状态暂时看不到。"
          }
        >
          <div className="space-y-1.5">
            <DetailLine
              label="怎么派"
              value="一条线一个任务组，任务带先后依赖；做完回报结论和改动。"
            />
            <DetailLine
              label="决策门"
              value="产品决定、花钱、不可逆的事停下来等你拍板，选项就在聊天里点"
            />
            {orca.messageCount >= 0 && (
              <DetailLine
                label="Orca 里的往来记录"
                value={`${orca.messageCount} 条`}
              />
            )}
            {!orca.connected && orca.note && (
              <DetailLine label="现在" value={orca.note} />
            )}
          </div>
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="1"}
          title="单独的工作间（worktree）"
          badge={worktrees.length > 0 ? `${worktrees.length} 个` : "暂无"}
          summary={
            worktrees.length > 0
              ? `现在有 ${worktrees.length} 个工作间${worktrees.some((w) => w.branch) ? `（${worktrees.map((w) => w.branch).filter(Boolean).join("、")}）` : ""}，每件活在自己的工作间里改。`
              : "暂时没有工作间记录。"
          }
        >
          <div className="space-y-1.5">
            {worktrees.slice(0, worktreeList.limit).map((w) => (
              <DetailLine
                key={`${w.repo}-${w.pathLabel}`}
                label={w.branch || "没分支名"}
                value={`${w.pathLabel}，${
                  w.dirty < 0
                    ? "改动数读不到"
                    : w.dirty === 0
                      ? "没有没提交的改动"
                      : `${w.dirty} 个文件改了还没提交`
                }`}
              />
            ))}
            <ListMoreFooter label="工作间" total={worktrees.length} list={worktreeList} />
            <DetailLine
              label="规矩"
              value="每件活一个工作间加一条分支，不许多路改同一个目录；活完就删工作间和已合并的分支"
            />
          </div>
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="2"}
          title="改动审查和批注（diff）"
          badge={withDiff.length > 0 ? "能看能批" : "现在没改动可看"}
          summary={
            withDiff.length > 0
              ? `${withDiff.length} 件活有改动（${withDiff.flatMap((t) => t.filesModified).slice(0, 3).join("、") || "见卡片"}），点开上面的 Orca 卡片看 diff。`
              : "现在没有没提交的改动可看；有改动时会在 Orca 卡片里出现。"
          }
        >
          <div className="space-y-1.5">
            <DetailLine
              label="怎么批"
              value="批注经总指挥转给干活的人，处理完回复回到聊天里"
            />
            {diffFileTasks.slice(0, diffFileList.limit).map((t) => (
                <DetailLine
                  key={t.id}
                  label={t.title || "Orca 里的活"}
                  value={`改过 ${t.filesModified.join("、")}`}
                />
              ))}
          </div>
          <ListMoreFooter label="改过文件的活" total={diffFileTasks.length} list={diffFileList} />
          <div className="grp-divide">{withDiff.slice(0, diffBtnList.limit).map(t=><button key={t.id} className="min-h-[48px] w-full text-left text-[var(--accent)]" onClick={()=>setDiffId(t.id)}>{t.title||t.id} · 查看差异 ›</button>)}</div>
          <ListMoreFooter label="有差异的活" total={withDiff.length} list={diffBtnList} /><BottomSheet open={!!diffId} title="文件差异" onClose={()=>setDiffId("")}><pre className="whitespace-pre-wrap break-all text-xs leading-5">{withDiff.find(t=>t.id===diffId)?.diffText||"无差异记录"}</pre></BottomSheet>
          <button
            type="button"
            aria-label="给 Orca 的改动写批注"
            onClick={() =>
              onCompose(
                `【Orca 改动批注${orca.tasks[0] ? ` · ${orca.tasks[0].title}` : ""}】我的意见：`,
              )
            }
            className="mt-3 flex min-h-[48px] w-full items-center justify-center rounded-2xl ring-1 ring-[var(--accent)] px-4 py-3 text-[15px] font-semibold text-[var(--accent)]"
          >
            写批注给总指挥转派
          </button>
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="3"}
          title="终端"
          badge={orca.terminalCount >= 0 ? `${orca.terminalCount} 条记录` : "暂无记录"}
          summary={
            orca.terminalCount >= 0
              ? `Orca 里有 ${orca.terminalCount} 条终端记录。服务版没有实时画面，干活的人说什么看聊天回报。`
              : "暂时没有终端记录；服务版没有实时画面，干活的人说什么看聊天回报。"
          }
        >
          <DetailLine
            label="为什么"
            value="这台机器上装的是 Orca 服务版，没有图形窗格；干活的人在说什么，看聊天里的消息和回报。视觉验收走截图。"
          />
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="4"}
          title="预览"
          badge={previews.length > 0 ? `${previews.length} 个能看` : "暂无预览"}
          summary={
            previews.length > 0
              ? `${previews.length} 件任务带预览地址，点开任务就能看。`
              : "暂无预览。"
          }
        >
          {previews.length > 0 ? (
            <div className="space-y-2">
              {previews.slice(0, previewList.limit).map((t) => (
                <a
                  key={t.id}
                  href={t.previewUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="flex min-h-[48px] items-center rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-[15px] font-medium text-[var(--text)]"
                >
                  {plainTaskTitle(t)} 的预览
                </a>
              ))}
              <ListMoreFooter label="预览" total={previews.length} list={previewList} />
            </div>
          ) : (
            <DetailLine
              label="以后"
              value="有预览地址的任务会出现在这里"
            />
          )}
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="5"}
          title="状态出口"
          badge={orca.connected ? "已连接" : "未连接"}
          summary={`${serverText}。`}
        >
          <div className="space-y-1.5">
            <DetailLine
              label="数据从哪来"
              value={
                orca.connected
                  ? `直接读 Orca 自己的编排记录${orca.readAt ? `，这次读于 ${clockText(orca.readAt)}` : ""}；不靠谁自述在跑`
                  : "Orca 记录还读不到，分支和改动暂时看不到"
              }
            />
            <DetailLine
              label="版本和规矩"
              value="制度钉 v1.4.309 服务版，只绑本机、不开公网、限堆 256MB；启动约 45 秒，适合批量派活"
            />
            <DetailLine
              label="卡住怎么算"
              value="10 分钟内有活动才算在干；10–30 分钟标可能卡住；超 30 分钟是已停/旧记录，不算在干"
            />
          </div>
        </ApprovedOrcaDetail>
      </div>
    </section>
  );
}

function GitSection({ snap }: { snap: Snapshot }) {
  const [gitTab,setGitTab]=useState("branch"); const repos = snap.git.repos;
  const gitRepos = repos.filter((r) => r.isRepo);
  const nonRepos = repos.filter((r) => r.exists && !r.isRepo);
  const unmerged = gitRepos.flatMap((r) =>
    r.unmerged.map((b) => ({ repo: r.name, branch: b })),
  );
  const worktreeBranches = new Set(
    gitRepos.flatMap((r) => r.worktrees.map((w) => w.branch)),
  );
  const cleanable = gitRepos.flatMap((r) =>
    r.branches
      .filter(
        (b) =>
          b !== r.branch &&
          !r.unmerged.includes(b) &&
          !worktreeBranches.has(b),
      )
      .map((b) => ({ repo: r.name, branch: b })),
  );
  const dirtyWorktrees = gitRepos.flatMap((r) =>
    r.worktrees
      .filter((w) => w.dirty > 0)
      .map((w) => ({ repo: r.name, ...w })),
  );
  return (
    <section
      aria-label="Git 标准"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">Git 标准</h2>
      <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
        分支、工作间、合并、回滚、清理，状态都是刚从 git
        本身读的{snap.git.readAt ? `（${clockText(snap.git.readAt)}）` : ""}。
      </p>
      <ApprovedTabs label="Git 状态分类" value={gitTab} onChange={setGitTab} items={[{id:"branch",label:"分支"},{id:"work",label:"工作间"},{id:"maint",label:"维护"}]}/>
      {gitTab==="branch"&&<div className="space-y-3">{gitRepos.map(r=><div key={r.key} style={{borderBottom:"1px solid var(--border)",padding:"10px 0"}}><b>{r.name}</b><p className="wx3-meta">当前分支：{r.branch||"未记录"}</p>{r.branches.map(b=><div key={b} style={{display:"flex",alignItems:"center",gap:8,padding:"5px 0"}}><span style={{width:8,height:8,borderRadius:8,background:b===r.branch?"var(--accent)":"var(--dim)"}}/><span style={{flex:1,overflowWrap:"anywhere"}}>{b}</span><small>{b===r.branch?"当前":r.unmerged.includes(b)?"待合并":"未列入待合并"}</small></div>)}</div>)}          <div className="space-y-1.5">
            {repos.map((r) => (
              <DetailLine
                key={r.key}
                label={r.name}
                value={
                  !r.exists
                    ? "目录读不到"
                    : !r.isRepo
                      ? `还不是 git 仓（${r.pathLabel}）`
                      : `分支 ${r.branches.join("、") || "未记录"}；${gitShort(r)}${r.lastCommit ? `；最近提交 ${r.lastCommit}` : ""}`
                }
              />
            ))}
            <DetailLine
              label="起名规矩"
              value="任务分支 task/线路/序号-短名，合并目标 main 或 line/线路"
            />
          </div>
        </div>}
      {gitTab==="work"&&<div className="space-y-2"><p className="wx3-meta">未提交改动的工作间 {dirtyWorktrees.length} 个</p>          <div className="space-y-1.5">
            {gitRepos.flatMap((r) =>
              r.worktrees.map((w) => (
                <DetailLine
                  key={`${r.key}-${w.pathLabel}`}
                  label={`${r.name} · ${w.branch || "没分支名"}`}
                  value={`${w.pathLabel}，${
                    w.dirty < 0
                      ? "改动数读不到"
                      : w.dirty === 0
                        ? "干净"
                        : `${w.dirty} 个文件改了还没提交`
                  }`}
                />
              )),
            )}
            {nonRepos.length > 0 && (
              <DetailLine
                label="还没建仓的"
                value={`${nonRepos.map((r) => r.name).join("、")} 还不是 git 仓，用不了工作间隔离，按制度先用文件租约加备份`}
              />
            )}
          </div>
        </div>}
      {gitTab==="maint"&&<div className="space-y-3"><DetailLine label="待合并分支" value={unmerged.map(x=>`${x.repo}: ${x.branch}`).join("、")||"无"}/><DetailLine label="符合列表清理条件" value={cleanable.map(x=>`${x.repo}: ${x.branch}`).join("、")||"无"}/><h3>合并规则</h3>          <DetailLine
            label="规矩"
            value="先看 diff 审查，再合并赢的那条；冲突由总指挥裁决，保留你最新的决定；合并后跑构建再推站"
          />
        <h3>回滚规则</h3>          <div className="space-y-1.5">
            <DetailLine
              label="规矩"
              value="合并前留备份（打包或分支）；正式线、副本、测试站分清，副本只作参照不能直接改"
            />
            <DetailLine
              label="未连接"
              value="暂无备份记录"
            />
          </div>
        <h3>清理规则</h3>          <DetailLine
            label="规矩"
            value="活完即删工作间和已合并分支；没合并的分支登记保留原因，不乱删"
          />
        </div>}

    </section>
  );
}

function InstitutionSection({ snap }: { snap: Snapshot }) {
  const text = snap.institution.text;
  const parts = text
    ? text.split(/^## /m).filter((p) => p.trim())
    : [];
  return (
    <section
      aria-label="工程制度"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">工程制度</h2>
      <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
        {text
          ? `工作规范${snap.institution.readAt ? `（${clockText(snap.institution.readAt)}）` : ""}。`
          : "暂无制度文件。"}
      </p>
      {parts.length > 0 && (
        <div className="mt-2">
          {parts.map((part, i) => {
            const nl = part.indexOf("\n");
            const heading =
              i === 0
                ? "开头和你的原话"
                : (nl > 0 ? part.slice(0, nl) : part).trim();
            const body = i === 0 ? part : nl > 0 ? part.slice(nl + 1) : "";
            return (
              <FoldRow
                key={`${heading}-${i}`}
                title={heading}
                page={body.length>240}
                summary={summaryOf(body, 90)}
              >
                <ExpandableText text={body.trim()} />
              </FoldRow>
            );
          })}
        </div>
      )}
    </section>
  );
}

// ---------- chat rooms: 单聊 / 集群群聊 / 多人拉群 (DS Bot semantics) ----------
// Everyone is open to chat with, arranged by functional cluster. A single
// chat is one continuous conversation with that person; each cluster has
// its group; custom groups can be pulled together with anyone. In a
// group the chief （小总， Main Bot) is admin and answers by default,
// @名字 directs a member, several @ run in parallel and each reports
// under their own Chinese name. Rooms share memory / todos / task
// board; each person keeps an independent session per room. Sending
// wakes the chief, who dispatches and writes real replies back — no
// fabricated answers, unconnected states are labelled as such.
type RoomMemberInput = {
  key: string;
  cn: string;
  fn: string;
  model: string;
  effort: string;
  latest: string;
};
type RoomRef = {
  id: string;
  kind: "single" | "cluster" | "custom";
  title: string;
  members: RoomMemberInput[];
};
type RoomsData = ApiResponse<typeof api, "getRooms">;
type RoomListItem = RoomsData["rooms"][number];
type RoomData = ApiResponse<typeof api, "getRoom">;
type RoomMsg = RoomData["messages"][number];

const memberInput = (
  bot: Bot,
  displayName: (name: string) => string,
): RoomMemberInput => ({
  key: bot.name,
  cn: displayName(bot.name),
  fn: deptOf(bot),
  model: bot.model,
  effort: bot.effort,
  latest: (bot.thinking || bot.latest || "").slice(0, 600),
});
const singleRoomRef = (
  bot: Bot,
  displayName: (name: string) => string,
): RoomRef => ({
  id: `single:${bot.name}`,
  kind: "single",
  title: displayName(bot.name),
  members: [memberInput(bot, displayName)],
});
const clusterRoomRef = (
  fn: string,
  members: Bot[],
  displayName: (name: string) => string,
): RoomRef => ({
  id: `cluster:${fn}`,
  kind: "cluster",
  title: `${fnLabel(fn)}群`,
  members: members.map((b) => memberInput(b, displayName)),
});
// 三省六部重组（2026-12-15 绽令）：群跟着职能调。旧职能名不再上屏，
// 按名册专长归部：模型专长优先，旧职能兜底。
const DEPT_ORDER = ["中书规划","门下审查","尚书调度","工部·前端界面","兵部·难活架构","户部·费用额度","吏部·人事名册","礼部·文档沟通","刑部·审查合规"];
function deptOf(b: Bot): string {
  const m = (b.model||"").toLowerCase();
  if (isChief(b.name, b.fn)) return "中书规划";
  if (m.includes("opus")) return "门下审查";
  if (m.includes("minimax")) return "工部·前端界面";
  if (m.includes("gemini") || m.includes("kimi")) return "礼部·文档沟通";
  if (m.includes("glm")) return "户部·费用额度";
  const map: Record<string,string> = {
    "总控调度":"中书规划","独立审判":"门下审查","工程控制台":"尚书调度",
    "审美呈现":"工部·前端界面","接入移植":"工部·前端界面",
    "首席科学家·K3":"兵部·难活架构","首席科学家·K3外":"兵部·难活架构",
    "提示词缩减":"兵部·难活架构","其他职能":"吏部·人事名册",
    "修复验收":"刑部·审查合规","mind研究":"礼部·文档沟通",
  };
  return map[b.fn] ?? "吏部·人事名册";
}
function clusterGroups(bots: Bot[], fnOrder: string[]): { fn: string; bots: Bot[] }[] {
  void fnOrder;
  const byFn = new Map<string, Bot[]>();
  for (const b of bots) { if (b.activity) continue; const d = deptOf(b); byFn.set(d, [...(byFn.get(d) ?? []), b]); }
  const order = [...DEPT_ORDER];
  for (const fn of byFn.keys()) if (!order.includes(fn)) order.push(fn);
  return order
    .filter((fn) => (byFn.get(fn) ?? []).length > 0)
    .map((fn) => ({
      fn,
      bots: [...(byFn.get(fn) ?? [])].sort(
        (a, b) =>
          Number(b.running) - Number(a.running) ||
          (parseTime(b.last) ?? 0) - (parseTime(a.last) ?? 0),
      ),
    }));
}
const newRoomMsgId = () =>
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

// 群行统一（2026-12-14 既定要求）：聊天页与谁在干页共用同一组件、同一
// 数据口径——成员拼图头像、群名(人数)、最后一句（说话人：内容）、
// 同一时间、在线绿点。最后一句取群聊真消息与成员最新活动里更新的
// 那个，两页必然一致，不再一页真消息一页暂无消息。
function groupPreview(
  members: Bot[],
  room: RoomListItem | undefined,
  displayName: (name: string) => string,
): { text: string; at: string } {
  members = members.filter((b) => !b.activity);
  const latest = [...members]
    .filter((b) => b.last)
    .sort((x, y) => (parseTime(y.last) ?? 0) - (parseTime(x.last) ?? 0))[0];
  const botText = latest
    ? cleanRecordText(latest.latest || latest.task || latest.thinking || "") ||
      (latest.stale ? "可能卡住了，很久没动静" : "")
    : "";
  const roomText = room?.lastText
    ? `${room.lastFromCn ? `${room.lastFromCn}：` : ""}${cleanRecordText(room.lastText)}`
    : "";
  const botAt = latest && botText ? (parseTime(latest.last) ?? 0) : 0;
  const roomAt = roomText ? (parseTime(room?.lastAt ?? "") ?? 0) : 0;
  if (roomText && roomAt >= botAt) return { text: roomText, at: room?.lastAt ?? "" };
  if (latest && botText)
    return { text: `${displayName(latest.name)}：${botText}`, at: latest.last };
  const running = members.filter((b) => b.running).length;
  return {
    text: running > 0 ? `${running} 人在干活` : "还没人说话",
    at: latest?.last ?? room?.lastAt ?? "",
  };
}
function GroupRow({
  title,
  count,
  faces,
  running,
  preview,
  at,
  unreplied,
  onOpen,
  expand,
}: {
  title: string;
  count: number;
  faces: string[];
  running: boolean;
  preview: string;
  at: string;
  unreplied: number;
  onOpen: () => void;
  expand?: ReactNode;
}) {
  return (
    <div className="flex items-center">
      <button
        type="button"
        aria-label={`打开群聊 ${title}`}
        onClick={onOpen}
        className="row-btn group-row min-w-0 flex-1"
      >
        <span aria-hidden="true" className="group-face">
          {faces.slice(0, 4).map((name) => (
            <Avatar key={name} name={name} size={22} />
          ))}
          {running && <span className="group-live" />}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2">
            <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
              {title}
              <span className="ml-1 font-normal text-[var(--faint)]">({count})</span>
            </span>
            {at && (
              <span className="shrink-0 text-[12px] tabular-nums text-[var(--faint)]">
                {listTimeLabel(at)}
              </span>
            )}
          </span>
          <span className="flex items-center gap-2">
            <span className="one-line min-w-0 flex-1 text-[14px] leading-5 text-[var(--dim)]">
              <span style={{ color: unreplied > 0 ? "var(--amber)" : running ? "var(--green)" : "var(--faint)" }}>
                {unreplied > 0 ? "● 待处理 · " : running ? "● 执行中 · " : ""}
              </span>
              {preview}
            </span>
            {unreplied > 0 && (
              <span className="grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
                {unreplied}
              </span>
            )}
          </span>
        </span>
      </button>
      {expand}
    </div>
  );
}

function ChatListSection({
  bots,
  chief,
  fnOrder,
  rooms,
  chiefUnreplied,
  chiefLast,
  onOpenRoom,
  onChiefChat,
}: {
  bots: Bot[];
  chief: Bot | null;
  fnOrder: string[];
  rooms: RoomListItem[];
  chiefUnreplied: number;
  chiefLast: { text: string; at: string };
  onOpenRoom: (room: RoomRef) => void;
  onChiefChat: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);
  const [groupTitle, setGroupTitle] = useState("");
  const [pickerQuery, setPickerQuery] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [createError, setCreateError] = useState("");
  const [workFilter, setWorkFilter] = useState<WorkFilter>("all");
  const [searchOpen, setSearchOpen] = useState(false);
  // 拉群选择器是 portal 条件渲染，关闭卸载时焦点掉 body（真渲染13 390
  // 实测）：关闭前焦点在选择器内则还给「拉群」钮。
  const createBtnRef = useRef<HTMLButtonElement>(null);
  const pickerRef = useRef<HTMLDivElement>(null);
  const closeCreating = () => {
    returnFocusIfInside(createBtnRef.current, pickerRef.current);
    setCreating(false);
  };
  const clusters = useMemo(() => clusterGroups(bots, fnOrder), [bots, fnOrder]);
  const roomById = new Map(rooms.map((r) => [r.id, r]));
  const customRooms = rooms.filter((r) => r.kind === "custom");
  const q = query.trim().toLowerCase();
  const found = q
    ? bots.filter((b) =>
        `${displayName(b.name)} ${b.fn} ${roomById.get(`single:${b.name}`)?.lastText ?? ""}`.toLowerCase().includes(q),
      )
    : [];
  const foundClusters = q ? clusters.filter(c => `${fnLabel(c.fn)}群 ${c.bots.map(b=>displayName(b.name)).join(" ")} ${roomById.get(`cluster:${c.fn}`)?.lastText ?? ""}`.toLowerCase().includes(q)) : [];
  const foundRooms = q ? customRooms.filter(r => `${r.title} ${r.lastText ?? ""} ${r.members.map(m=>displayName(m.key)).join(" ")}`.toLowerCase().includes(q)) : [];
  useEffect(()=>{if(!creating)return;const key=(e:KeyboardEvent)=>{if(e.key==="Escape"){e.preventDefault();closeCreating();}};document.addEventListener("keydown",key);return()=>document.removeEventListener("keydown",key);},[creating]);
  const pickerMatch = (b: Bot) => `${displayName(b.name)} ${fnLabel(b.fn)}`.toLowerCase().includes(pickerQuery.trim().toLowerCase());
  const createGroup = useMutation({
    mutationFn: (args: { title: string; members: RoomMemberInput[] }) =>
      api.createRoom({
        id: `custom:${newRoomMsgId()}`,
        title: args.title,
        members: args.members,
      }),
    onSuccess: (r) => {
      queryClient.invalidateQueries({ queryKey: ["rooms"] });
      setCreating(false);
      setGroupTitle("");
      setPickerQuery("");
      setPicked(new Set());
      onOpenRoom({
        id: r.room.id,
        kind: "custom",
        title: r.room.title,
        members: r.room.members,
      });
    },
    onError: (e) =>
      setCreateError(e instanceof Error ? e.message : "群没建上，再试一次。"),
  });
  const submitCreate = () => {
    const members = bots
      .filter((b) => picked.has(b.name))
      .map((b) => memberInput(b, displayName));
    if (members.length === 0) {
      setCreateError("先选至少一个人进群。");
      return;
    }
    setCreateError("");
    const title =
      groupTitle.trim() ||
      members
        .slice(0, 3)
        .map((m) => m.cn)
        .join("、") + (members.length > 3 ? "等人的群" : "的群");
    createGroup.mutate({ title, members });
  };
  // List规范（照参考）：52 头像、17 名字、14 最后一句、右上短时间，
  // 大留白，一行只说名字和最后一句，平台/模型不进列表。
  const personRow = (b: Bot) => {
    const room = roomById.get(`single:${b.name}`);
    const lastText = room?.lastText
      ? cleanRecordText(room.lastText)
      : b.running
        ? b.task
          ? `正在干活：${cleanRecordText(b.task)}`
          : "正在干活"
        : b.latest || b.thinking
          ? cleanRecordText(b.latest || b.thinking)
          : `做${fnLabel(b.fn)}这块`;
    const lastAt = room?.lastAt || b.last;
    return (
      <button
        key={b.name}
        type="button"
        aria-label={`跟${displayName(b.name)}单聊`}
        onClick={() =>
          b.name === chief?.name ? onChiefChat() : onOpenRoom(singleRoomRef(b, displayName))
        }
        className="chat-row flex h-[68px] w-full items-center gap-3 rounded-[16px] px-2 text-left hover:bg-[var(--surface-alt)]"
      >
        <Avatar name={b.name} running={b.running} chief={b.name === chief?.name} size={48} />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2">
            <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
              {displayName(b.name)}
            </span>
            {lastAt && (
              <span className="shrink-0 text-[12px] leading-4 tabular-nums text-[var(--chat-meta)]">
                {listTimeLabel(lastAt)}
              </span>
            )}
          </span>
          <span className="mt-0.5 flex items-center gap-2">
            <span className="one-line min-w-0 flex-1 text-[14px] leading-5 text-[var(--dim)]">
              {lastText}
            </span>
            {room && room.unreplied > 0 && (
              <span className="grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
                {room.unreplied}
              </span>
            )}
          </span>
        </span>
      </button>
    );
  };
  return (
    <section aria-label="工作会话" className="wx-conversations space-y-1.5">
      <div className="flex items-center gap-2 px-1">
        <h2 className="min-w-0 flex-1 text-[17px] font-bold text-[var(--text)]">工作会话</h2>
        <button type="button" aria-expanded={searchOpen} aria-label="搜索工作会话"
          onClick={(e) => { if (searchOpen) returnFocusFromCollapse(e.currentTarget); setSearchOpen((v) => !v); if (searchOpen) setQuery(""); }} className="icon-pill">
          <Icon d={ICON.search} size={20} />
        </button>
        <button ref={createBtnRef} type="button" aria-expanded={creating} onClick={() => { if (creating) closeCreating(); else setCreating(true); }} aria-label="拉群" className="icon-pill">
          <Icon d={ICON.plus} size={20} />
        </button>
      </div>
      <WorkTabs value={workFilter} onChange={setWorkFilter} counts={{
        all: clusters.length + customRooms.length + (chief ? 1 : 0),
        running: clusters.filter((c) => c.bots.some((b) => b.running)).length + (chief?.running ? 1 : 0),
        pending: rooms.filter((r) => r.unreplied > 0).length + (chiefUnreplied > 0 ? 1 : 0),
      }} />
      {searchOpen && (
        <input data-collapse-panel type="search" autoFocus aria-label="搜索会话或联系人" placeholder="搜索群聊、联系人、最近消息"
          value={query} onChange={(e) => setQuery(e.target.value)}
          className="min-h-[52px] w-full bg-[var(--surface)] px-5 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
      )}
      {creating && createPortal(
        <div ref={pickerRef} className="wx5-picker-overlay" role="dialog" aria-modal="true" aria-label="选择联系人">
        <div className="wx-picker wx5-picker-page space-y-3 bg-[var(--surface)] p-3">
          <div className="wx5-picker-head"><button type="button" disabled={createGroup.isPending} onClick={closeCreating}>取消</button><b>选择联系人</b><button type="button" disabled={createGroup.isPending || !picked.size} onClick={submitCreate}>{createGroup.isPending?"建群中…":`确定 (${picked.size})`}</button></div>
          <input type="search" aria-label="搜索待选成员" placeholder="搜索成员" value={pickerQuery} onChange={e=>setPickerQuery(e.target.value)} className="wx5-picker-search" />
          {picked.size>0 && <div className="wx5-picked" aria-label="已选成员">{bots.filter(b=>picked.has(b.name)).map(b=><button key={b.name} type="button" aria-label={`取消选择${displayName(b.name)}`} onClick={()=>setPicked(prev=>{const next=new Set(prev);next.delete(b.name);return next})}><Avatar name={b.name} size={30}/><span>{displayName(b.name)} ×</span></button>)}</div>}
          <input
            {...FIELDS.createRoom.title}
            type="text"
            aria-label="群名"
            placeholder="群名（不写就用成员名字）"
            value={groupTitle}
            onChange={(e) => setGroupTitle(e.target.value)}
            className="min-h-[48px] w-full rounded-xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
          <div className="wx5-picker-scroll thin-scroll space-y-2 overflow-y-auto overscroll-contain pr-1">
            {clusters.filter(c=>c.bots.some(pickerMatch)).map((c) => (
              <div key={c.fn}>
                <p className="px-1 py-1 text-sm font-semibold text-[var(--dim)]">
                  {fnLabel(c.fn)} · {c.bots.length} 人
                </p>
                <div className="wx-picker-list">
                  {c.bots.filter(pickerMatch).map((b) => {
                    const on = picked.has(b.name);
                    return (
                      <button
                        key={b.name}
                        type="button"
                        aria-pressed={on}
                        aria-label={`${on ? "移出" : "拉进群"}${displayName(b.name)}`}
                        onClick={() =>
                          setPicked((prev) => {
                            const next = new Set(prev);
                            if (next.has(b.name)) next.delete(b.name);
                            else next.add(b.name);
                            return next;
                          })
                        }
                        className="wx-picker-person"
                      >
                        <span className="wx-check" aria-hidden="true">{on ? "✓" : ""}</span>
                        <Avatar name={b.name} size={36} />
                        <span className="min-w-0 flex-1">{displayName(b.name)}</span>
                        <span className="compact-meta">{fnLabel(b.fn)}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
          {createError && (
            <p role="alert" className="text-sm text-[var(--red)]">
              {createError}
            </p>
          )}
        </div></div>, document.body
      )}
      {q ? (
        <div className="wx-conversation-list">
          {foundRooms.map(r => <GroupRow key={r.id} title={r.title} count={r.members.length} faces={r.members.map(m=>m.key)} running={r.members.some(m=>bots.some(b=>b.name===m.key&&b.running))} preview={r.lastText || "群聊"} at={r.lastAt} unreplied={r.unreplied} onOpen={()=>onOpenRoom({id:r.id,kind:"custom",title:r.title,members:r.members})}/>)}
          {foundClusters.map(c=>{const room=roomById.get(`cluster:${c.fn}`);const pv=groupPreview(c.bots,room,displayName);return <GroupRow key={c.fn} title={`${fnLabel(c.fn)}群`} count={c.bots.length} faces={c.bots.map(b=>b.name)} running={c.bots.some(b=>b.running)} preview={pv.text} at={pv.at} unreplied={room?.unreplied??0} onOpen={()=>onOpenRoom(clusterRoomRef(c.fn,c.bots,displayName))}/>})}
          {found.map(personRow)}
          {found.length + foundClusters.length + foundRooms.length === 0 && (
            <p className="py-8 text-center text-[15px] text-[var(--dim)]">
              没有找到相关会话或联系人。
            </p>
          )}
        </div>
      ) : (
        <div className="wx-conversation-list">
          {chief && (workFilter === "all" || (workFilter === "running" ? chief.running : chiefUnreplied > 0)) && (
            <button
              type="button"
              aria-label={`跟${displayName(chief.name)}聊天`}
              onClick={onChiefChat}
              className="chat-row flex h-[68px] w-full items-center gap-3 rounded-[16px] px-2 text-left hover:bg-[var(--surface-alt)]"
            >
              <Avatar name={chief.name} running={chief.running} chief size={48} />
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline gap-2">
                  <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
                    {displayName(chief.name)}
                    <span className="ml-1.5 text-[13px] font-normal text-[var(--faint)]">总指挥</span>
                  </span>
                  {chiefLast.at && (
                    <span className="shrink-0 text-[12px] leading-4 tabular-nums text-[var(--chat-meta)]">
                      {listTimeLabel(chiefLast.at)}
                    </span>
                  )}
                </span>
                <span className="mt-0.5 flex items-center gap-2">
                  <span className="one-line min-w-0 flex-1 text-[14px] leading-5 text-[var(--dim)]">
                    {chiefLast.text ? cleanRecordText(chiefLast.text) : "管派活的，有事跟他说"}
                  </span>
                  {chiefUnreplied > 0 && (
                    <span className="grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
                      {chiefUnreplied}
                    </span>
                  )}
                </span>
              </span>
            </button>
          )}
          {[
            ...customRooms.map((r) => {
              const memberBots = r.members
                .map((m) => bots.find((b) => b.name === m.key))
                .filter((b): b is Bot => !!b);
              const pv = groupPreview(memberBots, r, displayName);
              return {
                key: r.id,
                running: memberBots.some((b) => b.running),
                pending: r.unreplied > 0,
                preview: pv.text,
                at: parseTime(pv.at) ?? 0,
                node: (
                  <GroupRow
                    key={r.id}
                    title={r.title}
                    count={r.members.length}
                    faces={r.members.map((m) => m.key)}
                    running={memberBots.some((b) => b.running)}
                    preview={pv.text}
                    at={pv.at}
                    unreplied={r.unreplied}
                    onOpen={() =>
                      onOpenRoom({ id: r.id, kind: "custom", title: r.title, members: r.members })
                    }
                  />
                ),
              };
            }),
            ...clusters.map((c) => {
              const room = roomById.get(`cluster:${c.fn}`);
              const pv = groupPreview(c.bots, room, displayName);
              return {
                key: c.fn,
                running: c.bots.some((b) => b.running),
                pending: (room?.unreplied ?? 0) > 0,
                preview: pv.text,
                at: parseTime(pv.at) ?? 0,
                node: (
                  <div key={c.fn}>
                    <GroupRow
                      title={`${fnLabel(c.fn)}群`}
                      count={
                        c.bots.length -
                        (chief && c.bots.some((b) => b.name === chief.name) ? 1 : 0)
                      }
                      faces={c.bots.map((b) => b.name)}
                      running={c.bots.some((b) => b.running)}
                      preview={pv.text}
                      at={pv.at}
                      unreplied={room?.unreplied ?? 0}
                      onOpen={() => onOpenRoom(clusterRoomRef(c.fn, c.bots, displayName))}
                    />
                  </div>
                ),
              };
            }),
          ]
            .sort((a, b) => b.at - a.at)
            .filter((x) => workFilter === "all" || (workFilter === "running" ? x.running : x.pending))
            .map((x) => x.node)}
        </div>
      )}
    </section>
  );
}


// Phone section fold: on the phone each deep section （导图/六线/Orca/Git/
// 制度/正在做） is its own tappable 板块 — header row always visible with
// its key number, body opens in place. Desktop keeps everything open.
// Home-only subpages: browsing the detail must not extend the conversation list.
function HomeSubpage({ title, onClose, children, nested = false, dirty=false }: { title: string; onClose: () => void; children: ReactNode; nested?: boolean; dirty?:boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const backRef = useRef<HTMLButtonElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const dirtyRef=useRef(dirty);dirtyRef.current=dirty;
  const marker=useId(); const closing=useRef(false); const mounted=useRef(false);
  const requestClose=()=>{if(closing.current)return;if(dirtyRef.current&&!window.confirm("有未保存的修改。返回后保留草稿，确定离开？"))return;closing.current=true;if(history.state?.consoleDetail===marker)history.back();else closeRef.current();};
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    mounted.current=true; closing.current=false;
    const previous=history.state; if(previous?.consoleDetail!==marker)history.pushState({...previous,consoleDetail:marker},"");
    const pages=()=>Array.from(document.querySelectorAll<HTMLElement>("[data-home-subpage]"));
    if(ref.current)ref.current.style.zIndex=String(45+Math.min(4,pages().indexOf(ref.current)));
    const isTop=()=>pages().at(-1)===ref.current;
    const pop=(e:PopStateEvent)=>{if(!isTop()||e.state?.consoleDetail===marker)return;if(!closing.current&&document.querySelector('[aria-modal="true"]:not([data-home-subpage])')){history.pushState({...e.state,consoleDetail:marker},"");return;}if(!closing.current&&dirtyRef.current&&!window.confirm("有未保存的修改。返回后保留草稿，确定离开？")){history.pushState({...e.state,consoleDetail:marker},"");return;}closing.current=true;closeRef.current();};
    window.addEventListener("popstate",pop);
    if(!prefersReducedMotion())ref.current?.animate([{opacity:.7,transform:"translateX(12px)"},{opacity:1,transform:"translateX(0)"}],{duration:160,easing:"ease-out"});
    backRef.current?.focus({ preventScroll: true });
    const handle = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if(!isTop())return;
      if (document.querySelector('[aria-modal="true"]:not([data-home-subpage])')) return;
      e.preventDefault();
      requestClose();
    };
    document.addEventListener("keydown", handle);
    return () => {
      document.removeEventListener("keydown", handle);
      window.removeEventListener("popstate",pop);
      mounted.current=false;queueMicrotask(()=>{if(!mounted.current&&history.state?.consoleDetail===marker)history.back()});
      if (before?.isConnected) before.focus({ preventScroll: true });
    };
  }, [nested,marker]);
  return createPortal(
    <div ref={ref} data-home-subpage={nested ? "1" : "0"} role="dialog" aria-modal="true" aria-label={title} style={{position:"fixed", inset:0, height:"100dvh", maxHeight:"none", overflow:"hidden", zIndex:nested ? 46 : 45, background:"var(--bg)", color:"var(--text)", display:"flex", flexDirection:"column", overscrollBehavior:"contain", paddingTop:"env(safe-area-inset-top)"}}>
      <header style={{flexShrink:0, display:"grid", gridTemplateColumns:"48px minmax(0,1fr) 48px", alignItems:"center", minHeight:52, borderBottom:"1px solid var(--border)", background:"var(--surface)"}}>
        <button ref={backRef} type="button" aria-label={`返回${title}的上一级`} onClick={requestClose} style={{height:48, width:48, display:"grid", placeItems:"center"}}><span aria-hidden="true" style={{fontSize:30,lineHeight:1}}>‹</span></button>
        <h1 style={{textAlign:"center", fontSize:17, fontWeight:600, overflow:"hidden", textOverflow:"ellipsis", whiteSpace:"nowrap"}}>{title}</h1>
        <span />
      </header>
      <div style={{flex:"1 1 auto", minHeight:0, overflowY:"auto", overscrollBehavior:"contain", paddingBottom:"env(safe-area-inset-bottom)"}}>
        <div className="space-y-3" style={{maxWidth:768, margin:"0 auto", padding:"12px 16px 24px"}}>{children}</div>
      </div>
    </div>, document.body
  );
}
function HomePageRow({title, value, onClick}: {title:string; value?:string; onClick:()=>void}) {
  return <button type="button" onClick={onClick} aria-haspopup="dialog" aria-label={value ? `${title}：${value}` : title} style={{display:"flex", alignItems:"center", width:"100%", minHeight:52, gap:10, padding:"10px 14px", textAlign:"left", background:"var(--surface)", color:"var(--text)"}}>
    <span style={{fontSize:15,fontWeight:600,flexShrink:0}}>{title}</span><span style={{minWidth:0,flex:1,textAlign:"right",fontSize:13,color:"var(--dim)",overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap"}}>{value}</span><span aria-hidden="true" style={{fontSize:21,color:"var(--faint)",flexShrink:0}}>›</span>
  </button>;
}
function MobileFold({ id, title, value, open, onToggle, children }: { id:string; title:string; value:string; open:boolean; onToggle:()=>void; children:ReactNode }) {
  return <section id={id} aria-label={title} style={{borderBottom:"1px solid var(--border)"}}>
    <HomePageRow title={title} value={value} onClick={onToggle} />
    {open && <HomeSubpage title={title} onClose={onToggle} nested>{children}</HomeSubpage>}
  </section>;
}

// Message queue at a glance on the chat home: latest entries with their
// true state （已入队/已投递/失败）, including file-side history folded in
// from messages.jsonl. Failed entries can be resent right here.
function QueueStrip() {
  const queryClient = useQueryClient();
  const queueQ = useQuery({
    queryKey: ["queue"],
    queryFn: () => api.getQueue({ status: "", limit: 60 }),
    refetchInterval: 10000,
    refetchIntervalInBackground: false,
  });
  const retry = useMutation({
    mutationFn: (id: string) => api.retryQueue({ id }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["queue"] }),
  });
  const entries = queueQ.data?.entries ?? [];
  const [open, setOpen] = useState(false);
  // 重试读取丢焦修复（21批）：两钮去 disabled 改 aria-busy+同步守卫防连点重复请求；
  // 读取期错误段/横幅保持挂载焦点留钮，成功后其卸载则焦点落计数行，不落 BODY。
  // pending 只由用户点重试置位，后台轮询成功不抢焦；失败清 pending，焦点留重试钮。
  // 无数据时 refetch 会把 status 打回 pending（isError 变 false），靠此记忆保持错误段挂载。
  const [queueReadFailed, setQueueReadFailed] = useState(false);
  useEffect(() => {
    if (queueQ.isError) setQueueReadFailed(true);
    else if (queueQ.isSuccess) setQueueReadFailed(false);
  }, [queueQ.isError, queueQ.isSuccess]);
  const retryReadInFlight = useRef(false);
  const retryReadFocusPending = useRef(false);
  const queueSummaryRef = useRef<HTMLParagraphElement>(null);
  const retryRead = () => {
    retryReadFocusPending.current = true;
    if (retryReadInFlight.current || queueQ.isFetching) return;
    retryReadInFlight.current = true;
    void queueQ.refetch().finally(() => { retryReadInFlight.current = false; });
  };
  useEffect(() => {
    if (!retryReadFocusPending.current || queueQ.isFetching) return;
    if (queueQ.isSuccess) {
      retryReadFocusPending.current = false;
      queueSummaryRef.current?.focus({ preventScroll: true });
    } else if (queueQ.isError) {
      retryReadFocusPending.current = false;
    }
  }, [queueQ.isSuccess, queueQ.isError, queueQ.isFetching, queueQ.data]);
  const countSummary = `在跑 ${queueQ.data?.running ?? 0} · 排队 ${queueQ.data?.queued ?? 0}${(queueQ.data?.failed ?? 0) > 0 ? ` · 失败 ${queueQ.data?.failed}` : ""}`;
  const summary = queueQ.data
    ? `${countSummary}${queueQ.isError ? " · 更新失败" : ""}`
    : queueQ.isFetching
      ? "读取中…"
      : queueQ.isError
        ? "读取失败"
        : "读取中…";
  if (queueQ.isSuccess && entries.length === 0 && !open) return null;
  const latest = entries.slice(0, 3);
  
  return (
    <section aria-label="消息队列" style={{borderBottom:"1px solid var(--border)"}}>
      <HomePageRow title="消息队列" value={summary} onClick={() => setOpen(true)} />
      {open && <HomeSubpage title="消息队列" onClose={() => setOpen(false)}>
      {!queueQ.data ? queueQ.isError || queueReadFailed ? (
        <div className="space-y-3">
          <p role="alert" className="text-sm text-[var(--red)]">消息队列读取失败，无法确认当前状态。</p>
          <button type="button" onClick={retryRead} aria-busy={queueQ.isFetching || undefined} className={`min-h-[44px] rounded-full bg-[var(--surface-alt)] px-4 text-sm font-medium text-[var(--text)] ${queueQ.isFetching ? "opacity-50" : ""}`}>重试读取</button>
        </div>
      ) : queueQ.isFetching || queueQ.isPending ? (
        <p role="status" className="text-sm text-[var(--dim)]">正在读取消息队列…</p>
      ) : null : <>
      {queueQ.isError && <div role="alert" className="space-y-2 text-sm text-[var(--red)]">
        <p>更新失败，以下为最近一次读取的队列状态。</p>
        <button type="button" onClick={retryRead} aria-busy={queueQ.isFetching || undefined} className={`min-h-[44px] rounded-full bg-[var(--surface-alt)] px-4 text-sm font-medium text-[var(--text)] ${queueQ.isFetching ? "opacity-50" : ""}`}>重试读取</button>
      </div>}
      <p ref={queueSummaryRef} tabIndex={-1} className="text-sm text-[var(--dim)]">在跑 {queueQ.data.running ?? 0} · 排队中 {queueQ.data.queued ?? 0} · 已暂停 {queueQ.data.paused ?? 0} · 失败 {queueQ.data.failed ?? 0}</p>
      {latest.length === 0 ? <p className="py-4 text-sm text-[var(--dim)]">暂无消息队列记录。</p> : <div className="grp grp-divide">
        {latest.map((e) => (
          <p key={e.id} className="flex flex-wrap items-center gap-2 px-4 py-3 text-[14px] leading-5 text-[var(--dim)]">
            <span className="min-w-0 flex-1 break-words">
              {e.from} → {e.to}「{e.text}」
            </span>
            <span
              className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${
                e.status === "delivered"
                  ? "bg-[var(--surface-alt)] text-[var(--dim)]"
                  : e.status === "failed"
                    ? "bg-[var(--surface-alt)] text-[var(--red)]"
                    : "bg-[var(--accent)] text-[var(--on-accent)]"
              }`}
            >
              {e.status === "delivered" ? "已投递" : e.status === "failed" ? "待核对" : e.status === "paused" ? "已暂停" : e.status === "cancelled" ? "已取消" : "排队中"}
            </span>
            {(e.status === "failed" ||
              (e.status === "queued" && waitedLong(e.updatedAt))) && (
              <button
                type="button"
                aria-label={e.status === "failed" ? `重发队列消息给${e.to}` : `催投递给${e.to}的队列消息`}
                disabled={retry.isPending}
                onClick={() => retry.mutate(e.id)}
                className="flex min-h-[44px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-3 py-1 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
              >
                {e.status === "failed" ? "重发" : "催投递"}
              </button>
            )}
          </p>
        ))}
      </div>}
      </>}
      </HomeSubpage>}
    </section>
  );
}

function ChatHome({
  snap,
  bots,
  chief,
  fnOrder,
  rooms,
  chiefUnreplied,
  onOpenRoom,
  chiefName,
  runningPeople,
  source,
  heartbeatAge,
  inboxMessages,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onOpenTask,
  onTalkTask,
  onBot,
  onGoDecision,
  onGoTasks,
  onGoGroup,
  onGoAgents,
  onQuickAsk,
  onCompose,
  onChiefChat,
  onGoPanel,
  onRefresh,
}: {
  snap: Snapshot;
  bots: Bot[];
  chief: Bot | null;
  fnOrder: string[];
  rooms: RoomListItem[];
  chiefUnreplied: number;
  onOpenRoom: (room: RoomRef) => void;
  chiefName: string;
  runningPeople: number;
  source: string;
  heartbeatAge: number | null;
  inboxMessages: InboxMessage[];
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpenTask: (t: Task) => void;
  onTalkTask: (t: Task) => void;
  onBot: (name: string) => void;
  onGoDecision: () => void;
  onGoTasks: () => void;
  onGoGroup: () => void;
  onGoAgents: () => void;
  onQuickAsk: (text: string) => void;
  onCompose: (text: string) => void;
  onChiefChat: () => void;
  onGoPanel: (panel: Panel) => void;
  onRefresh: () => void;
}) {
  const now = useNow(30000);
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden, cardHidden, decided, justDecided } =
    useDecisionsCtx();
  const gates = openGates(snap.tasks, cardHidden);
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  // 手机 orca 卡限量（加速前端26）：待定卡初始10、任务卡沿首看5，
  // 显示更多增量展开。先筛可见件再限量（26返工）：本地已决定隐藏件
  // 不占名额、不入页脚共N，与标题等待数同口径；刚点件保留已定+撤销卡。
  const orcaOpenGates = snap.orca.gates.filter(
    (g) =>
      g.status !== "resolved" &&
      (justDecided[orcaDecisionKey(g.id)] ||
        !orcaGateDecided(g, decidedHidden)),
  );
  const orcaGateList = useListLimit(orcaOpenGates.length, TOP_CARD_INITIAL);
  const orcaTaskList = useListLimit(snap.orca.tasks.length, ORCA_TASK_INITIAL);
  const running = snap.tasks.filter((t) => taskGroup(t, now) === "running");
  const stuck = snap.tasks.filter((t) => taskGroup(t, now) === "stuck");
  const verify = snap.tasks.filter((t) => t.status === "VERIFYING");
  const done = snap.tasks.filter((t) => t.status === "DONE").length;
  const latest = snap.messages
    .filter((m) => !m.taskId.startsWith("inbox:") && m.from !== "我")
    .slice(0, 8);
  // Two plain lines only: progress, then what needs her / what's moving.
  // Every count here is the same source the lists below use.
  const summaryLine = [
    running.length > 0
      ? `${running.length} 件正在做`
      : runningPeople > 0
        ? `${runningPeople} 个人在忙`
        : "现在没人在做事",
    ...(verify.length > 0 ? [`${verify.length} 件等验收`] : []),
    ...(stuck.length > 0 ? [`${stuck.length} 件可能卡住`] : []),
  ].join(" · ");
  const donePct =
    snap.tasks.length > 0 ? Math.round((done / snap.tasks.length) * 100) : 0;
  // Her control space first: three big actions on the first screen
  // （派活 / 待我定 / 快捷）. Everything the old eight small tiles did
  // lives inside 快捷， one tap away, instead of eating two rows.
  const [quickOpen, setQuickOpen] = useState(false);
  const quickBtnRef = useRef<HTMLButtonElement>(null);
  const [homeDetail, setHomeDetail] = useState<"reminder" | "capabilities" | null>(null);
  const [openSections, setOpenSections] = useState<Set<string>>(new Set());
  const toggleSection = (id: string) => setOpenSections(prev => prev.has(id) ? new Set() : new Set([id]));
  const closeHomeDetail = () => { setOpenSections(new Set()); setHomeDetail(null); };
  const jumpTo = (id: string) => { setHomeDetail("capabilities"); setOpenSections(new Set([id])); };
  // 参考图二三四（2026-12-15）：总览首页先给全局状态/当前项目/
  // 需要你处理/全局输入/实时研发动态，数全是真任务算的：项目进度
  // 按该线已做完件数÷总件数，不编百分比；并行小卡进度条同口径。
  const lineNameOf = (id: string) =>
    LINES.find((l) => l.id === id)?.name ??
    (/[\u4e00-\u9fff]/.test(id) ? id : "未分线的活");
  const projectMap = new Map<string, { done: number; total: number }>();
  for (const t of snap.tasks) {
    const key = t.line || "";
    const cur = projectMap.get(key) ?? { done: 0, total: 0 };
    cur.total += 1;
    if (t.status === "DONE") cur.done += 1;
    projectMap.set(key, cur);
  }
  const overviewProjects = [...projectMap.entries()]
    .map(([id, v]) => ({
      name: lineNameOf(id),
      done: v.done,
      total: v.total,
      pct: v.total > 0 ? Math.round((v.done / v.total) * 100) : 0,
    }))
    .sort((a, b) => b.total - a.total)
    .slice(0, 2);
  const firstGate = gates[0];
  return (
    <div className="space-y-2">
      <GoalAutorunBanner />
      <AlarmSummaryBanner />
      <AdvisorySummaryBanner />
      <SupervisorLivenessBanner />
      <HeartbeatSummaryBanner />
      <OverviewHome
        running={running.length}
        runningPeople={runningPeople}
        tasksNote={snap.dataStatus?.tasksNote ?? ""}
        waiting={waiting}
        done={done}
        total={snap.tasks.length}
        updatedLabel={`全局工作状态${heartbeatAge !== null ? ` · ${ageText(heartbeatAge)}更新` : ""}${snap.dataStatus?.diag && (source !== "workspace" || (snap.dataStatus.ageSec ?? 0) > 120 || snap.dataStatus.diag.includes("过期")) ? ` · ${snap.dataStatus.diag}` : ""}`}
        projects={overviewProjects}
        needCount={waiting}
        needTitle={firstGate ? plainTaskTitle(firstGate) : waiting > 0 ? "有事等你拍板" : ""}
        needNote={
          firstGate
            ? cleanRecordText(firstGate.statusNote || "点开看起因、选项和点了会怎样，统筹也能替你定。")
            : waiting > 0
              ? "点开看每件事的起因和选项，不用你管的不露给你。"
              : ""
        }
        onNeed={onGoDecision}
        chiefName={displayName(chiefName)}
        onAsk={onQuickAsk}
        liveRunning={running.length > 0 || runningPeople > 0}
        parallel={running.slice(0, 3).map((t) => {
          const proj = overviewProjects.find((x) => x.name === lineNameOf(t.line || ""));
          const all = projectMap.get(t.line || "");
          const pct = all && all.total > 0 ? Math.round((all.done / all.total) * 100) : (proj?.pct ?? 0);
          return {
            title: plainTaskTitle(t),
            owner: t.owner ? displayName(t.owner) : "还没派人",
            note: STATUS_LABEL[t.status],
            pct,
            barLabel: all ? `所属项目已做完 ${all.done}/${all.total} 件` : "按件数算",
            onOpen: () => onOpenTask(t),
          };
        })}
        reviewCount={verify.length}
        deliveredCount={done}
        onLive={onGoAgents}
      />
      {/* Phone: no overview/dispatch block on top — the chat list owns the
          first screen (派活 is the composer below, 待我定/快捷 are in the
          bottom bar / 更多）. Desktop keeps the summary + actions. */}
      <div className="grp hidden items-start gap-2.5 px-4 py-3 md:flex">
        <Avatar name={chiefName} chief size={38} />
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="text-[16px] font-semibold text-[var(--text)]">
              {displayName(chiefName)} · 总指挥
            </span>
            <span className="text-xs tabular-nums text-[var(--faint)]">
              {source === "workspace" ? "最新情况" : "存下来的情况"}
              {heartbeatAge !== null ? ` · ${ageText(heartbeatAge)}更新` : ""}
            </span>
          </p>
          <p className="mt-1 flex items-center gap-2.5 text-[14px] leading-5 text-[var(--text)]">
            <span className="shrink-0 tabular-nums">
              {tasksUnwiredOf(snap) ? "任务未接通（空着不等于没活）" : `做完 ${done}/${snap.tasks.length} 件`}
            </span>
            <span
              className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"
              role="img"
              aria-label={tasksUnwiredOf(snap) ? "任务未接通，完成数读不到" : `做完 ${done} 件，一共 ${snap.tasks.length} 件`}
            >
              <span
                className="bar-fill block h-full rounded-full bg-[var(--accent)]"
                style={{ width: `${donePct}%` }}
              />
            </span>
            <span className="shrink-0 text-sm tabular-nums text-[var(--dim)]">
              {tasksUnwiredOf(snap) ? "—" : `${donePct}%`}
            </span>
          </p>
          <p className="one-line mt-0.5 text-[14px] leading-5 text-[var(--dim)]">
            {summaryLine}
            {snap.orca.connected ? "" : ""}
          </p>
        </div>
      </div>

      {/* 她的操作区：首屏三块大按钮，派活 / 审批 / 快捷。 */}
      <nav aria-label="你的操作区" className="hidden grid-cols-3 gap-2 md:grid">
        <button
          type="button"
          aria-label={`派活：跟${displayName(chiefName)}说要做的事`}
          onClick={() => onCompose("派个活：")}
          className="flex min-h-[80px] min-w-0 flex-col items-center justify-center gap-1 rounded-[20px] bg-[var(--accent)] px-2 py-3 text-center text-[var(--on-accent)]"
        >
          <Icon d={ICON.branch} size={24} />
          <span className="text-[17px] font-bold leading-6">派活</span>
          <span className="one-line max-w-full text-[12px] leading-4 opacity-80">
            跟{displayName(chiefName)}说一句
          </span>
        </button>
        <button
          type="button"
          aria-label={
            waiting > 0
              ? `待我定：${waiting} 件事等你拍板`
              : "待我定：现在没有等你拍板的事"
          }
          onClick={onGoDecision}
          className={`flex min-h-[80px] min-w-0 flex-col items-center justify-center gap-1 rounded-[20px] px-2 py-3 text-center ${
            gates.length > 0
              ? "bg-[var(--surface)] font-semibold text-[var(--text)] shadow-[inset_0_0_0_2px_var(--accent)]"
              : "bg-[var(--surface)] text-[var(--text)]"
          }`}
        >
          <span className="relative">
            <Icon d={ICON.gate} size={24} />
            {waiting > 0 && (
              <span className="absolute -right-3 -top-1.5 rounded-full bg-[var(--accent)] px-1.5 py-px text-[11px] font-semibold tabular-nums leading-4 text-[var(--on-accent)]">
                {waiting}
              </span>
            )}
          </span>
          <span className="text-[17px] font-bold leading-6">待我定</span>
          <span className="one-line max-w-full text-[12px] leading-4 text-[var(--dim)]">
            {waiting > 0 ? `${waiting} 件等你拍板` : "没有等你的事"}
          </span>
        </button>
        <button
          type="button"
          ref={quickBtnRef}
          aria-label={quickOpen ? "收起快捷功能" : "快捷功能：刷新、查预算、问情况、看制度"}
          aria-expanded={quickOpen}
          onClick={(e) => {
            if (quickOpen) returnFocusFromCollapse(e.currentTarget);
            setQuickOpen((v) => !v);
          }}
          className={`flex min-h-[80px] min-w-0 flex-col items-center justify-center gap-1 rounded-[20px] px-2 py-3 text-center ${
            quickOpen
              ? "bg-[var(--accent)] text-[var(--on-accent)]"
              : "bg-[var(--surface)] text-[var(--text)]"
          }`}
        >
          <Icon d={ICON.dots} size={24} />
          <span className="text-[17px] font-bold leading-6">快捷</span>
          <span
            className={`one-line max-w-full text-[12px] leading-4 ${
              quickOpen ? "opacity-80" : "text-[var(--dim)]"
            }`}
          >
            刷新 · 预算 · 制度
          </span>
        </button>
      </nav>
      {quickOpen && (
        <div data-collapse-panel className="obs-panel hidden grid-cols-4 gap-1.5 rounded-[20px] bg-[var(--surface)] p-2 md:grid">
          {(
            [
              { label: "刷新", icon: ICON.refresh, run: onRefresh },
              {
                label: "奖惩榜",
                icon: ICON.rank,
                run: () => onGoPanel("honors"),
              },
              {
                label: "查预算",
                icon: ICON.wallet,
                run: () => onGoPanel("budget"),
              },
              {
                label: "愿景导图",
                icon: ICON.vision,
                run: () => onGoPanel("vision"),
              },
              {
                label: "平台",
                icon: ICON.platform,
                run: () => onGoPanel("platforms"),
              },
              {
                label: "什么情况",
                icon: ICON.chat,
                run: () => onQuickAsk("现在什么情况？"),
              },
              {
                label: "谁卡住了",
                icon: ICON.search,
                run: () => onQuickAsk("谁卡住了？"),
              },
              {
                label: "下一步",
                icon: ICON.branch,
                run: () => onQuickAsk("下一步做什么？"),
              },
              {
                label: "看制度",
                icon: ICON.list,
                run: () => jumpTo("hook-institution"),
              },
            ] as const
          ).map((item) => (
            <button
              key={item.label}
              type="button"
              aria-label={item.label}
              onClick={(e) => {
                returnFocusIfInside(quickBtnRef.current, e.currentTarget.closest("[data-collapse-panel]") as HTMLElement | null);
                setQuickOpen(false);
                item.run();
              }}
              className="flex min-h-[60px] min-w-0 flex-col items-center justify-center gap-1 rounded-2xl bg-[var(--surface-alt)] px-1 py-2 text-[13px] font-medium text-[var(--text)]"
            >
              <Icon d={item.icon} size={19} />
              <span className="one-line max-w-full">{item.label}</span>
            </button>
          ))}
        </div>
      )}

      {/* Chat first screen is search + the list, nothing above it.
          任务模板/日报/历史搜索/飞书提问 live in 更多 (phone) and the
          sidebar panel grid (desktop); the queue card sits folded
          below the list instead of pushing it down. */}
      <ChatListSection
        bots={bots}
        chief={chief}
        fnOrder={fnOrder}
        rooms={rooms}
        chiefUnreplied={chiefUnreplied}
        chiefLast={(() => {
          const last = inboxMessages[inboxMessages.length - 1];
          if (!last) return { text: "", at: "" };
          return last.reply
            ? { text: last.reply, at: last.repliedAt ?? last.createdAt }
            : { text: last.text, at: last.createdAt };
        })()}
        onOpenRoom={onOpenRoom}
        onChiefChat={onChiefChat}
      />
      <div style={{borderRadius:8, overflow:"hidden", background:"var(--surface)"}}>
        <QueueStrip />
        <div style={{borderBottom:"1px solid var(--border)"}}><HomePageRow title="主动提醒" value={waiting ? `${waiting} 件待决定` : undefined} onClick={() => setHomeDetail("reminder")} /></div>
        <HomePageRow title="全部能力" onClick={() => setHomeDetail("capabilities")} />
      </div>
      {homeDetail === "reminder" && <HomeSubpage title="主动提醒" onClose={closeHomeDetail}>
        <ProactiveCard snap={snap} now={now} decidedHidden={decidedHidden} standalone
          onGoDecision={() => {closeHomeDetail();onGoDecision();}} onGoTasks={() => {closeHomeDetail();onGoTasks();}}
          onGoPanel={p => {closeHomeDetail();onGoPanel(p);}} onQuickAsk={t => {closeHomeDetail();onQuickAsk(t);}} />
      </HomeSubpage>}
      {homeDetail === "capabilities" && <HomeSubpage title="全部能力" onClose={closeHomeDetail}>
        <div style={{borderRadius:8,overflow:"hidden",background:"var(--surface)"}}>
      {gates.length > 0 && (
        <MobileFold id="hook-decisions" title="等你拍板的事" value={`${gates.length} 件`} open={openSections.has("hook-decisions")} onToggle={() => toggleSection("hook-decisions")}>
          <div className="space-y-2">
          {gates.slice(0, 2).map((t) => (
            <DecisionOptionCard
              key={t.id}
              t={t}
              now={now}
              chiefName={chiefName}
              onChoose={onChooseDecision}
              onUndo={onUndoDecision}
              onWriteOwn={onWriteOwn}
              onOpen={onOpenTask}
            />
          ))}
          <button
            type="button"
            onClick={onGoDecision}
            className="flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
          >
            {waiting > 2
              ? `看全部待我定的事（共 ${waiting} 件）`
              : "看全部待我定的事"}
          </button>
        </div></MobileFold>
      )}

      {gates.length === 0 && <span id="hook-decisions" className="block scroll-mt-3" />}
      {!(snap.orca.connected && (snap.orca.tasks.length > 0 || snap.orca.gates.length > 0)) && (
        <span id="hook-orca-tasks" className="block scroll-mt-3" />
      )}
      {snap.orca.connected &&
        (snap.orca.tasks.length > 0 || snap.orca.gates.length > 0) && (
          <MobileFold
            id="hook-orca-tasks"
            title="Orca 里的活"
            value={`${snap.orca.tasks.length} 件活`}
            open={openSections.has("hook-orca-tasks")}
            onToggle={() => toggleSection("hook-orca-tasks")}
          >
          <div className="space-y-2">
            <h2 className="px-1 sec-title">
              Orca 里的活
            </h2>
            {orcaOpenGates.slice(0, orcaGateList.limit).map((g) => (
              <OrcaGateCard key={g.id} gate={g} />
            ))}
            <ListMoreFooter label="Orca待定卡片" total={orcaOpenGates.length} list={orcaGateList} />
            {snap.orca.tasks.slice(0, orcaTaskList.limit).map((t) => (
              <OrcaTaskCard key={t.id} t={t} />
            ))}
            <ListMoreFooter label="Orca里的活" total={snap.orca.tasks.length} list={orcaTaskList} />
          </div>
          </MobileFold>
        )}

      <MobileFold
        id="hook-vision"
        title="所有人愿景 · 思维导图"
        value="中心总愿景，六条线一屏看全"
        open={openSections.has("hook-vision")}
        onToggle={() => toggleSection("hook-vision")}
      >
        <h2 className="px-1 pb-2 sec-title">
          所有人愿景 · 思维导图
        </h2>
        <VisionMap snap={snap} bots={bots} compact />
        <button
          type="button"
          onClick={() => onGoPanel("vision")}
          className="mt-2 flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
        >
          打开导图大图
        </button>
      </MobileFold>

      <MobileFold
        id="hook-lines"
        title="六条线路"
        value="每条线的任务、分支和工作间"
        open={openSections.has("hook-lines")}
        onToggle={() => toggleSection("hook-lines")}
      >
        <LinesSection
          snap={snap}
          now={now}
          onOpenTask={onOpenTask}
          onGoTasks={onGoTasks}
        />
      </MobileFold>

      <MobileFold
        id="hook-orca-features"
        title="Orca 功能"
        value={snap.orca.connected ? "已连接" : "未连接"}
        open={openSections.has("hook-orca-features")}
        onToggle={() => toggleSection("hook-orca-features")}
      >
        <OrcaFeaturesSection snap={snap} onCompose={onCompose} />
      </MobileFold>

      <MobileFold
        id="hook-git"
        title="Git 标准"
        value={`${snap.git.repos.filter((r) => r.isRepo).length} 个仓`}
        open={openSections.has("hook-git")}
        onToggle={() => toggleSection("hook-git")}
      >
        <GitSection snap={snap} />
      </MobileFold>

      <MobileFold
        id="hook-institution"
        title="工程制度"
        value={snap.institution.text ? "全文，按节折叠" : "还没读到"}
        open={openSections.has("hook-institution")}
        onToggle={() => toggleSection("hook-institution")}
      >
        <InstitutionSection snap={snap} />
      </MobileFold>

      {running.length === 0 && stuck.length === 0 && (
        <span id="hook-running" className="block scroll-mt-3" />
      )}
      {(running.length > 0 || stuck.length > 0) && (
        <MobileFold
          id="hook-running"
          title="正在做的事"
          value={`${running.length} 件正在做${stuck.length ? ` · ${stuck.length} 件可能卡住` : ""}`}
          open={openSections.has("hook-running")}
          onToggle={() => toggleSection("hook-running")}
        >
        <div className="space-y-3">
          <h2 className="px-1 sec-title">
            正在做的事
          </h2>
          <div className="grp grp-divide">
          {[...running, ...stuck].slice(0, 5).map((t) => (
            <TaskChatCard
              key={t.id}
              snap={snap}
              t={t}
              now={now}
              onOpen={onOpenTask}
              onTalk={onTalkTask}
            />
          ))}
          </div>
          <button
            type="button"
            onClick={onGoTasks}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
          >
            看全部任务
          </button>
        </div>
        </MobileFold>
      )}

      {latest.length === 0 && <span id="hook-latest" className="block scroll-mt-3" />}
      {latest.length > 0 && (
        <MobileFold id="hook-latest" title="动态" value={`${latest.length} 条最近消息`} open={openSections.has("hook-latest")} onToggle={() => toggleSection("hook-latest")}><div className="space-y-3">
          <h2 className="px-1 sec-title">
            动态
          </h2>
          <div className="grp grp-divide">
          {latest.map((m) => (
            <div key={m.id} className="flex items-start gap-3 px-5 py-4">
              <button
                type="button"
                aria-label={`打开 ${displayName(m.from)} 的对话`}
                onClick={() => onBot(m.from)}
                className="grid min-h-[48px] min-w-[48px] shrink-0 place-items-center rounded-full"
              >
                <Avatar name={m.from} chief={isChief(m.from, m.fn)} size={52} />
              </button>
              <div className="min-w-0 flex-1 pt-1">
                <p className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-[16px] font-semibold text-[var(--text)]">
                    {displayName(m.from)}
                  </span>
                  <span className="text-[13px] text-[var(--dim)]">
                    {kindLabel(m.kind)}
                    {m.to ? `，说给${displayName(m.to)}` : ""} · {platformTag(m.model, m.effort, m.from, m.fn)}
                  </span>
                  <span className="ml-auto text-[13px] tabular-nums text-[var(--faint)]">
                    {clockText(m.time)}
                  </span>
                </p>
                <div className="mt-1">
                  <ExpandableText text={cleanRecordText(m.text)} />
                </div>
              </div>
            </div>
          ))}
          </div>
          <button
            type="button"
            onClick={onGoGroup}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
          >
            看大家的全部记录
          </button>
        </div></MobileFold>
      )}
        </div>
      </HomeSubpage>}
    </div>
  );
}


// 待我定共用口径：infra 里等拍板且还没定的待办数。
function infraWaiting(snap: Snapshot, hidden: ReadonlySet<string>): number {
  return snap.infra.todos.filter(
    (t) => t.dispatchTo === "等拍板" && !hidden.has(infraDecisionKey(t.title)),
  ).length;
}

// 待我定全站同一口径：任务拍板 + 等拍板待办 + 额度告警 + Orca 决策门，
// 已定的全部扣掉。底栏/侧栏角标、待我定页首句、任务页汇总都用这个数，
// 选一张少一张。
function waitingDecisionCount(
  snap: Snapshot,
  hidden: ReadonlySet<string>,
  decided: ReadonlyMap<string, DecisionEntry>,
  now: number,
): number {
  return (
    openGates(snap.tasks, hidden).length +
    infraWaiting(snap, hidden) +
    quotaAlertWindows(snap).filter((w) => !quotaWindowDecided(w, decided, now))
      .length +
    snap.orca.gates.filter(
      (g) => g.status !== "resolved" && !orcaGateDecided(g, hidden),
    ).length +
    snap.sessionsLive.waitingForYou.filter((w) => !hidden.has(`approval:${w.id}`)).length +
    snap.contextLive.approvals.filter((a) => contextApprovalPending(a)).length
  );
}

// ---------- console-infra 真数据上屏 ----------
// 待办/派活/进化账本来自宿主落盘 console-infra.json（快照 infra 字段，
// 页面优先读快照真数据；生成时间常显，过期降灰明标）。
const EVO_KIND: Record<string, string> = {
  idea: "想法",
  verify: "验证",
  mistake: "犯错",
  correct: "纠错",
};

function InfraFresh({ snap }: { snap: Snapshot }) {
  const now = useNow(30000);
  const ms = parseTime(snap.infra.generatedAt);
  if (ms === null) return null;
  const age = now - ms;
  return (
    <div className="compact-fresh"><span>数据 {ageText(age)}{age > 30 * 60 * 1000 ? " · 已过期，下面的数可能不准" : ""}</span>{snap.infra.source && <details className="compact-source"><summary>来源</summary><p>{snap.infra.source}</p></details>}</div>
  );
}

// 任务页：待办像项目群里的一条条消息，带负责人和派活模型，
// 免费可派明标，等拍板的不自动派。
function InfraTodoSection({ snap, onGoDecision }: { snap: Snapshot; onGoDecision: () => void }) {
  const { hidden: decidedHidden, decided } = useDecisionsCtx();
  const todos = snap.infra.todos;
  if (todos.length === 0) return null;
  return (
    <section aria-label="主动待办" className="mb-5 space-y-2">
      <h2 className="px-1 sec-title">主动待办</h2>
      <InfraFresh snap={snap} />
      <div className="grp grp-divide">
        {todos.map((t) => (
          <div key={t.title} className="px-5 py-3.5">
            <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-[16px] font-semibold leading-6 text-[var(--text)]">{t.title}</span>
              {t.free && (
                <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--accent)]">
                  免费可派
                </span>
              )}
              {t.dispatchTo === "等拍板" &&
                (decidedHidden.has(infraDecisionKey(t.title)) ? (
                  <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--accent)]">
                    已定：{decided.get(infraDecisionKey(t.title))?.option ?? ""}
                  </span>
                ) : (
                  <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-[12px] font-semibold text-[var(--dim)]">
                    等你定
                  </span>
                ))}
            </p>
            <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">
              {t.owner}负责
              {t.model ? ` · 派 ${t.model}` : ""}
              {t.lastActivity ? ` · 最后活动 ${t.lastActivity}` : ""}
            </p>
            <p className="text-[13px] leading-5 text-[var(--dim)]">
              {t.dispatchTo === "等拍板" ? "你要决定：这件等你点头, 点下面去定; 不定就先放着。" : "你要决定：不用管, 统筹按专长派。"}
            </p>
            {t.fallback.length > 1 && (
              <p className="text-[13px] leading-5 text-[var(--faint)]">
                不行就依次换：{t.fallback.join(" → ")}
              </p>
            )}
            {t.filtered.length > 0 && (
              <p className="text-[13px] leading-5 text-[var(--faint)]">
                没派更贵的：{t.filtered.join("、")}
              </p>
            )}
            {t.dispatchTo === "等拍板" &&
              !decidedHidden.has(infraDecisionKey(t.title)) && (
              <button
                type="button"
                aria-label={`去待我定处理${t.title}`}
                onClick={onGoDecision}
                className="mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-5 py-2 text-[15px] font-semibold text-[var(--on-accent)]"
              >
                去定这件事
              </button>
            )}
          </div>
        ))}
      </div>
      {snap.infra.freeCount > 0 && (
        <p className="px-1 text-[14px] leading-6 text-[var(--dim)]">
          免费可派 {snap.infra.freeCount} 件。{snap.infra.freeNote}。
        </p>
      )}
    </section>
  );
}

// 待我定：等拍板的待办一条会话只问一个决定。选择服务端落盘
// （key = infra:标题），选完卡消失，回来/刷新/刷快照都不复活。
function InfraDecisionCard({ snap }: { snap: Snapshot }) {
  const { cardHidden } = useDecisionsCtx();
  const waiting = snap.infra.todos.filter(
    (t) =>
      t.dispatchTo === "等拍板" && !cardHidden.has(infraDecisionKey(t.title)),
  );
  const list = useListLimit(waiting.length, TOP_CARD_INITIAL);
  if (waiting.length === 0) return null;
  return (
    <>
      {waiting.slice(0, list.limit).map((t) => (
        <InfraDecisionItem key={t.title} title={t.title} />
      ))}
      <ListMoreFooter label="基础设施待定" total={waiting.length} list={list} />
    </>
  );
}

function InfraDecisionItem({ title }: { title: string }) {
  const { justDecided, decide, undo } = useDecisionsCtx();
  const key = infraDecisionKey(title);
  const [sending, setSending] = useState("");
  const [error, setError] = useState("");
  const chosen = justDecided[key] ?? "";
  const choose = async (opt: string) => {
    if (sending || chosen) return;
    setSending(opt);
    setError("");
    try {
      await decide({
        key,
        title,
        option: opt,
        messageText: `「${title}」我定了：${opt}。按这个办。`,
      });
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。卡还在，再点一次。`,
      );
    } finally {
      setSending("");
    }
  };
  return (
    <section aria-label={`等你定：${title}`} className="grp px-5 py-4">
      <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">{title}</p>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
        这件等你定。你定了才动。
      </p>
      {chosen ? (
        <DecidedRow
          option={chosen}
          onUndo={() =>
            undo({
              key,
              title,
              option: chosen,
              messageText: `「${title}」刚才点的「${chosen}」作废，我撤销了，等我重新定。`,
            })
          }
        />
      ) : (
        <div className="mt-3 flex flex-wrap gap-2">
          {["我验完了，没问题", "先放着，等我叫", "让总指挥先自查一遍"].map((opt) => (
            <button
              key={opt}
              type="button"
              aria-label={`${title}：${opt}`}
              disabled={!!sending}
              onClick={() => void choose(opt)}
              className="flex min-h-[48px] items-center rounded-full bg-[var(--accent-soft)] px-4 py-2 text-[15px] font-medium text-[var(--accent)] disabled:opacity-60"
            >
              {sending === opt ? "保存中…" : opt}
            </button>
          ))}
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </section>
  );
}

// 奖惩榜：进化账本（想法/验证/犯错/纠错真实记分）+ 纠错规则晋升状态。
function EvolutionSection({ snap }: { snap: Snapshot }) {
  const [ledgerTab, setLedgerTab] = useState<"records" | "rules">("records"); const [kind,setKind]=useState("all");const [ruleFilter,setRuleFilter]=useState("all");
  const evo = snap.infra.evolution;
  const rules = snap.infra.rules;
  if (evo.scores.length === 0 && evo.recent.length === 0 && rules.length === 0)
    return null;
  const kinds=[...new Set<string>(evo.recent.map(r=>r.kind))];const sums=kinds.map(k=>({k,total:evo.recent.filter(r=>r.kind===k).reduce((a,r)=>a+r.points,0)}));const max=Math.max(1,...sums.map(x=>Math.abs(x.total)));
  return (
    <section aria-label="进化记录" className="grp compact-ledger">
      <h3 className="sec-title">进化记录</h3>
      <InfraFresh snap={snap} />
      {evo.scores.length > 0 && (
        <div className="micro-ledger-scores" aria-label="积分汇总">
          {evo.scores.map((sc) => (
            <div key={sc.who}><span>{sc.who}</span><strong>{sc.points}<small> 分</small></strong></div>
          ))}
        </div>
      )}
      <div className="micro-ledger-tabs" role="group" aria-label="分类">
        <button type="button" aria-pressed={ledgerTab === "records"} onClick={() => setLedgerTab("records")}>积分记录 <small>{evo.recent.length}</small></button>
        <button type="button" aria-pressed={ledgerTab === "rules"} onClick={() => setLedgerTab("rules")}>纠错规则 <small>{rules.length}</small></button>
      </div>
      {ledgerTab==="records"&&sums.length>0&&<div className="p-3 space-y-2"><p className="wx3-meta">近期记录净变化（非历史总分）</p><b className="text-2xl">{evo.recent.reduce((a,r)=>a+r.points,0)} 分</b>{sums.map(x=><button type="button" key={x.k} aria-pressed={kind===x.k} className="min-h-[44px] w-full flex items-center gap-2 text-sm" onClick={()=>setKind(kind===x.k?"all":x.k)}><span className="w-20 text-left">{EVO_KIND[x.k]??x.k}</span><span className="flex-1 h-2 rounded-full bg-[var(--surface-alt)] overflow-hidden"><span className="block h-full transition-all" style={{width:`${Math.abs(x.total)/max*100}%`,background:x.total<0?"var(--red)":"var(--accent)"}}/></span><b>{x.total>0?"+":""}{x.total}</b></button>)}<button className="min-h-[44px] text-sm" onClick={()=>setKind("all")}>全部积分记录</button></div>}
      {ledgerTab==="rules"&&<ApprovedTabs label="纠错规则状态" value={ruleFilter} onChange={setRuleFilter} items={[{id:"all",label:`全部 ${rules.length}`},{id:"promoted",label:`已晋升 ${rules.filter(r=>r.promoted).length}`},{id:"candidate",label:`候选 ${rules.filter(r=>!r.promoted).length}`}]}/>}
      {ledgerTab === "records" && evo.recent.length === 0 && <p className="micro-ledger-empty">暂无积分记录</p>}
      {ledgerTab === "records" && evo.recent.length > 0 && (
        <ul className="compact-ledger-list">
          {[...evo.recent].reverse().filter(r=>kind==="all"||r.kind===kind).map((r, i) => (
            <li
              key={`${r.ts}-${r.kind}-${i}`}
              className="compact-ledger-entry"
            >
              <span className="compact-ledger-kind">{EVO_KIND[r.kind] ?? r.kind}<small title={r.ts}>{chatTimeLabel(r.ts) || r.ts}</small></span>
              <span
                className={`compact-ledger-points ${r.points < 0 ? "text-[var(--red)]" : "text-[var(--accent)]"}`}
              >
                {r.points > 0 ? `+${r.points}` : r.points}
              </span>
              <span className="compact-ledger-text">{r.text}</span>
            </li>
          ))}
        </ul>
      )}
      {ledgerTab === "rules" && rules.length === 0 && <p className="micro-ledger-empty">暂无纠错规则</p>}
      {ledgerTab === "rules" && rules.length > 0 && (
        <div className="micro-ledger-rule-body">
          <ul className="compact-rule-list">
            {rules.filter(r=>ruleFilter==="all"||(ruleFilter==="promoted"?r.promoted:!r.promoted)).map((r) => (
              <li
                key={r.rule}
                className="flex flex-wrap items-center gap-x-2 text-[14px] leading-6 text-[var(--dim)]"
              >
                <span className="min-w-0 flex-1">{r.rule}</span>
                <span
                  className={`shrink-0 rounded-full px-2 py-0.5 text-[12px] font-semibold ${
                    r.promoted
                      ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--dim)]"
                  }`}
                >
                  {r.promoted ? "已晋升守则" : "候选"}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function MobileDecision({
  snap,
  chiefName,
  unreplied,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onOpenTask,
  onTalkTask,
  onChiefInbox,
}: {
  snap: Snapshot;
  chiefName: string;
  unreplied: number;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpenTask: (t: Task) => void;
  onTalkTask: (t: Task) => void;
  onChiefInbox: () => void;
}) {
  const now = useNow(30000);
  const { hidden: decidedHidden, cardHidden, decided, justDecided } =
    useDecisionsCtx();
  const gates = openGates(snap.tasks, cardHidden);
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  // 先筛可见件再限量（加速前端26返工，同 ChatHome）：已决定隐藏件
  // 不占名额、不入页脚共N，刚点件保留已定+撤销卡。
  const orcaGates = snap.orca.gates.filter(
    (g) =>
      g.status !== "resolved" &&
      (justDecided[orcaDecisionKey(g.id)] ||
        !orcaGateDecided(g, decidedHidden)),
  );
  const orcaList = useListLimit(orcaGates.length, TOP_CARD_INITIAL);
  const verify = snap.tasks.filter((t) => t.status === "VERIFYING");
  const stuck = snap.tasks.filter((t) => taskGroup(t, now) === "stuck");
  // 性能（加速前端23）：三折叠区闭合时内容全量挂载（其余决策卡每卡
  // 多按钮+状态、审批/配额卡与桌面树重复渲染），首次展开才挂载、
  // 展开后保挂载保内部状态（与加速前端22任务页同法）；summary 文案/
  // 件数不变。「其他要定的事」自动展开条件成立时直接挂载——含挂载后
  // 数据后到/gates 清零才变真（刑部审加速前端23条件C1）：渲染认
  // otherEverOpen || otherAutoOpen，不靠程序化 open 的 toggle 事件兜底。
  const otherAutoOpen = waiting > 0 && gates.length === 0;
  const [gatesEverOpen, setGatesEverOpen] = useState(false);
  const [otherEverOpen, setOtherEverOpen] = useState(() => otherAutoOpen);
  const [verifyEverOpen, setVerifyEverOpen] = useState(false);
  // 决策本身在最前面（参考图）：第一件一屏定完，证据在卡里折叠；
  // 其余同类卡、验收、卡住全部收进折叠，不先读报告再决定。
  return (
    <div className="space-y-3">
      <p className="compact-decision-status" role="status">
        {waiting > 0 ? `${waiting} 件等你定` : "暂无待你决定的事项"}
        {unreplied > 0 ? ` · ${unreplied} 条等回复` : waiting > 0 ? "" : "，统筹自己推进"}
      </p>
      {gates.length > 0 ? (
        <section aria-label="等你拍板" className="space-y-3">
          <DecisionFrontHeader index={1} total={gates.length} />
          <DecisionOptionCard
            key={gates[0].id}
            t={gates[0]}
            now={now}
            chiefName={chiefName}
            onChoose={onChooseDecision}
            onUndo={onUndoDecision}
            onWriteOwn={onWriteOwn}
            onOpen={onOpenTask}
          />
          {gates.length > 1 && (
            <details className="rounded-[20px] bg-[var(--surface)] px-4 ring-1 ring-[var(--border)]" onToggle={(e) => { if (e.currentTarget.open) setGatesEverOpen(true); }}>
              <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
                后面还有 {gates.length - 1} 件，定完这件再看
              </summary>
              {gatesEverOpen && (
              <div className="space-y-3 pb-4">
                {gates.slice(1).map((t) => (
                  <DecisionOptionCard
                    key={t.id}
                    t={t}
                    now={now}
                    chiefName={chiefName}
                    onChoose={onChooseDecision}
                    onUndo={onUndoDecision}
                    onWriteOwn={onWriteOwn}
                    onOpen={onOpenTask}
                  />
                ))}
              </div>
              )}
            </details>
          )}
        </section>
      ) : null}
      <details className="compact-detail compact-decision-section" open={otherAutoOpen ? true : undefined} onToggle={(e) => { if (e.currentTarget.open) setOtherEverOpen(true); }}>
        <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
          其他要定的事
        </summary>
        {(otherEverOpen || otherAutoOpen) && (
        <div className="pb-4">
          <div className="space-y-3">
            <ContextApprovalCards snap={snap} />
            <ApprovalCards snap={snap} chiefCn={chiefName} />
            <OverLimitCards />
            <InfraDecisionCard snap={snap} />
            <QuotaAlertCards snap={snap} />
            {orcaGates.slice(0, orcaList.limit).map((g) => (
              <OrcaGateCard key={g.id} gate={g} />
            ))}
            <ListMoreFooter label="Orca待定卡片" total={orcaGates.length} list={orcaList} />
          </div>
        </div>
        )}
      </details>
      {(verify.length > 0 || stuck.length > 0) && (
        <details className="compact-detail compact-decision-section" onToggle={(e) => { if (e.currentTarget.open) setVerifyEverOpen(true); }}>
          <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
            等验收 {verify.length} 件 · 可能卡住 {stuck.length} 件
          </summary>
          {verifyEverOpen && (
          <div className="space-y-3 pb-4">
            {[...verify, ...stuck].slice(0, 10).map((t) => (
              <button key={t.id} type="button" onClick={() => onOpenTask(t)}
                className="flex min-h-[48px] w-full items-center gap-2 py-2 text-left text-[14px] text-[var(--text)]">
                <span className="min-w-0 flex-1">{plainTaskTitle(t)}</span>
                <span className="shrink-0 text-[13px] text-[var(--dim)]">{STATUS_LABEL[t.status]} · 去看</span>
              </button>
            ))}
          </div>
          )}
        </details>
      )}
      <button
        type="button"
        onClick={onChiefInbox}
        className="compact-more"
      >
        直接跟总指挥说话
      </button>
    </div>
  );
}

// 任务页（2026-12-14 换实现）：不用堆叠交互栏，改简洁分组卡片流。
// 搜索独立一行，筛选横向滑动 chips 吸顶，任务按状态分组上下滑动，
// 每条一张简洁卡，点卡展开目标/证据/操作，长内容折叠，按钮 ≥48px。
type TaskBucket = "gate" | "doing" | "verify" | "blocked" | "waiting" | "done";

function MobileTaskCard({
  snap,
  t,
  now,
  bucket,
  decided,
  bots,
  onOpen,
  onTalk,
  onGoDecision,
  onComposeTask,
  onChooseDecision,
  onUndoDecision,
}: {
  snap: Snapshot;
  t: Task;
  now: number;
  bucket: TaskBucket;
  decided?: boolean;
  bots: Bot[];
  onOpen: (t: Task) => void;
  onTalk: (t: Task) => void;
  onGoDecision: () => void;
  onComposeTask: (t: Task, verb: string) => void;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
}) {
  const { displayName } = usePrefsCtx();
  const [open, setOpen] = useState(false);
  // 新增交互（原 UI 不动）：详情内直接拍板（两步确认+可撤销）、
  // 分配条换人派（选人→确认→发给总指挥派，不冒充直接改账本）。
  const [pendingChoice, setPendingChoice] = useState("");
  const [sentChoice, setSentChoice] = useState("");
  const [choiceBusy, setChoiceBusy] = useState(false);
  const [choiceError, setChoiceError] = useState("");
  const [assignOpen, setAssignOpen] = useState(false);
  const [pendingAssignee, setPendingAssignee] = useState("");
  const stages: { id: TaskBucket; label: string }[] = [
    { id: "gate", label: "待我定" },
    { id: "waiting", label: "还没开始" },
    { id: "blocked", label: "卡住了" },
    { id: "doing", label: "进行中" },
    { id: "verify", label: "等验收" },
    { id: "done", label: "已完成" },
  ];
  const stageIdx = stages.findIndex((s) => s.id === bucket);
  const submitChoice = async () => {
    if (!pendingChoice || choiceBusy) return;
    setChoiceBusy(true);
    setChoiceError("");
    try {
      await onChooseDecision(t, pendingChoice);
      setSentChoice(pendingChoice);
      setPendingChoice("");
    } catch (e) {
      setChoiceError(`没存上：${e instanceof Error ? e.message : "网络或服务异常"}。决定还没生效，再点一次。`);
    } finally {
      setChoiceBusy(false);
    }
  };
  const undoChoice = async () => {
    if (!sentChoice || choiceBusy) return;
    setChoiceBusy(true);
    setChoiceError("");
    try {
      await onUndoDecision(t, sentChoice);
      setSentChoice("");
    } catch (e) {
      setChoiceError(`撤销没成：${e instanceof Error ? e.message : "网络或服务异常"}。决定还在。`);
    } finally {
      setChoiceBusy(false);
    }
  };
  const stale = taskStale(t, now);
  const lastMs = parseTime(t.lastActivityAt);
  const statusWord = decided
    ? "你已定"
    : stale
      ? "可能卡住"
      : STATUS_LABEL[t.status];
  const actions: { label: string; run: () => void; primary?: boolean }[] =
    bucket === "gate"
      ? [
          { label: "去拍板", run: onGoDecision, primary: true },
          { label: "打开完整页", run: () => onOpen(t) },
        ]
      : bucket === "doing"
        ? [
            {
              label: "催办",
              run: () => onComposeTask(t, "催一下这件的进度，现在到哪了、卡在哪？"),
              primary: true,
            },
            { label: "问总指挥", run: () => onTalk(t) },
            { label: "打开完整页", run: () => onOpen(t) },
          ]
        : bucket === "verify"
          ? [
              {
                label: "验收",
                run: () =>
                  onComposeTask(t, "这件交上来了，验收一下：做到什么样算过、证据够不够？"),
                primary: true,
              },
              { label: "打开完整页", run: () => onOpen(t) },
            ]
          : bucket === "blocked"
            ? [
                {
                  label: "问卡在哪",
                  run: () => onComposeTask(t, "这件卡住了、等前面的事，现在卡在哪、要等谁、谁来解？"),
                  primary: true,
                },
                { label: "打开完整页", run: () => onOpen(t) },
              ]
            : bucket === "waiting"
            ? [
                {
                  label: "派活",
                  run: () => onComposeTask(t, "把这件派出去做，派给谁、什么时候交？"),
                  primary: true,
                },
                { label: "打开完整页", run: () => onOpen(t) },
              ]
            : [{ label: "打开完整页", run: () => onOpen(t) }];
  return (
    <article className="task-card compact-task-row">
      <button
        type="button"
        aria-haspopup="dialog"
        aria-label={`查看任务：${plainTaskTitle(t)}`}
        onClick={() => setOpen(true)}
        className="compact-task-trigger"
      >
        <StatusDot status={t.status} stale={stale} />
        <span className="task-row-title compact-task-title line-clamp-2">{plainTaskTitle(t)}</span>
        <span className="task-row-meta compact-task-meta">{t.owner ? displayName(t.owner) : "统筹在派"}{lastMs !== null ? ` · ${ageText(now - lastMs)}` : ""}</span>
        <span className={`status-word compact-task-status ${/没做成|失败|驳回/.test(statusWord) ? "fail" : bucket === "gate" || bucket === "blocked" || stale || /停住|等待|待/.test(statusWord) ? "wait" : bucket === "doing" ? "run" : bucket === "done" ? "done" : ""}`}>{statusWord}</span>
        <span
          aria-hidden="true"
          className="shrink-0 text-[var(--faint)]"
        >
          ›
        </span>
      </button>
      {open && (
        <HomeSubpage title={plainTaskTitle(t)} onClose={() => setOpen(false)}>
        <div className="grp px-4 py-3 space-y-2"><p className="text-[16px] font-semibold break-words">{plainTaskTitle(t)}</p><p className="text-sm text-[var(--dim)]">{t.owner ? displayName(t.owner) : "统筹在派"} · {statusWord}</p></div>
        <div className="grp compact-task-body px-4 py-3">
          {(() => { const story = plainTaskStory({ title: plainTaskTitle(t), ownerCn: t.owner ? displayName(t.owner) : "", status: t.status, statusWord, stale, acceptance: t.acceptance ? cleanRecordText(t.acceptance) : "", evidence: t.evidence ? cleanRecordText(t.evidence) : "", statusNote: t.statusNote ? cleanRecordText(t.statusNote) : "", decided }); return (
          <div className="space-y-1 text-[15px] leading-6">
            <p className="text-[var(--dim)]">{story.cause}</p>
            <p className="text-[var(--text)]">{story.progress}</p>
            <p className={story.hers ? "font-semibold text-[var(--accent)]" : "text-[var(--dim)]"}>{story.decision}</p>
          </div> ); })()}
          <div aria-label={`现在到哪一步：${stages[stageIdx]?.label ?? statusWord}`} className="flex items-center gap-1 pt-1">
            {stages.map((s, i) => (
              <span key={s.id} className="flex min-w-0 flex-1 flex-col items-center gap-1">
                <span aria-hidden="true" className="h-1.5 w-full rounded-full" style={{ background: i <= stageIdx ? "var(--accent)" : "var(--surface-alt)" }} />
                <span className={`whitespace-nowrap text-[11px] leading-4 ${i === stageIdx ? "font-bold text-[var(--accent)]" : "text-[var(--faint)]"}`}>{s.label}</span>
              </span>
            ))}
          </div>
          <div className="rounded-2xl bg-[var(--surface-alt)] px-3.5 py-3">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[14px] leading-6">
              <span className="text-[var(--dim)]">负责</span>
              <b className="text-[var(--text)]">{t.owner ? displayName(t.owner) : "还没派人"}</b>
              {t.reviewer && <><span aria-hidden="true" className="text-[var(--faint)]">→</span><span className="text-[var(--dim)]">验收</span><b className="text-[var(--text)]">{displayName(t.reviewer)}</b></>}
              <button type="button" aria-expanded={assignOpen} aria-label={`${t.owner ? "换人派" : "派给谁"}：${plainTaskTitle(t)}`} onClick={(e) => { if (assignOpen) returnFocusFromCollapse(e.currentTarget); setAssignOpen((v) => !v); setPendingAssignee(""); }} className="ml-auto flex min-h-[48px] items-center rounded-full bg-[var(--surface)] px-4 py-2 text-[14px] font-medium text-[var(--text)]">
                {assignOpen ? "收起" : t.owner ? "换人派" : "派给谁"}
              </button>
            </div>
            {assignOpen && (
              <div data-collapse-panel className="mt-1">
                <div className="flex flex-wrap gap-2" role="group" aria-label="选派给谁">
                  {bots.filter((b) => b.name !== t.owner).slice(0, 12).map((b) => (
                    <button key={b.name} type="button" aria-pressed={pendingAssignee === b.name} aria-label={`拟派给${displayName(b.name)}${b.fn ? `，${b.fn}` : ""}${b.running ? "，正在干" : b.stale ? "，可能卡住" : ""}`} onClick={() => setPendingAssignee(b.name)} className={`flex min-h-[48px] items-center gap-1.5 rounded-full px-4 py-2 text-[14px] font-medium ${pendingAssignee === b.name ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text)]"}`}>
                      <span aria-hidden="true" style={{ color: b.running ? "var(--green, #2e9e5b)" : b.stale ? "var(--amber, #c98a1b)" : "var(--faint)" }}>●</span>
                      {displayName(b.name)}{b.fn ? <span className="text-[12px] opacity-70">{b.fn}</span> : null}
                    </button>
                  ))}
                  <button type="button" aria-pressed={pendingAssignee === "__chief__"} aria-label="交给负责人定派给谁" onClick={() => setPendingAssignee("__chief__")} className={`flex min-h-[48px] items-center rounded-full px-4 py-2 text-[14px] font-medium ${pendingAssignee === "__chief__" ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text)]"}`}>交给负责人定</button>
                </div>
                {pendingAssignee && (
                  <button type="button" aria-label={pendingAssignee === "__chief__" ? "确认：交给负责人定派给谁" : `确认派给${displayName(pendingAssignee)}`} onClick={() => { setOpen(false); onComposeTask(t, pendingAssignee === "__chief__" ? "这件派给谁由负责人定，定了告诉我派给了谁、什么时候交。" : `把这件${t.owner ? `从${displayName(t.owner)}改派` : "派"}给${displayName(pendingAssignee)}，交接清楚：做到什么样、什么时候交，派完回我一句。`); }} className="mt-2 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-5 py-3 text-[16px] font-medium text-[var(--on-accent)]">
                    {pendingAssignee === "__chief__" ? "确认：交给负责人定" : `确认派给${displayName(pendingAssignee)}`}
                  </button>
                )}
                <p className="mt-1.5 text-[12px] leading-5 text-[var(--faint)]">确认后发给总指挥去派，派完负责人才会变。</p>
              </div>
            )}
          </div>
          {bucket === "gate" && !decided && (
            <div aria-label="直接拍板" className="rounded-2xl ring-1 ring-[var(--accent)] px-3.5 py-3">
              {sentChoice ? (
                <>
                  <p className="text-[15px] font-medium text-[var(--text)]">已定：{sentChoice}。存好了，也发给总指挥了。</p>
                  <button type="button" disabled={choiceBusy} aria-label={`撤销决定：${sentChoice}（${plainTaskTitle(t)}）`} onClick={() => void undoChoice()} className="mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-60">{choiceBusy ? "撤销中…" : "点错了，撤销"}</button>
                </>
              ) : pendingChoice ? (
                <>
                  <p className="text-[15px] font-medium text-[var(--text)]">拟提交：{pendingChoice}。点了确认才生效。</p>
                  <div className="mt-2 flex gap-2">
                    <button type="button" disabled={choiceBusy} aria-label={`确认提交决定：${pendingChoice}`} onClick={() => void submitChoice()} className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-5 py-3 text-[16px] font-medium text-[var(--on-accent)] disabled:opacity-60">{choiceBusy ? "保存中…" : "确认提交"}</button>
                    <button type="button" disabled={choiceBusy} aria-label="再想想，先不提交" onClick={() => setPendingChoice("")} className="flex min-h-[52px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-5 py-3 text-[16px] font-medium text-[var(--text)] disabled:opacity-60">再想想</button>
                  </div>
                </>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {[{ value: "就按这个做", label: "批准 · 就按这个做" }, { value: "先别做", label: "先别做" }, { value: "先放着，我再想想", label: "先放着" }, { value: "交给负责人定", label: "交给负责人定" }].map((o) => (
                    <button key={o.value} type="button" aria-label={`决定：${o.label}（${plainTaskTitle(t)}）`} onClick={() => setPendingChoice(o.value)} className={`flex min-h-[52px] flex-1 items-center justify-center whitespace-nowrap rounded-full px-4 py-3 text-[15px] font-medium ${o.value === "就按这个做" ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"}`}>{o.label}</button>
                  ))}
                </div>
              )}
              {choiceError && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{choiceError}</p>}
            </div>
          )}
          <details className="compact-detail"><summary>派发与模型规则</summary><RouteLine snap={snap} t={t} /></details>
          {t.acceptance && (
            <div>
              <p className="text-[13px] font-semibold text-[var(--faint)]">要做什么 · 目标</p>
              <ExpandableText text={cleanRecordText(t.acceptance)} />
            </div>
          )}
          {t.evidence && (
            <div>
              <p className="text-[13px] font-semibold text-[var(--faint)]">完成了什么</p>
              <ExpandableText text={cleanRecordText(t.evidence)} />
            </div>
          )}
          {t.statusNote && (
            <div>
              <p className="text-[13px] font-semibold text-[var(--faint)]">备注</p>
              <ExpandableText text={cleanRecordText(t.statusNote)} />
            </div>
          )}
          {t.reviewer && (
            <p className="text-[14px] leading-6 text-[var(--dim)]">
              验收人：{displayName(t.reviewer)}
            </p>
          )}
          <div className="compact-actions">
            {actions.map((a) => (
              <button
                key={a.label}
                type="button"
                aria-label={`${a.label}：${plainTaskTitle(t)}`}
                onClick={() => {setOpen(false); a.run();}}
                className={`compact-action ${
                  a.primary
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}
              >
                {a.label}
              </button>
            ))}
          </div>
        </div>
        </HomeSubpage>
      )}
    </article>
  );
}

const mobileTaskListState:{bucket:TaskBucket|"all";query:string;caps:Record<string,number>;owner:string}={bucket:"all",query:"",caps:{},owner:""};
let mobileLensMode: LensMode = "list";
function MobileTasks({
  snap,
  bots,
  chiefName,
  onOpenTask,
  onTalkTask,
  onGoDecision,
  onComposeTask,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onQuickAsk,
}: {
  snap: Snapshot;
  bots: Bot[];
  chiefName: string;
  onOpenTask: (t: Task) => void;
  onTalkTask: (t: Task) => void;
  onGoDecision: () => void;
  onComposeTask: (t: Task, verb: string) => void;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onQuickAsk: (text: string) => void;
}) {
  const [lensMode,setLensMode] = useState<LensMode>(()=>mobileLensMode);
  const now = useNow(30000);
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden, decided } = useDecisionsCtx();
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  const [bucket, setBucket] = useState<TaskBucket | "all">(()=>mobileTaskListState.bucket);
  const [query, setQuery] = useState(()=>mobileTaskListState.query);
  const [caps, setCaps] = useState<Record<string, number>>(()=>mobileTaskListState.caps);
  const [ownerFilter, setOwnerFilter] = useState(()=>mobileTaskListState.owner);
  // 性能（加速前端22）：依赖图/背景两折叠区闭合时不挂载——447 件时
  // 闭合 details 内仍有 1293 个按钮、整页 3109 按钮/19272 DOM 节点，
  // 每次重渲染（轮询/时钟）都要重算依赖分层与任务树，量测切页 2.4–3.3s、
  // 长任务频繁。首次展开才挂载，展开后保持挂载保住内部状态；
  // 件数口径、原 UI 风格、触控尺寸均不变。
  const [dagEverOpen, setDagEverOpen] = useState(false);
  const [bgEverOpen, setBgEverOpen] = useState(false);
  useEffect(()=>{Object.assign(mobileTaskListState,{bucket,query,caps,owner:ownerFilter});},[bucket,query,caps,ownerFilter]);
  const bucketOf = (t: Task): TaskBucket => {
    if (t.status === "待拍板" && !decidedHidden.has(t.id)) return "gate";
    const g = taskGroup(t, now);
    if (g === "done") return "done";
    if (g === "verify") return "verify";
    if (g === "running" || g === "stuck") return "doing";
    if (g === "blocked") return "blocked";
    return "waiting";
  };
  const q = query.trim().toLowerCase();
  const matches = (t: Task) =>
    (!ownerFilter || (t.owner || "__none__") === ownerFilter) &&
    (!q ||
      `${plainTaskTitle(t)} ${t.title} ${t.owner ? displayName(t.owner) : ""}`
        .toLowerCase()
        .includes(q));
  // 新增：按人看分配——谁手上有几件、谁还没派，一点只看他的。
  const ownerCounts = (() => {
    const m = new Map<string, number>();
    for (const t of snap.tasks) if (bucketOf(t) !== "done") m.set(t.owner || "__none__", (m.get(t.owner || "__none__") ?? 0) + 1);
    return [...m.entries()].sort((a, b) => b[1] - a[1]);
  })();
  const byActivity = (list: Task[]) =>
    [...list].sort(
      (x, y) =>
        (parseTime(y.lastActivityAt) ?? 0) - (parseTime(x.lastActivityAt) ?? 0),
    );
  const groups: { id: TaskBucket; label: string; cap: number }[] = [
    { id: "gate", label: "待我定", cap: 15 },
    { id: "doing", label: "进行中", cap: 15 },
    { id: "verify", label: "等验收", cap: 15 },
    { id: "blocked", label: "卡住了 · 等前面的事", cap: 15 },
    { id: "waiting", label: "还没开始", cap: 15 },
    { id: "done", label: "已完成", cap: 10 },
  ];
  const inBucket = (id: TaskBucket) =>
    byActivity(snap.tasks.filter((t) => bucketOf(t) === id && matches(t)));
  const countOf = (id: TaskBucket | "all") =>
    id === "all"
      ? snap.tasks.length
      : snap.tasks.filter((t) => bucketOf(t) === id).length;
  const visibleGroups = groups.filter(
    (g) => bucket === "all" || bucket === g.id,
  );
  const anyShown = visibleGroups.some((g) => inBucket(g.id).length > 0);
  return (
    <div>
      <ChunkBoundary h={49}><Suspense fallback={<ChunkFallback h={49}/>}><WorkLensTabs mode={lensMode} onChange={v=>{mobileLensMode=v;setLensMode(v)}} /></Suspense></ChunkBoundary>
      {lensMode !== "list" ? <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><WorkLens mode={lensMode} snap={snap} titleOf={plainTaskTitle} displayName={displayName} onOpenTask={onOpenTask}/></Suspense></ChunkBoundary> : <>
      <p className="page-lede pb-3">
        {tasksUnwiredOf(snap)
          ? "任务还没接通新数据，下面空着不等于没活干"
          : `共 ${snap.tasks.length} 件 · 做完 ${countOf("done")} 件${waiting > 0 ? ` · ${waiting} 等你定` : ""}${countOf("doing") > 0 ? ` · ${countOf("doing")} 进行中` : ""}`}
      </p>
      {snap.dataStatus?.tasksNote && (
        <p role="status" className="mx-1 mb-2.5 break-words rounded-[16px] bg-[var(--surface)] px-4 py-2.5 text-[13px] leading-5 text-[var(--dim)] ring-1 ring-[var(--border)]">
          {snap.dataStatus.tasksNote}。在干的是人数、这里数的是任务件数，两样分开看。
        </p>
      )}
      <div className="sticky top-0 z-10 -mx-1 bg-[var(--bg)] px-1 pb-2.5 pt-1">
        <input
          type="search"
          aria-label="找任务"
          placeholder="找任务，或找负责的人"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="min-h-[52px] w-full bg-[var(--surface)] px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        <div
          className="chips-scroll mt-1.5 flex gap-2 overflow-x-auto pb-0.5"
          role="group"
          aria-label="按状态筛选任务"
        >
          {(
            [
              { id: "all" as const, label: "全部" },
              ...groups.map((g) => ({ id: g.id, label: g.label })),
            ] as { id: TaskBucket | "all"; label: string }[]
          )
            .filter((g) => g.id === "all" || g.id === bucket || countOf(g.id) > 0)
            .map((g) => (
              <button
                key={g.id}
                type="button"
                aria-pressed={bucket === g.id}
                aria-label={`只看${g.label}的任务，共 ${countOf(g.id)} 件`}
                onClick={() => setBucket(g.id)}
                className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
                  bucket === g.id
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface)] text-[var(--dim)]"
                }`}
              >
                {g.label}{tasksUnwiredOf(snap) ? "" : ` ${countOf(g.id)}`}
              </button>
            ))}
        </div>
        {ownerCounts.length > 1 && (
          <div className="chips-scroll mt-1 flex gap-2 overflow-x-auto pb-0.5" role="group" aria-label="按负责人筛选任务">
            <button type="button" aria-pressed={!ownerFilter} aria-label="看所有人的任务" onClick={() => setOwnerFilter("")} className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${!ownerFilter ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--dim)]"}`}>所有人</button>
            {ownerCounts.map(([owner, n]) => (
              <button key={owner} type="button" aria-pressed={ownerFilter === owner} aria-label={`只看${owner === "__none__" ? "还没派人" : displayName(owner)}手上的任务，共 ${n} 件`} onClick={() => setOwnerFilter(ownerFilter === owner ? "" : owner)} className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${ownerFilter === owner ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--dim)]"}`}>
                {owner === "__none__" ? "还没派人" : displayName(owner)} {n}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="space-y-3">
        {visibleGroups.map((g) => {
          const list = inBucket(g.id);
          if (list.length === 0) return null;
          const cap = caps[g.id] ?? g.cap;
          const shown = list.slice(0, cap);
          return (
            <section key={g.id} aria-label={`${g.label}的任务`}>
              <h2 className="px-1 pb-2 text-[17px] font-bold leading-6 text-[var(--text)]">
                {g.label}
                <span className="ml-1.5 text-[13px] font-normal tabular-nums text-[var(--faint)]">
                  {list.length} 件
                </span>
              </h2>
              <div className="compact-list task-list">
                {shown.map((t) => (
                  <MobileTaskCard
                    key={t.id}
                    snap={snap}
                    t={t}
                    now={now}
                    bucket={g.id}
                    decided={decidedHidden.has(t.id)}
                    bots={bots}
                    onOpen={onOpenTask}
                    onTalk={onTalkTask}
                    onGoDecision={onGoDecision}
                    onComposeTask={onComposeTask}
                    onChooseDecision={onChooseDecision}
                    onUndoDecision={onUndoDecision}
                  />
                ))}
                {list.length > shown.length && (
                  <button
                    type="button"
                    aria-label={`展开${g.label}其余 ${list.length - shown.length} 件任务`}
                    onClick={() =>
                      setCaps((prev) => ({ ...prev, [g.id]: cap + 20 }))
                    }
                    className="compact-more"
                  >
                    还有 {list.length - shown.length} 件，展开看
                  </button>
                )}
              </div>
            </section>
          );
        })}
        <details aria-label="任务依赖图" className="fold grp" onToggle={(e) => { if (e.currentTarget.open) setDagEverOpen(true); }}>
          <summary className="fold-head">依赖关系</summary>
          {dagEverOpen && (
          <div className="fold-body space-y-3">
          <TaskDag
            snap={snap}
            now={now}
            chiefName={chiefName}
            onChooseDecision={onChooseDecision}
            onUndoDecision={onUndoDecision}
            onWriteOwn={onWriteOwn}
            onOpenTask={onOpenTask}
          />
          <BrowserTaskCard snap={snap} onAsk={onQuickAsk} />
          </div>
          )}
        </details>
      <details className="rounded-[20px] bg-[var(--surface)] px-4 ring-1 ring-[var(--border)]" onToggle={(e) => { if (e.currentTarget.open) setBgEverOpen(true); }}>
        <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
          背景：处置区、主动待办、任务树（统筹在处理）
        </summary>
        {bgEverOpen && (
        <div className="pb-3">
          <DispositionCards snap={snap} bots={bots} chiefCn={displayName(chiefName)} />
          <div className="pb-3">
            <OrcaStatusCard snap={snap} />
          </div>
          <InfraTodoSection snap={snap} onGoDecision={onGoDecision} />
          <section aria-label="任务树" className="grp mb-3 px-2 py-2.5">
            <TaskTree snap={snap} onOpenTask={onOpenTask} />
          </section>
        </div>
        )}
      </details>
        {!anyShown && (
          <div className="py-12 text-center">
            <p role="status" className="text-[15px] text-[var(--dim)]">
              {q || bucket !== "all"
                ? "当前筛选没有符合的任务。"
                : snap.dataStatus?.tasksNote
                  ? `${snap.dataStatus.tasksNote}——所以这里看不到任务，不等于现在没活干。`
                  : snap.dataStatus?.ageSec == null
                    ? "这里没有任务。还没接上数据时这里为空，不等于没活——回总览看顶部说明，或在仓库根跑 npm run doctor 看怎么接。"
                    : "这里没有任务。"}
            </p>
            {(q || bucket !== "all") && (
              <button
                type="button"
                aria-label="清除任务搜索和状态筛选"
                onClick={() => { setQuery(""); setBucket("all"); setOwnerFilter(""); }}
                className="mt-2 min-h-[48px] rounded-full bg-[var(--surface)] px-4 py-2 text-sm font-medium text-[var(--text)]"
              >
                清除筛选
              </button>
            )}
          </div>
        )}
      </div>
      </>}
    </div>
  );
}

// ---------- 实时搜查（realtime_watch 状态） ----------
// 数据来自后端 realtime_search.py 读 realtime_watch 的账本后写出的快照；
// 「谁在干」放摘要卡，「更多 → 实时搜查」放全部源与变化事件。
type RealtimeSource = {
  name: string;
  url: string;
  type: string;
  interval: number;
  status: "ok" | "nochange" | "error" | "never" | string;
  rawStatus?: string;
  lastCheckedAt: string;
  lastCheckedAgeSec: number | null;
  items: number;
  fails: number;
  lastError: string;
  hub: string;
  nextCheckAt: string;
  baseline: boolean;
  stale: boolean;
  latestEventAt: string;
  latestEventTitle: string;
};
type RealtimeEvent = {
  seq: number;
  at: string;
  source: string;
  sourceUrl?: string;
  kind: string;
  title: string;
  link: string;
  updated: string;
  summaryLen: number;
  diff: string;
};
type RealtimeData = {
  schema: string;
  generatedAt: string;
  stateDir?: string;
  wired?: boolean;
  readError?: string;
  daemon: { running: boolean; pid: number | null; startedAt?: string; logAgeSec?: number | null };
  seq?: number;
  pending?: number;
  counts: {
    sources: number;
    ok: number;
    noChange: number;
    errors: number;
    newEntries: number;
    pageChanges: number;
    hubPushes: number;
  };
  eventsTotal?: number;
  eventsShown?: number;
  lastCheckedAt?: string;
  lastCheckedAgeSec?: number | null;
  sources: RealtimeSource[];
  events: RealtimeEvent[];
  errors: { source: string; error: string }[];
};
const RT_STATUS: Record<string, { text: string; cls: string }> = {
  ok: { text: "正常", cls: "bg-[var(--surface-alt)] text-[var(--green)]" },
  nochange: { text: "没变化", cls: "bg-[var(--surface-alt)] text-[var(--dim)]" },
  error: { text: "失败", cls: "bg-[var(--accent-soft)] text-[var(--red)]" },
  never: { text: "还没查", cls: "bg-[var(--surface-alt)] text-[var(--faint)]" },
};
const RT_KIND: Record<string, string> = {
  new_entry: "新条目",
  page_changed: "页面变化",
  hub_push: "推送到达",
};
const rtStatus = (s: string) => RT_STATUS[s] ?? RT_STATUS.never;
const rtChecked = (iso: string, now: number) => {
  const ms = parseTime(iso);
  return ms === null ? "还没查过" : `${listTimeLabel(iso)} · ${ageText(Math.max(0, now - ms))}`;
};


function GoalEntry({resources=false,snapshot}:{resources?:boolean;snapshot?:SanshengData|null}){
  const [open,setOpen]=useState(false);
  const title=resources?"职能保底与资源":"目标指挥台";
  return <div className="grp mb-3 overflow-hidden">
    <HomePageRow title={title} value={resources?"席位 · 线路 · 并发":"计划 · 待办 · 成果 · 终端"} onClick={()=>setOpen(true)}/>
    {open&&<HomeSubpage title={title} onClose={()=>setOpen(false)}>
      <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><GoalControls resources={resources}/></Suspense></ChunkBoundary>
      {snapshot&&<div className="grp p-4"><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><GoalRuntimePanel value={snapshot.goalRuntime} generatedAt={snapshot.generatedAt}/></Suspense></ChunkBoundary></div>}
    </HomeSubpage>}
  </div>
}
// ---------- 三省六部（调度管家制度看板） ----------
// 数据来自后端 sansheng.py 快照；「更多 → 三省六部」看角色/流转/封驳/管家巡检。
type SanshengData = {
  goalRuntime?:unknown; resources?:unknown;
  schema: string; generatedAt: string; wired?: boolean;
  readError?: string; stuckMin?: number; stale?: boolean; staleReason?: string;
  roles: { role: string; duty: string; who: string }[];
  departments: { dept: string; duty: string; who: string }[];
  stages: { key: string; label: string; count: number }[];
  tasks: { id: string; title: string; stage: string; dept: string; who: string;
           lastActivityAt: string; rejections?: { reason: string; at: string }[] }[];
  rejections: { task: string; reason: string; at: string }[];
  patrol: { task: string; kind: string; text: string }[];
};
function RealtimeSearchCard({
  data,
  now,
  onOpen,
}: {
  data: RealtimeData | null;
  now: number;
  onOpen: () => void;
}) {
  if (!data) {
    return (
      <section aria-label="实时搜查" className="grp px-5 py-4">
        <p className="text-[17px] font-bold leading-6 text-[var(--text)]">实时搜查</p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          暂无搜查数据。
        </p>
      </section>
    );
  }
  const c = data.counts;
  const recent = [...data.events].slice(-3).reverse();
  return (
    <section aria-label="实时搜查" className="grp px-5 py-4">
      <div className="flex items-baseline gap-2">
        <p className="min-w-0 flex-1 text-[17px] font-bold leading-6 text-[var(--text)]">
          实时搜查
        </p>
        <span
          className={`shrink-0 rounded-full px-2.5 py-1 text-[12px] font-medium ${
            data.daemon.running
              ? "rt-daemon-running bg-[var(--surface-alt)] text-[var(--green)]"
              : "bg-[var(--accent-soft)] text-[var(--red)]"
          }`}
        >
          <span aria-hidden="true" className="rt-daemon-dot">●</span>
          {data.daemon.running ? "常驻在跑" : "常驻没在跑"}
        </span>

      </div>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
        {c.sources} 个源 · 最后查 {rtChecked(data.lastCheckedAt ?? "", now)} ·{" "}
        {data.eventsTotal ?? c.newEntries + c.pageChanges + c.hubPushes} 条变化
        {c.errors > 0 ? ` · ${c.errors} 个源失败` : ""}
      </p>
      {data.sources.length > 0 && (
        <ul className="grp-divide mt-2 border-t border-[var(--border)]">
          {data.sources.slice(0, 5).map((s, si) => {
            const st = rtStatus(s.status);
            return (
              <li
                key={s.url}
                className="rt-card-row flex items-baseline gap-2 py-1.5 text-[14px] leading-5"
                style={{ animationDelay: `${Math.min(si, 8) * 45}ms` }}
              >
                <span className="one-line min-w-0 flex-1 font-medium text-[var(--text)]">
                  {s.name}
                </span>
                <span className="shrink-0 text-[12px] tabular-nums text-[var(--dim)]">
                  {rtChecked(s.lastCheckedAt, now)}
                </span>
                <span
                  className={`shrink-0 rounded-full px-2 py-0.5 text-[12px] font-medium ${st.cls}`}
                >
                  {st.text}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {recent.length > 0 && (
        <div className="mt-2 border-t border-[var(--border)] pt-2">
          <p className="text-[13px] font-semibold text-[var(--text)]">最近变化</p>
          {recent.map((e) => (
            <p
              key={`${e.seq}-${e.source}-${e.at}`}
              className="one-line mt-0.5 text-[13px] leading-5 text-[var(--dim)]"
            >
              <span className="font-medium text-[var(--text)]">{e.source}</span>
              {" · "}
              {e.title || RT_KIND[e.kind] || e.kind}
              {" · "}
              {listTimeLabel(e.at)}
            </p>
          ))}
        </div>
      )}
      <button
        type="button"
        onClick={onOpen}
        className="rt-open-btn mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 text-[15px] font-medium text-[var(--accent)]"
      >
        看全部搜查源和变化
      </button>
    </section>
  );
}


function MobileAgents({
  snap,
  bots,
  activityBots = [],
  chief,
  fnOrder,
  honors,
  tasks,
  rooms,
  dataMs,
  now,
  pushMode,
  realtime,
  onOpenRealtime,
  onSingle,
  onProfile,
  onOpenRoom,
  onOpenHonors,
}: {
  snap: Snapshot;
  bots: Bot[];
  activityBots?: Bot[];
  chief: Bot | null;
  fnOrder: string[];
  honors: Map<string, HonorRow>;
  tasks: Task[];
  rooms: RoomListItem[];
  // 数据本身的更新时间（心跳/文件时间取新），不是页面读取时间。
  dataMs: number | null;
  now: number;
  // SSE 推送真状态：live=推送中，fallback=SSE 没接上明标轮询，off=自动关。
  pushMode?: "live" | "fallback" | "off";
  realtime: RealtimeData | null;
  onOpenRealtime: () => void;
  onSingle: (bot: Bot) => void;
  onProfile: (bot: Bot) => void;
  onOpenRoom: (room: RoomRef) => void;
  onOpenHonors: () => void;
}) {
  const { displayName } = usePrefsCtx();
  void onSingle;
  const [query, setQuery] = useState("");
  const [backstage,setBackstage]=useState(false);
  const [backTab,setBackTab]=useState("run");
  const [onlyRunning, setOnlyRunning] = useState(false);
  const [showAllStuck, setShowAllStuck] = useState(false);
  // 2026-12-18 增补（只增加）：状态筛选片 + 最近活动优先，原列表/群行原样。
  const [statusFilter, setStatusFilter] = useState<"" | "running" | "stuck" | "idle">("");
  const [sortRecent, setSortRecent] = useState(false);
  // 首屏汇总口径（与下面列表同一套三档，buildBots 算好）：10 分钟内
  // 有活动 = 在干；10–30 分钟 = 可能卡住；超 30 分钟/没记录 = 已停，
  // 不算在干。等验收 = VERIFYING 任务件数。
  const runningBots = bots.filter((b) => b.running);
  // 首屏在干以实时会话为准（sessions-live 30 秒一更）；名册口径只作补充，
  // 不再让历史名册的「0 人在干」盖住真正在干的会话。
  // 过期明标 (P4): 会话数据超 2 分钟没更新, 不拿旧 running 当现况
  const sessMs = parseTime(snap.sessionsLive.generatedAt);
  const sessAgeMin = sessMs === null ? null : Math.floor((Date.now() - sessMs) / 60000);
  const liveRunning = sessAgeMin !== null && sessAgeMin >= 2
    ? `数据过期${sessAgeMin}分钟, 最后 ${snap.sessionsLive.counts.running}`
    : snap.sessionsLive.counts.running;
  const stuckBots = bots
    .filter((b) => b.stale)
    .sort((a, b) => (parseTime(a.last) ?? 0) - (parseTime(b.last) ?? 0));
  const verifyingTasks = tasks.filter((t) => t.status === "VERIFYING");
  const shownStuck = showAllStuck ? stuckBots : stuckBots.slice(0, 3);
  // Member lists fold by default: first screen is one row per cluster
  // （群名 + 人数 + 在干活几人）, tap to see the people.
  const q = query.trim().toLowerCase();
  const statusOf = (b: Bot) => b.running ? "running" : b.stale ? "stuck" : "idle";
  const matches = (b: Bot) =>
    (!onlyRunning || b.running) &&
    (!statusFilter || statusOf(b) === statusFilter) &&
    (!q || `${displayName(b.name)} ${b.fn}`.toLowerCase().includes(q));
  const clusters = clusterGroups(bots.filter(matches), fnOrder);
  const flatBots = clusters.flatMap((c) => c.bots);
  const shownBots = sortRecent
    ? [...flatBots].sort((a, b) => (parseTime(b.last) ?? 0) - (parseTime(a.last) ?? 0))
    : flatBots;
  const filtering = Boolean(q || onlyRunning || statusFilter || sortRecent);
  const clearFilters = () => { setQuery(""); setOnlyRunning(false); setStatusFilter(""); setSortRecent(false); };
  const row = (b: Bot) => {
    const line = b.running && b.task
      ? `正在干活：${cleanRecordText(b.task)}`
      : b.stale
        ? "可能卡住了，10 分钟以上没动静"
        : b.stopped
          ? "已停 · 旧记录，不算在干"
          : b.latest || b.thinking
          ? cleanRecordText(b.latest || b.thinking)
          : `做${fnLabel(b.fn)}这块`;
    const h = honors.get(b.name);
    const mc = h ? h.autoMedals.length + h.medals.length : 0;
    return (
      <button
        key={b.name}
        type="button"
        aria-label={`看${displayName(b.name)}的档案`}
        onClick={() => onProfile(b)}
        className="person-row flex w-full items-center text-left hover:bg-[var(--surface-alt)]"
      >
        <Avatar name={b.name} running={b.running} chief={b.name === chief?.name} size={44} />
        <span className="min-w-0 flex-1">
          <span className="compact-person-head">
            <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
              {displayName(b.name)}
              {b.name === chief?.name && (
                <span className="ml-1.5 text-[13px] font-normal text-[var(--faint)]">总指挥</span>
              )}
              {h && !(h.tier === "新手" && mc === 0) && (
                <span className="ml-1.5 rounded-full bg-[var(--surface-alt)] px-2 py-0.5 align-middle text-xs font-medium text-[var(--accent)]">
                  <TierTag tier={h.tier} /> · {h.total} 分{mc > 0 ? ` · ${mc} 章` : ""}
                </span>
              )}
            </span>
            <span className={`person-status ${b.running ? "run" : b.stale ? "stuck" : b.stopped ? "stop" : ""}`}>
              {b.running ? "在干" : b.stale ? "可能卡住" : b.stopped ? "已停" : "待命"}
            </span>
          </span>
          <span className="one-line mt-0.5 block text-[14px] leading-5 text-[var(--dim)]">
            {fnLabel(b.fn)} · {line}
          </span>
          {b.last && <span className="compact-meta block">最近活动 {listTimeLabel(b.last)}</span>}
          {(() => {
            const lastMs = parseTime(b.last);
            if (lastMs === null) return null;
            const ageMin = Math.max(0, (now - lastMs) / 60000);
            const pct = ageMin <= 10 ? 100 - ageMin * 3 : ageMin <= 30 ? 70 - (ageMin - 10) * 2 : Math.max(8, 30 - (ageMin - 30) / 6);
            return <span aria-hidden="true" className="fresh-track"><span
              className={`fresh-fill ${ageMin <= 10 ? "run" : ageMin <= 30 ? "stuck" : "stop"}`}
              style={{ width: `${pct}%` }} /></span>;
          })()}
        </span>
      </button>
    );
  };
  const topHonor = [...honors.values()].sort((a, b) => b.total - a.total)[0];
  return (
    <div>
      <div className="mb-3 space-y-3">
        <QueueBoard bots={bots} />
        <section className="grp"><HomePageRow title="统筹后台情况" value={`${liveRunning} 个会话在干`} onClick={()=>setBackstage(true)}/></section>
        {backstage&&<HomeSubpage title="统筹后台情况" onClose={()=>setBackstage(false)}><ApprovedTabs label="后台情况分类" value={backTab} onChange={setBackTab} items={[{id:"run",label:"运行"},{id:"resource",label:"资源"},{id:"event",label:"巡检与动态"}]}/>
          {backTab==="run"&&<><SessionsLiveCard snap={snap}/><AgentMsgSection bots={bots}/><OrcaStatusCard snap={snap}/></>}
          {backTab==="resource"&&<><ContextPolicyCard snap={snap}/><ContextLogCard snap={snap}/></>}
          {backTab==="event"&&<><PatrolCard snap={snap} pushMode={pushMode}/><RealtimeSearchCard data={realtime} now={now} onOpen={()=>{setBackstage(false);onOpenRealtime();}}/></>}
        </HomeSubpage>}

      </div>
      {/* 首屏先给结论：几人在干、几人可能卡住、几人等验收；
          可能卡住的人紧跟置顶，一行一人，标最后活动时间。 */}
      <section aria-label="谁在干汇总" className="grp mb-3 px-4 py-3.5">
        <p className="text-[17px] font-bold leading-6 text-[var(--text)]">
          {liveRunning} 个会话在干
          {runningBots.length > 0 ? ` · ${runningBots.length} 个名册在干` : ""}
          {stuckBots.length > 0 ? ` · ${stuckBots.length} 人可能卡住` : ""}
          {verifyingTasks.length > 0 ? ` · ${verifyingTasks.length} 件等验收` : ""}
          {activityBots.length > 0 ? ` · ${activityBots.length} 条落盘活动（不计人数）` : ""}
        </p>
        <p
          role="status"
          className="mt-0.5 text-[13px] leading-5 tabular-nums text-[var(--dim)]"
        >
          {dataMs !== null
            ? `数据更新 ${clockText(new Date(dataMs).toISOString())} · ${ageText(now - dataMs)} · ${pushMode === "live" ? "实时更新中" : pushMode === "off" ? "自动更新已关" : "20 秒刷新一次"}`
            : `还没接上数据 · 仓库根跑 npm run doctor 看怎么接 · ${pushMode === "live" ? "实时更新中" : pushMode === "off" ? "自动更新已关" : "20 秒刷新一次"}`}
        </p>
        {stuckBots.length > 0 && (
          <div className="grp-divide mt-2 border-t border-[var(--border)]">
            {shownStuck.map((b) => {
              const lastMs = parseTime(b.last);
              return (
                <button
                  key={b.name}
                  type="button"
                  aria-label={`看${displayName(b.name)}的档案，他可能卡住了`}
                  onClick={() => onProfile(b)}
                  className="flex min-h-[56px] w-full items-center gap-3 py-2 text-left"
                >
                  <Avatar
                    name={b.name}
                    running={false}
                    chief={b.name === chief?.name}
                    size={40}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5 text-[15px] font-semibold leading-5 text-[var(--text)]">
                      <span className="shrink-0 whitespace-nowrap">{displayName(b.name)}</span>
                      <span className="shrink-0 whitespace-nowrap rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--amber)]">
                        可能卡住
                      </span>
                    </span>
                    <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
                      {b.task
                        ? cleanRecordText(b.task)
                        : b.latest || b.thinking
                          ? cleanRecordText(b.latest || b.thinking)
                          : `做${fnLabel(b.fn)}这块`}
                    </span>
                  </span>
                  <span className="shrink-0 text-right text-[12px] leading-4 tabular-nums text-[var(--dim)]">
                    <span className="block">最后活动</span>
                    <span className="block font-medium text-[var(--text)]">
                      {lastMs !== null
                        ? `${chatTimeLabel(b.last)} · ${ageText(Date.now() - lastMs)}`
                        : "没记录"}
                    </span>
                  </span>
                </button>
              );
            })}
            {stuckBots.length > 3 && (
              <button
                type="button"
                aria-label={
                  showAllStuck
                    ? "收起可能卡住的人"
                    : `展开其余 ${stuckBots.length - 3} 个可能卡住的人`
                }
                aria-expanded={showAllStuck}
                onClick={(e) => {
                  if (showAllStuck)
                    returnFocusFromListCollapse(e.currentTarget, e.currentTarget.parentElement, 3);
                  setShowAllStuck((v) => !v);
                }}
                className="flex min-h-[48px] w-full items-center justify-center py-2 text-[15px] font-medium text-[var(--accent)]"
              >
                {showAllStuck
                  ? "收起"
                  : `还有 ${stuckBots.length - 3} 人可能卡住，展开看`}
              </button>
            )}
          </div>
        )}
      </section>
      <ActivityEvidenceSection items={activityBots} limit={5} />
      <button
        type="button"
        aria-label="打开奖惩榜：积分排行榜、授勋章、扣分"
        onClick={onOpenHonors}
        className="grp mb-3 flex min-h-[60px] w-full items-center gap-3 px-4 py-2.5 text-left"
      >
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-[var(--accent)] text-[var(--on-accent)]">
          <Icon d={ICON.medal} size={22} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-[16px] font-bold leading-6 text-[var(--text)]">
            奖惩榜
          </span>
          <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
            {topHonor
              ? `第一 ${displayName(topHonor.bot.name)} ${topHonor.total} 分 · 点开授勋章`
              : "积分排行榜 · 点开授勋章"}
          </span>
        </span>
        <Icon d={ICON.chevRight} size={18} />
      </button>
      <div className="flex items-center gap-2">
        <input
          type="search"
          aria-label="按名字找人"
          placeholder="按名字找人"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="min-h-[48px] min-w-0 flex-1 bg-[var(--surface)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        {query && (
          <button type="button" aria-label="清空找人" onClick={() => setQuery("")}
            className="grid h-12 w-11 shrink-0 place-items-center rounded-full bg-[var(--surface)] text-[var(--dim)]">
            <Icon d={ICON.x} size={18} />
          </button>
        )}
        <button
          type="button"
          aria-pressed={onlyRunning}
          onClick={() => { setOnlyRunning((v) => !v); setStatusFilter(""); }}
          className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-3.5 py-2 text-sm font-medium ${
            onlyRunning
              ? "bg-[var(--accent)] text-[var(--on-accent)]"
              : "bg-[var(--surface)] text-[var(--dim)]"
          }`}
        >
          只看在干活的
        </button>
      </div>
      <div className="chips-scroll dyn-chips" role="group" aria-label="按状态筛选">
        {([
          ["", "全部", bots.length],
          ["running", "在干", bots.filter((b) => statusOf(b) === "running").length],
          ["stuck", "可能卡住", bots.filter((b) => statusOf(b) === "stuck").length],
          ["idle", "待命", bots.filter((b) => statusOf(b) === "idle").length],
        ] as const).map(([id, label, count]) => (
          <button key={label} type="button" aria-pressed={statusFilter === id && !onlyRunning}
            onClick={() => { setStatusFilter(id); setOnlyRunning(false); }}
            className={`dyn-chip ${statusFilter === id && !onlyRunning ? "on" : ""}`}>
            {label}<span className="dyn-chip-n">{count}</span>
          </button>
        ))}
        <button type="button" aria-pressed={sortRecent} onClick={() => setSortRecent((v) => !v)}
          className={`dyn-chip ${sortRecent ? "on" : ""}`}>最近活动优先</button>
      </div>
      {filtering && (
        <p role="status" className="dyn-result-count">
          显示 {shownBots.length} 人
          <button type="button" onClick={clearFilters} className="dyn-clear">清除筛选</button>
        </p>
      )}
      <div className="grp grp-divide mt-3">
        {filtering
          ? shownBots.map(row)
          : clusters.map((c) => {
          const room = rooms.find((r) => r.id === `cluster:${c.fn}`);
          const pv = groupPreview(c.bots, room, displayName);
          return (
            <GroupRow
              key={c.fn}
              title={`${fnLabel(c.fn)}群`}
              count={
                c.bots.length -
                (chief && c.bots.some((b) => b.name === chief.name) ? 1 : 0)
              }
              faces={c.bots.map((b) => b.name)}
              running={c.bots.some((b) => b.running)}
              preview={pv.text}
              at={pv.at}
              unreplied={room?.unreplied ?? 0}
              onOpen={() =>
                onOpenRoom(
                  clusterRoomRef(
                    c.fn,
                    bots.filter((b) => b.fn === c.fn),
                    displayName,
                  ),
                )
              }
            />
          );
        })}
        {clusters.length === 0 && (
          <div className="py-10 text-center">
            <p className="text-[15px] text-[var(--dim)]">没有这样的人。</p>
            {filtering && <button type="button" onClick={clearFilters}
              className="mt-3 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-5 text-[15px] font-medium text-[var(--accent)]">
              清除筛选，看全部</button>}
          </div>
        )}
      </div>
    </div>
  );
}

const TIER_ICON: Record<string,string> = {新手:"tierXinshou",帮手:"tierBangshou",干将:"tierGanjiang",骨干:"tierGugan",主干:"tierZhugan"};
function TierTag({ tier }: { tier: string }) {
  return (
    <span className="inline-flex items-center gap-1 align-middle">
      {TIER_ICON[tier] && <Icon d={TIER_ICON[tier]} size={13} />}
      {tier}
    </span>
  );
}

// 机器日志 → 人话：去掉时间戳、英文状态码换中文、去掉无意义的统计口径。
function humanizeLog(raw: string): string {
  return cleanRecordText(raw)
    .replace(/\d{4}-\d{2}-\d{2}T[\d:.]+Z/g, "")
    .replace(/[（(]\s*[)）]/g, "")
    .replace(/\bDONE\b/g, "做完")
    .replace(/\bREADY\b/g, "可以开工")
    .replace(/\bBLOCKED\b/g, "在等别人")
    .replace(/\bRUNNING\b/g, "在做")
    .replace(/\bVERIFYING\b/g, "等验收")
    .replace(/\bcomms\b/gi, "消息")
    .replace(/\bfeed\b/gi, "名单")
    .replace(/\bAgent\b/g, " 个 AI")
    .replace(/\s+([，。；：、])/g, "$1")
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}

// ---------- CrewVela toolbox: templates / daily / search / feishu ----------

type QuotaData = Snapshot["quota"];
type QuotaWindow = {
  key: string;
  providerLabel: string;
  windowLabel: string;
  remainPct: number | null;
  usedPct: number | null;
  detail: string;
  resetText: string;
  resetAt: string;
};
function quotaWindows(q: QuotaData): QuotaWindow[] {
  const out: QuotaWindow[] = [];
  for (const p of q.providers) {
    for (const lane of p.lanes) {
      const tag = lane.model && lane.model !== "general" ? ` ${lane.model}` : "";
      out.push({
        key: `${p.provider}-5h${tag}`,
        providerLabel: p.label,
        windowLabel: `5小时窗${tag}`,
        remainPct: lane.remain5hPct,
        usedPct: lane.remain5hPct === null ? null : 100 - lane.remain5hPct,
        detail: lane.remain5hPct === null ? "未记录" : `已用 ${100 - lane.remain5hPct}%`,
        resetText: "重置时间待核对",
        resetAt: "",
      });
      out.push({
        key: `${p.provider}-week${tag}`,
        providerLabel: p.label,
        windowLabel: `本周窗${tag}`,
        remainPct: lane.remainWeekPct,
        usedPct: lane.remainWeekPct === null ? null : 100 - lane.remainWeekPct,
        detail: lane.remainWeekPct === null ? "未记录" : `已用 ${100 - lane.remainWeekPct}%`,
        resetText: "重置时间待核对",
        resetAt: "",
      });
    }
    for (const w of p.windows) {
      const remainPct =
        w.remaining !== null && w.total ? Math.round((w.remaining / w.total) * 100) : null;
      out.push({
        key: `${p.provider}-${w.label}`,
        providerLabel: p.label,
        windowLabel: w.label,
        remainPct,
        usedPct: w.usedPct,
        detail:
          w.remaining === null
            ? "未记录"
            : `剩 ${w.remaining}/${w.total ?? "未记录"} · 已用 ${w.usedPct === null ? "未记录" : Math.round(w.usedPct * 10) / 10}%`,
        resetText: w.nextResetAt ? `${clockText(w.nextResetAt)} 重置` : "重置时间待核对",
        resetAt: w.nextResetAt,
      });
    }
  }
  return out;
}


// ---------- shell: sidebar of bots + conversation ----------

function buildBots(snap: Snapshot, routes: Routes | undefined, now: number): Bot[] {
  const byName = new Map<string, Bot>();
  for (const fn of routes?.functions ?? []) {
    for (const a of fn.agents) {
      // 人数两层口径（绽2026-12-20定）：正式人数只算三省六部制度席位；
      // 集群临时Agent是小弟，历史登记归档不计人数。routes 历史小弟
      // 只有心跳新鲜（30分钟内）且自称在跑才进当前名册，治累计到200人。
      const ageMs = a.last ? now - (parseTime(a.last) ?? 0) : Infinity;
      if (!(a.seat > 0) && !(a.running && ageMs <= 30 * 60 * 1000)) continue;
      byName.set(a.name, {
        name: a.name,
        seat: a.seat,
        fn: fn.name,
        model: a.model,
        effort: a.effort,
        count: a.count,
        latest: a.latest,
        last: a.last,
        running: false,
        stale: a.running && !a.name.startsWith("活动·"),
        stopped: false,
        status: a.running ? "RUNNING" : "",
        thinking: "",
        task: "",
        activity: a.name.startsWith("活动·"),
      });
    }
  }
  // Only real workstations become bots: route roster + feed agents.
  // Names that merely received a message stay out of the roster.
  for (const a of snap.agents) {
    // 活动条目判定以 sessionId 前缀 activity: 为准（collector 已给，
    // 最稳），role/「活动·」前缀作旧存档兜底。保留可见明标，但不是
    // 人：三档恒 false，永不进「N 人在干活」/总人数（治 counts.running
    // 与名册在干数对不上、活动冒充人数）。
    const sessionId = (a as { sessionId?: string }).sessionId ?? "";
    if (sessionId.startsWith("activity:") || a.role === "活动证据" || a.legion.startsWith("活动·")) {
      // routes 历史活动与 feed 同一条按名字合并，不双条虚增活动条数。
      const prev = byName.get(a.legion);
      const exist = prev?.activity ? prev : byName.get(sessionId || a.legion);
      if (exist?.activity) {
        if ((parseTime(a.updatedAt) ?? 0) >= (parseTime(exist.last) ?? 0)) exist.last = a.updatedAt;
        exist.thinking = a.thinking || exist.thinking;
        exist.latest = a.thinking || exist.latest;
        exist.status = a.status;
        if (sessionId) exist.sessionId = sessionId;
      } else {
        byName.set(sessionId || a.legion, {
          name: a.legion, seat: 0, fn: "活动证据", model: a.model, effort: a.effort,
          count: 0, latest: a.thinking || "近30分钟有落盘活动（活动证据，非人数核实）",
          last: a.updatedAt, running: false, stale: false, stopped: false,
          status: a.status, thinking: a.thinking || "近30分钟有落盘活动（活动证据，非人数核实）",
          task: "", activity: true, sessionId: sessionId || undefined,
        });
      }
      continue;
    }
    // 去重键 sessionId (P2): 同名多路不互相吞; 无 sessionId 的旧 feed 按名字合并。
    // UNVERIFIED = 可能卡住, 与 RUNNING 同为 claimed, 再按活动时间分三档 (P3)。
    const rawKey = (a as { sessionId?: string }).sessionId || a.legion;
    const found = byName.get(rawKey) ?? ((a as { sessionId?: string }).sessionId ? undefined : byName.get(a.legion));
    const bot = found?.activity ? undefined : found;
    const key = found?.activity && rawKey === a.legion ? `${rawKey}#person` : rawKey;
    const claimed = a.status === "RUNNING" || a.status === "UNVERIFIED";
    if (bot) {
      bot.stale = bot.stale || claimed;
      // Last activity = newest of route record and feed heartbeat.
      const cur = parseTime(bot.last);
      const upd = parseTime(a.updatedAt);
      if (upd !== null && (cur === null || upd > cur)) bot.last = a.updatedAt;
      bot.status = a.status;
      bot.thinking = a.thinking;
      bot.task = a.task;
      if (a.seat > 0) bot.seat = a.seat;
      if (!bot.latest && a.thinking) bot.latest = a.thinking;
    } else {
      byName.set(key, {
        name: a.legion,
        seat: a.seat,
        fn: a.fn || "其他职能",
        model: a.model,
        effort: a.effort,
        count: 0,
        latest: a.thinking,
        last: a.updatedAt,
        running: false,
        stale: claimed,
        stopped: false,
        status: a.status,
        thinking: a.thinking,
        task: a.task,
        sessionId: (a as { sessionId?: string }).sessionId || undefined,
      });
    }
  }
  // 治假 RUNNING，真状态三档（只看最后活动时间，不看记录自称）：
  // 10 分钟内有活动 = 在干；10–30 分钟 = 可能卡住；超 30 分钟或没
  // 活动记录 = 已停/旧记录，不算在干。汇总与列表共用这一口径。
  for (const bot of byName.values()) {
    if (bot.activity) { bot.running = false; bot.stale = false; bot.stopped = false; continue; }
    const claimed = bot.stale;
    const ms = parseTime(bot.last);
    const age = ms === null ? null : now - ms;
    bot.running = claimed && age !== null && age <= 10 * 60 * 1000;
    bot.stale =
      claimed && age !== null && age > 10 * 60 * 1000 && age <= 30 * 60 * 1000;
    bot.stopped = claimed && !bot.running && !bot.stale;
  }
  return [...byName.values()];
}

// ---------- 日志与索引 ----------
// 宿主已落盘的真数据快照（2026-12-14 生成）：总索引 work/agents/INDEX.md
// + index.json 全量 528 条，日志本体 work/agents/shared/arch-log.json。
// 页面只显汇总与日志条目；全量条目在文件里，这里不假装能打开本地文件，
// 路径可复制，拿去 grep / 派活时贴给执行者。

function CopyPathRow({path,label}:{path:string;label?:string}){
 const [expanded,setExpanded]=useState(false); const [feedback,setFeedback]=useState("");
 return <div className="rounded-xl bg-[var(--surface-alt)] p-2 space-y-1"><div className="flex items-center gap-2"><button type="button" aria-label="查看完整路径" aria-expanded={expanded} onClick={()=>setExpanded(v=>!v)} className="min-h-[44px] min-w-0 flex-1 text-left"><span className="block truncate text-sm font-medium">{label||path.split(/[\\/]/).filter(Boolean).pop()||path}</span><span className="block truncate text-xs text-[var(--dim)]" dir="rtl">{path}</span></button><button type="button" aria-label={`复制路径 ${path}`} className="min-h-[44px] shrink-0 px-2 text-sm" onClick={async()=>{try{await navigator.clipboard.writeText(path);setFeedback("已复制")}catch{setFeedback("复制失败，请手动选择完整路径");setExpanded(true)}}}><Icon d={ICON.copy} size={15}/> 复制</button></div>{expanded&&<p className="break-all select-text text-xs font-mono">{path}</p>}{feedback&&<p role="status" className="text-xs text-[var(--dim)]">{feedback}</p>}</div>;
}


// ---------- 数据诚实层 + 主动提醒 + 记忆/技能/评测（2026-12-14 基础设施升级落地） ----------
// 十三项目拆解里落到控制台的：hermes 主动提醒、edict 晨报式一句话、
// graphiti 双时态记忆（新说法替代旧说法）、hindsight 出处、anthropics
// skills + hermes curator 生命周期、litellm 路由回退、promptfoo 评测、
// langgraph 状态机依赖分层、n8n 汇合、browser-use 步骤卡。真数据才显，
// 没接上的明标，不编。

// 每张数据卡带数据时间+年龄；超过 30 分钟降灰标可能过期。
function FreshLine({ iso, label }: { iso: string; label: string }) {
  const now = useNow(60000);
  const ms = parseTime(iso);
  if (ms === null)
    return (
      <p className="text-[13px] leading-5 text-[var(--faint)]">
        {label}：还没读到，时间未知
      </p>
    );
  const age = now - ms;
  const stale = age > 30 * 60 * 1000;
  return (
    <p
      className={`text-[13px] leading-5 tabular-nums ${stale ? "text-[var(--faint)]" : "text-[var(--dim)]"}`}
      role="status"
    >
      {label}：{clockText(iso)} · {ageText(age)}
      {stale ? " · 已过期，下面的数可能不准" : ""}
    </p>
  );
}

// 额度剩余 <40% 的窗 = 告警，进主动卡和待我定。
function quotaAlertWindows(snap: Snapshot) {
  return quotaWindows(snap.quota).filter(
    (w) => w.remainPct !== null && w.remainPct < 40,
  );
}

type ProactiveItem = {
  key: string;
  label: string;
  detail: string;
  run: () => void;
};

function ProactiveCard({
  snap,
  now,
  decidedHidden,
  onGoDecision,
  onGoTasks,
  onGoPanel,
  onQuickAsk,
  standalone = false,
}: {
  snap: Snapshot;
  now: number;
  decidedHidden: ReadonlySet<string>;
  onGoDecision: () => void;
  onGoTasks: () => void;
  onGoPanel: (panel: Panel) => void;
  onQuickAsk: (text: string) => void;
  standalone?: boolean;
}) {
  const [open, setOpen] = useState(false); const [category,setCategory]=useState("all");
  const { decided } = useDecisionsCtx();
  const gates = openGates(snap.tasks, decidedHidden);
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  const stuck = snap.tasks.filter((t) => taskGroup(t, now) === "stuck");
  const alerts = quotaAlertWindows(snap).filter(
    (w) => !quotaWindowDecided(w, decided, now),
  );
  const infra = snap.infra;
  const items: ProactiveItem[] = [
    ...infra.todos
      .filter(
        (t) =>
          t.dispatchTo === "等拍板" &&
          !decidedHidden.has(infraDecisionKey(t.title)),
      )
      .map((t) => ({
        key: `infra-decide-${t.title}`,
        label: `等你定：${t.title}`,
        detail: "点开去待我定选。",
        run: onGoDecision,
      })),
    ...(infra.freeCount > 0
      ? [
          {
            key: "infra-free",
            label: `免费可派 ${infra.freeCount} 件`,
            detail: `${infra.todos.filter((t) => t.free).map((t) => t.title).join("；")}。${infra.freeNote}。`,
            run: onGoTasks,
          },
        ]
      : []),
    ...(gates.length > 0
      ? [
          {
            key: "gates",
            label: `${gates.length} 件等你定`,
            detail: gates.map((t) => plainTaskTitle(t)).join("；"),
            run: onGoDecision,
          },
        ]
      : []),
    ...(stuck.length > 0
      ? [
          {
            key: "stuck",
            label: `${stuck.length} 件可能卡住`,
            detail: stuck
              .map(
                (t) =>
                  `${plainTaskTitle(t)}（${activityText(t, now)}）`,
              )
              .join("；"),
            run: onGoTasks,
          },
        ]
      : []),
    ...alerts.map((w) => ({
      key: `quota-${w.key}`,
      label: `额度告警：${w.providerLabel} ${w.windowLabel}只剩 ${w.remainPct}%`,
      detail: "剩不到四成，去待我定选怎么省，或看费用页明细。",
      run: onGoDecision,
    })),
    ...infra.reminder.quotaAlerts
      .filter((a) => a.includes("未连接"))
      .map((a) => ({
        key: `infra-quota-${a}`,
        label: `额度未连接：${a.replace(" 额度未连接", "")}`,
        detail: "未连接。",
        run: () => onGoPanel("budget"),
      })),
    ...snap.opportunities.slice(0, 3).map((o, i) => ({
      key: `opp-${i}`,
      label: `机会：${cleanRecordText(o)}`,
      detail: "点开让总指挥展开说值不值得做。",
      run: () => onQuickAsk(`这个机会展开说说，值不值得做：${o}`),
    })),
  ];
  const groupOf=(item:ProactiveItem)=>item.key.startsWith("opp-")||item.key==="infra-free"?"opportunity":item.key==="stuck"?"error":item.key.includes("quota-")?"resource":"decision";
  const uniqueItems=items.filter((x,i)=>items.findIndex(y=>y.key===x.key)===i);
  const shownItems=uniqueItems.filter(x=>category==="all"||groupOf(x)===category);
  const dataMs =
    parseTime(infra.generatedAt) ?? parseTime(snap.heartbeat) ?? parseTime(snap.updated);
  const dataAge = dataMs !== null ? now - dataMs : null;
  const expired = dataAge !== null && dataAge > 30 * 60 * 1000;
  const headline =
    [
      ...(waiting > 0 ? [`${waiting} 件等你定`] : []),
      ...(stuck.length > 0 ? [`${stuck.length} 件可能卡住`] : []),
    ].join(" · ") ||
    (items.length === 0 ? "现在没有要你操心的事" : "点开看今天要盯的事");
  return (
    <section
      aria-label="主动提醒"
      className="notice-card"
    >
      {standalone ? <div className="px-1 py-2 text-[15px] font-semibold text-[var(--text)]">{headline}{expired && dataAge !== null && <p className="text-sm font-normal text-[var(--dim)]">数据 {ageText(dataAge)}，可能不准</p>}</div> : <button
        type="button"
        aria-expanded={open}
        aria-label={open ? "收起主动提醒" : `主动提醒：${headline}，点开逐条看`}
        onClick={(e) => {
          if (open) returnFocusFromCollapse(e.currentTarget);
          setOpen((v) => !v);
        }}
        className="flex min-h-[56px] w-full items-center gap-2.5 py-2 text-left"
      >
        <span
          aria-hidden="true"
          className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-[var(--surface-alt)] text-[var(--text)]"
        >
          <Icon d={ICON.bell} size={18} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="notice-headline text-[15px] font-semibold leading-6 text-[var(--text)]">
            {headline}
          </span>
          {expired && dataAge !== null && (
            <span className="ml-2 text-[13px] leading-5 tabular-nums text-[var(--amber)]">
              {`数据 ${ageText(dataAge)}，可能不准`}
            </span>
          )}
        </span>
        <span
          aria-hidden="true"
          className={`chevron shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}
        >
          <Icon d={ICON.chevDown} size={18} />
        </span>
      </button>}
      {(open || standalone) && (
        <div data-collapse-panel className="obs-item space-y-2 border-t border-[var(--border)] pb-4 pt-3">
          <ApprovedTabs label="主动提醒分类" value={category} onChange={setCategory} items={[{id:"all",label:`全部 ${uniqueItems.length}`},...[["decision","决策"],["error","异常"],["resource","资源"],["opportunity","机会"]].map(([id,label])=>({id,label:`${label} ${uniqueItems.filter(x=>groupOf(x)===id).length}`}))]}/>
          {shownItems.length === 0 ? (
            <p className="text-[15px] leading-6 text-[var(--dim)]">
              本分类暂无提醒。
            </p>
          ) : (
            shownItems.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-label={`${item.label}，点开处理`}
                onClick={item.run}
                className="block min-h-[56px] w-full border-b border-[var(--border)] px-3 py-3 text-left hover:bg-[var(--hover)]"
              >
                <span className="block text-[15px] font-semibold leading-6 text-[var(--text)]">
                  {item.label}
                </span>
                {standalone && <span className="mt-1 block text-sm text-[var(--dim)]">{item.detail}</span>}
              </button>
            ))
          )}
        </div>
      )}
    </section>
  );
}

// 待我定里的额度告警卡：剩不到四成，给可点选项。选择服务端落盘
// （key = quota:provider-窗口），选完卡消失；窗口重置后若还告警
// 可以再出现（quotaDecisionActive）。
function QuotaAlertCards({ snap }: { snap: Snapshot }) {
  const { decided, justDecided } = useDecisionsCtx();
  const now = useNow(30000);
  const alerts = quotaAlertWindows(snap);
  const visible = alerts.filter(
    (w) =>
      justDecided[quotaDecisionKey(w)] || !quotaWindowDecided(w, decided, now),
  );
  const list = useListLimit(visible.length, TOP_CARD_INITIAL);
  if (visible.length === 0) return null;
  const remaining = visible.filter(
    (w) => !quotaWindowDecided(w, decided, now),
  ).length;
  return (
    <section aria-label="额度告警" className="space-y-3">
      <h2 className="px-1 sec-title">
        额度告警{remaining > 0 ? `（${remaining}）` : ""}
      </h2>
      {visible.slice(0, list.limit).map((w) => (
        <QuotaAlertItem key={w.key} w={w} />
      ))}
      <ListMoreFooter label="额度告警" total={visible.length} list={list} />
      <FreshLine iso={snap.quota.fetchedAt} label="额度抓取时间" />
    </section>
  );
}

function QuotaAlertItem({
  w,
}: {
  w: ReturnType<typeof quotaAlertWindows>[number];
}) {
  const { justDecided, decide, undo } = useDecisionsCtx();
  const key = quotaDecisionKey(w);
  const [picked, setPicked] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const chosen = justDecided[key] ?? "";
  const options = [
    "省着用：杂活先派免费模型",
    "照常派，我心里有数",
    "先停这条线，等额度重置",
  ];
  const send = async () => {
    if (!picked || sending || chosen) return;
    setSending(true);
    setError("");
    try {
      await decide({
        key,
        title: `${w.providerLabel} ${w.windowLabel}额度`,
        option: picked,
        messageText: `额度决定：${w.providerLabel} ${w.windowLabel}只剩 ${w.remainPct}%，${picked}。按这个调度。`,
      });
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。卡还在，再点一次。`,
      );
    } finally {
      setSending(false);
    }
  };
  return (
    <div className="grp px-5 py-4">
      <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
        {w.providerLabel} {w.windowLabel}只剩 {w.remainPct}%
      </p>
      <div role="img" aria-label={`剩余额度 ${w.remainPct}%`} style={{height:10,background:"var(--surface-alt)",borderRadius:6,overflow:"hidden",marginTop:10}}><div style={{height:"100%",width:`${Math.max(0,Math.min(100,w.remainPct??0))}%`,background:"var(--amber)",transition:"width .2s"}}/></div>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
        {w.detail}。剩不到四成，你定怎么用：
      </p>
      {chosen ? (
        <DecidedRow
          option={chosen}
          onUndo={() =>
            undo({
              key,
              altKeys: [quotaAltKey(w.providerLabel, w.windowLabel)],
              title: `${w.providerLabel} ${w.windowLabel}额度`,
              option: chosen,
              messageText: `额度决定作废：${w.providerLabel} ${w.windowLabel}刚才点的「${chosen}」作废，我撤销了，等我重新定。`,
            })
          }
        />
      ) : (
        <>
          <div className="mt-3 space-y-2" role="group" aria-label={`${w.providerLabel}额度怎么用`}>
            {options.map(o=><label key={o} className="flex min-h-[44px] items-center gap-3 border-b border-[var(--border)] text-sm"><input type="radio" name={key} checked={picked===o} disabled={sending} onChange={()=>setPicked(o)}/>{o}</label>)}
          </div>
          <button
            type="button"
            disabled={!picked || sending}
            aria-label={`把额度决定发给总指挥：${w.providerLabel}`}
            onClick={() => void send()}
            className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)] disabled:opacity-40"
          >
            {sending ? "保存中…" : picked ? "就这么定，发给总指挥" : "先选一个"}
          </button>
        </>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </div>
  );
}

// 索引条数对不上提醒（日志标题 519 / 实际 528），进待我定。选择同样
// 服务端落盘，选完消失不复活。
function IndexReminderCard() {
  const { hidden, justDecided, decide, undo } = useDecisionsCtx();
  const chosen=justDecided[INDEX_DECISION_KEY]??"";
  return <section aria-label="索引条数提醒" className="grp px-4 py-3"><h3 className="font-semibold">索引核对</h3><p className="wx3-meta">暂无核对结果。</p><DetailLine label="当前记录数量" value="未知"/><DetailLine label="实际索引数量" value="未知"/><p className="wx3-meta">历史登记及其决定继续保留在日志中。</p>{chosen&&<DecidedRow option={chosen} onUndo={()=>undo({key:INDEX_DECISION_KEY,title:"索引条数提醒",option:chosen,messageText:`历史索引提醒决定撤销：${chosen}`})}/>}<CopyPathRow path="work/agents/index.json" label="索引原始文件"/></section>;

}

// 派活路由一行：派给谁 + 建议回退链 + 被规矩滤掉的（litellm 式）。
function RouteLine({ snap, t }: { snap: Snapshot; t: Task }) {
  const { displayName } = usePrefsCtx();
  const agent = snap.agents.find((a) => a.legion === t.owner);
  const who = t.owner ? displayName(t.owner) : "还没定负责人";
  const model = agent ? shortModel(agent.model) : "";
  return (
    <div className="rounded-2xl bg-[var(--surface-alt)] px-4 py-3">
      <p className="text-[14px] leading-6 text-[var(--text)]">
        派给谁：<span className="font-semibold">{who}</span>
        {model && model !== "模型未记录" ? ` · ${model}` : ""}
      </p>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        建议回退链（按规矩算，不是已经派了）：免费模型小弟 → 订阅快档 →
        最强模型定架构。被滤掉的模型与平台按接入方自设的价格上限、预算比例和平台规矩算，页面不写死数字。
      </p>
    </div>
  );
}

// 浏览器任务卡（browser-use 式一步一行）：事件源未连接，明标不编步骤；
// 撞验证的两个选项可以直接发给总指挥。
// Authorized component #39: shared browser-event replay, read-only and evidence-bound.
function BrowserExecutionReplay({ events }: { events: Snapshot["browserEvents"] }) {
  type Event = Snapshot["browserEvents"][number];
  const groups = useMemo(() => {
    const map = new Map<string, Event[]>();
    for (const e of events ?? []) {
      if (e.source === "comms-mention") continue;
      const key = String(e.taskId || "未归属任务");
      const list = map.get(key) ?? []; list.push(e); map.set(key, list);
    }
    // Preserve source order when timestamps are unavailable; never manufacture missing steps.
    return [...map.entries()].map(([id,list]) => ({id, list: list.every(e => e.ts && Number.isFinite(Date.parse(e.ts))) ? [...list].sort((a,b)=>Date.parse(a.ts)-Date.parse(b.ts)) : list}));
  }, [events]);
  const [task,setTask] = useState("");
  const [selected,setSelected] = useState<string|null>(null);
  const [playing,setPlaying] = useState(false);
  const [speed,setSpeed] = useState(1);
  const [failedImage,setFailedImage] = useState("");
  const group = groups.find(g=>g.id===task) ?? groups[0];
  const list = group?.list ?? [];
  const keyOf = (e:Event,i:number) => String(e.id || `${e.ts}-${e.step}-${i}`);
  const found = selected===null ? -1 : list.findIndex((e,i)=>keyOf(e,i)===selected);
  const pos = found>=0 ? found : Math.max(0,list.length-1);
  const current = list[pos];
  
  const word = (s:string) => ({running:"执行中",done:"本步完成",timeout:"超时",waiting_user:"等待接管",failed:"失败",idle_unknown:"闲置 · 结果未知"} as Record<string,string>)[s] ?? (s || "状态未知");
  const tone = (s:string) => s==="failed"||s==="timeout"||s==="waiting_user" ? "var(--red)" : s==="done" ? "var(--green)" : "var(--dim)";
  const time = (s:string) => { const n=Date.parse(s);return Number.isFinite(n)?new Date(n).toLocaleString("zh-CN",{hour12:false,year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit"}):s||"时间未记录"; };
  const jump = (n:number) => {setPlaying(false); if(list[n])setSelected(keyOf(list[n],n));};
  useEffect(()=>{
    if(!playing || pos>=list.length-1){if(playing)setPlaying(false);return;}
    const timer=window.setTimeout(()=>{if(document.visibilityState!=="visible"){setPlaying(false);return;}const n=pos+1;setSelected(keyOf(list[n],n));if(n===list.length-1)setPlaying(false);},1000/speed);
    return ()=>window.clearTimeout(timer);
  },[playing,pos,list,speed]);
  useEffect(()=>{const stop=()=>{if(document.visibilityState!=="visible")setPlaying(false);};document.addEventListener("visibilitychange",stop);return()=>document.removeEventListener("visibilitychange",stop);},[]);
  // Only display supplied raster data or an explicit same-origin HTTP(S) image URL.
  // Local paths / arbitrary external URLs are evidence references, not fetchable screenshots.
  const raw = typeof current?.screenshot === "string" ? current.screenshot.trim() : "";
  let imageSrc = "";
  if (/^data:image\/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$/i.test(raw)) imageSrc=raw;
  else if (/^https?:\/\//i.test(raw)) {try{const u=new URL(raw);if(u.origin===window.location.origin && !u.username && !u.password && /\.(png|jpe?g|webp|gif)$/i.test(u.pathname))imageSrc=u.href;}catch{/* unsupported reference */}}
  if(!current) return <div aria-label="浏览器执行轨迹"><p className="text-[14px] leading-6 text-[var(--dim)]">暂无浏览器步骤记录。</p></div>;
  const flagged = list.filter(e=>["failed","timeout","waiting_user"].includes(e.state)).length;
  return <div aria-label="浏览器执行轨迹" className="space-y-3 min-w-0">
    <div className="flex flex-wrap items-center gap-2 text-[13px] text-[var(--dim)]"><span>"回放"</span><span className="ml-auto tabular-nums">{groups.length} 个任务 · {list.length} 步</span></div>
    {groups.length>1 && <select aria-label="选择回放任务" value={group.id} onChange={e=>{setTask(e.target.value);setSelected(null);setPlaying(false);}} className="min-h-[44px] w-full min-w-0 rounded-xl bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">{groups.map(g=><option key={g.id} value={g.id}>{g.list[g.list.length-1]?.title||g.id} · {g.list.length}步</option>)}</select>}
    <div className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)]">
      <div className="flex items-center gap-2 border-b border-[var(--border)] px-3 py-2"><span aria-hidden="true" className="text-[var(--dim)]">◎</span><span className="min-w-0 flex-1 break-all text-[12px] text-[var(--dim)]">{current.url||"地址未记录"}</span><span className="shrink-0 text-[11px]" style={{color:tone(current.state)}}>{word(current.state)}</span></div>
      {imageSrc && failedImage!==imageSrc ? <img key={imageSrc} src={imageSrc} alt={`步骤 ${pos+1} 的已记录截图`} onError={()=>setFailedImage(imageSrc)} referrerPolicy="no-referrer" className="block max-h-[320px] w-full object-contain bg-[var(--surface-alt)]"/> : <div className="flex min-h-[108px] flex-col items-center justify-center gap-1 bg-[var(--surface-alt)] px-4 py-5 text-center"><span aria-hidden="true" className="text-[24px] text-[var(--dim)]">▧</span><span className="text-[13px] text-[var(--dim)]">{!raw?"本步没有截图记录":failedImage===imageSrc&&imageSrc?"截图加载失败":"暂无截图"}</span></div>}
      <div className="space-y-1 px-3 py-3"><p className="break-words text-[15px] font-semibold text-[var(--text)]">{current.step||"步骤未记录"}</p>{current.title&&<p className="break-words text-[13px] text-[var(--dim)]">{current.title}</p>}<p className="tabular-nums text-[12px] text-[var(--dim)]">{time(current.ts)}</p>{current.note&&<p className="whitespace-pre-wrap break-words text-[13px] leading-5 text-[var(--dim)]">{current.note}</p>}{raw&&!raw.startsWith("data:")&&<p className="break-all text-[12px] text-[var(--dim)]">截图来源：{raw}</p>}</div>
    </div>
    <div className="space-y-1" aria-label="轨迹回放控制">
      <div className="flex items-center justify-between gap-2 text-[12px] text-[var(--dim)]"><span>第 {pos+1} / {list.length} 步</span><span>{flagged?`${flagged} 条异常或接管记录`:"未记录异常或接管"}</span></div>
      <input aria-label="拖动浏览器回放进度" type="range" min={0} max={Math.max(0,list.length-1)} value={pos} disabled={list.length<2} onChange={e=>jump(Number(e.target.value))} style={{accentColor:"var(--accent)",width:"100%",height:36}}/>
      <div className="flex items-center justify-between gap-1">
        <button type="button" aria-label="上一步浏览器轨迹" disabled={pos===0} onClick={()=>jump(pos-1)} className="min-h-[44px] min-w-[44px] rounded-xl bg-[var(--surface-alt)] px-2 text-[14px] disabled:opacity-40">‹ 上一步</button>
        <button type="button" aria-label={playing?"暂停轨迹回放":"播放轨迹回放"} disabled={list.length<2} onClick={()=>{if(playing){setPlaying(false);return;}if(pos===list.length-1)setSelected(keyOf(list[0],0));setPlaying(true);}} className="min-h-[44px] flex-1 rounded-xl bg-[var(--accent)] px-2 text-[14px] text-[var(--on-accent)] disabled:opacity-40">{playing?"Ⅱ 暂停":"▷ 播放"}</button>
        <button type="button" aria-label="下一步浏览器轨迹" disabled={pos>=list.length-1} onClick={()=>jump(pos+1)} className="min-h-[44px] min-w-[44px] rounded-xl bg-[var(--surface-alt)] px-2 text-[14px] disabled:opacity-40">下一步 ›</button>
        <select aria-label="回放速度" value={speed} onChange={e=>setSpeed(Number(e.target.value))} className="min-h-[44px] rounded-xl bg-[var(--surface-alt)] px-1 text-[13px]"><option value={0.5}>0.5×</option><option value={1}>1×</option><option value={2}>2×</option></select>
      </div>
      <p className="text-[11px] text-[var(--faint)]">按记录顺序回放。</p>
    </div>
    <div className="flex items-center justify-between text-[13px]"><span className="font-semibold">完整步骤</span><button type="button" className="min-h-[44px] text-[var(--accent)]" onClick={()=>{const i=list.findIndex(e=>["failed","timeout","waiting_user"].includes(e.state));if(i>=0)jump(i);}} disabled={!flagged} title={!flagged ? "没有异常步骤" : undefined}>定位异常</button></div>
    <div aria-label="浏览器步骤时间轴" className="max-h-[290px] overflow-y-auto overscroll-contain rounded-xl border border-[var(--border)]" style={{scrollbarWidth:"thin"}}>
      {list.map((e,i)=><button key={`${keyOf(e,i)}-${i}`} type="button" aria-current={i===pos?"step":undefined} aria-label={`查看浏览器步骤 ${i+1}`} onClick={()=>jump(i)} className="flex min-h-[54px] w-full items-start gap-2 border-b border-[var(--border)] px-3 py-2 text-left last:border-b-0" style={{background:i===pos?"var(--surface-alt)":"var(--surface)"}}><span className="mt-1 grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] tabular-nums" style={{background:i===pos?"var(--accent)":"var(--bg)",color:i===pos?"var(--on-accent)":"var(--dim)"}}>{i+1}</span><span className="min-w-0 flex-1"><span className="block break-words text-[13px] text-[var(--text)]">{e.step}</span><span className="block text-[11px] text-[var(--dim)]">{time(e.ts)}</span></span><span className="shrink-0 text-[11px]" style={{color:tone(e.state)}}>{word(e.state)}</span></button>)}
    </div>
  </div>;
}

function BrowserTaskCard({ snap, onAsk }: { snap: Snapshot; onAsk: (text: string) => void }) {
  const [open, setOpen] = useState(false);
  return <section aria-label="浏览器任务" className="rounded-[24px] bg-[var(--surface)] px-5 py-1">
    <HomePageRow title="浏览器任务" value={`${snap.browserEvents.length} 条步骤记录`} onClick={()=>setOpen(true)}/>
    {open && <HomeSubpage title="浏览器任务回放" onClose={()=>setOpen(false)} nested>
      <BrowserExecutionReplay events={snap.browserEvents}/>
          <p className="text-[15px] leading-6 text-[var(--dim)]">
            撞到人机验证时记住：换一个 IP 再试，机房 IP 必撞验证。
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              aria-label="浏览器任务撞验证：换 IP 重试"
              onClick={() =>
                onAsk("浏览器任务撞验证了：换一个 IP 重试，别用机房 IP 硬撞。")
              }
              className="flex min-h-[52px] flex-1 items-center justify-center whitespace-nowrap rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)]"
            >
              换 IP 重试
            </button>
            <button
              type="button"
              aria-label="浏览器任务：我来接管"
              onClick={() => onAsk("浏览器任务我来接管，你把页面停在验证那一步等我。")}
              className="flex min-h-[52px] flex-1 items-center justify-center whitespace-nowrap rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)]"
            >
              我来接管
            </button>
          </div>
    </HomeSubpage>}
  </section>;
}

// 任务依赖分层（langgraph 状态机 + n8n 汇合）：竖排分层，点卡只亮
// 上下游其余变淡；汇合卡写清差哪条线；拍板卡点选回写；失败回池明标。
function TaskDag({
  snap,
  now,
  chiefName,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onOpenTask,
}: {
  snap: Snapshot;
  now: number;
  chiefName: string;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpenTask: (t: Task) => void;
}) {
  const [selected, setSelected] = useState<string>(""); const [mode,setMode]=useState("list");
  const { hidden: decidedHidden, cardHidden } = useDecisionsCtx();
  const byId = new Map<string, Task>(snap.tasks.map((t) => [t.id, t]));
  // 未做完的 + 它们直接依赖的已做完（汇合上下文），其余已做完不占屏。
  const unfinished = snap.tasks.filter((t) => t.status !== "DONE");
  const keep = new Set<string>(unfinished.map((t) => t.id));
  for (const t of unfinished)
    for (const d of t.dependsOn) if (byId.has(d)) keep.add(d);
  const nodes = snap.tasks.filter((t) => keep.has(t.id));
  const depths=new Map<string,number>(); const incoming=new Map<string,number>(); const downstream=new Map<string,string[]>();
  for(const t of nodes){const deps=Array.from(new Set<string>(t.dependsOn.filter(d=>keep.has(d))));incoming.set(t.id,deps.length);depths.set(t.id,0);for(const d of deps)downstream.set(d,[...(downstream.get(d)||[]),t.id]);}
  const ready=nodes.filter(t=>incoming.get(t.id)===0).map(t=>t.id);
  for(let i=0;i<ready.length;i++){const id=ready[i];for(const child of downstream.get(id)||[]){depths.set(child,Math.max(depths.get(child)||0,(depths.get(id)||0)+1));const left=(incoming.get(child)||0)-1;incoming.set(child,left);if(left===0)ready.push(child);}}
  const unplaced=nodes.filter(t=>(incoming.get(t.id)||0)>0);const lastDepth=Math.max(0,...ready.map(id=>depths.get(id)||0))+1;
  const layers=new Map<number,Task[]>();for(const t of nodes){const d=(incoming.get(t.id)||0)>0?lastDepth:depths.get(t.id)||0;layers.set(d,[...(layers.get(d)||[]),t]);}
  const layerIds = [...layers.keys()].sort((a, b) => a - b);
  const related = new Set<string>();
  if (selected && byId.has(selected)) {
    const walkUp = (id: string) => {
      if (related.has(id)) return;
      related.add(id);
      for (const d of byId.get(id)?.dependsOn ?? []) walkUp(d);
    };
    const walkDown = (id: string) => {
      for (const t of snap.tasks)
        if (t.dependsOn.includes(id) && !related.has(t.id)) {
          related.add(t.id);
          walkDown(t.id);
        }
    };
    walkUp(selected);
    walkDown(selected);
  }
  const sel = selected ? byId.get(selected) : undefined;
  const missingDeps = sel
    ? sel.dependsOn
        .map((d) => byId.get(d))
        .filter((d): d is Task => !!d && d.status !== "DONE")
    : [];
  if (nodes.length === 0)
    return (
      <p className="py-8 text-center text-[15px] text-[var(--dim)]">
        没有未做完的任务，依赖图是空的。
      </p>
    );
  return (
    <div className="space-y-4">
      {unplaced.length>0&&<p role="status" className="wx3-meta">{unplaced.length} 件任务处于循环依赖或其下游，层级无法确定，请核对依赖。</p>}<ApprovedTabs label="任务依赖视图" value={mode} onChange={setMode} items={[{id:"list",label:"分层列表"},{id:"graph",label:"连线图"}]}/>
      {mode==="graph"&&(()=>{const width=Math.max(300,...Array.from(layers.values()).map(a=>a.length*148+16));const height=layerIds.length*92+16;const points=new Map<string,{x:number;y:number}>();layerIds.forEach((d,row)=>(layers.get(d)||[]).forEach((t,i)=>points.set(t.id,{x:(width-((layers.get(d)||[]).length*148))/2+i*148+8,y:8+row*92})));return <div className="grp p-2"><p className="wx3-meta">点击任务高亮上下游；横向滚动查看完整依赖。箭头从前置指向后续。</p><div style={{overflow:"auto",maxHeight:"65dvh"}}><div style={{position:"relative",width,height}}><svg width={width} height={height} style={{position:"absolute",inset:0,pointerEvents:"none"}} aria-hidden="true">{nodes.flatMap(t=>t.dependsOn.filter(d=>points.has(d)).map(d=>{const a=points.get(d)!;const b=points.get(t.id)!;const bright=!selected||related.has(d)&&related.has(t.id);return <g key={d+":"+t.id} opacity={bright?1:.18}><path d={`M${a.x+66} ${a.y+54} C${a.x+66} ${a.y+72},${b.x+66} ${b.y-18},${b.x+66} ${b.y}`} stroke={bright?"var(--accent)":"var(--border)"} strokeWidth={1.6} fill="none"/><path d={`M${b.x+61} ${b.y-6} L${b.x+66} ${b.y} L${b.x+71} ${b.y-6}`} stroke="var(--accent)" fill="none"/></g>}))}</svg>{nodes.map(t=>{const p=points.get(t.id)!;return <button key={t.id} type="button" aria-pressed={selected===t.id} onClick={()=>setSelected(v=>v===t.id?"":t.id)} title={plainTaskTitle(t)} style={{position:"absolute",left:p.x,top:p.y,width:132,height:54,opacity:selected&&!related.has(t.id)?0.35:1,border:`1px solid ${selected===t.id?"var(--accent)":"var(--border)"}`,background:"var(--surface)",borderRadius:8,transition:"opacity 150ms",padding:5,textAlign:"left"}}><span className="line-clamp-2 text-xs font-medium">{plainTaskTitle(t)}</span><span className="block text-xs text-[var(--dim)]">{STATUS_LABEL[t.status]||t.status}</span></button>})}</div></div></div>})()}
      {mode==="list"&&layerIds.map((d) => (
        <section key={d} aria-label={`依赖第 ${d + 1} 层`}>
          <h3 className="px-1 pb-2 text-[14px] font-semibold text-[var(--dim)]">
            第 {d + 1} 层
            {d === 0 ? " · 不等别人" : " · 等上面汇合"}
          </h3>
          <div className="space-y-2">
            {(layers.get(d) ?? []).map((t) => {
              const stale = taskStale(t, now);
              const decided = decidedHidden.has(t.id);
              const dimmed = selected !== "" && !related.has(t.id);
              const deps = t.dependsOn
                .map((x) => byId.get(x))
                .filter((x): x is Task => !!x);
              const missing = deps.filter((x) => x.status !== "DONE");
              const word = decided
                ? "你已定，等往下派"
                : stale
                  ? `可能卡住 · ${activityText(t, now)}`
                  : t.status === "BLOCKED" && missing.length > 0
                    ? `等汇合，差 ${missing.length} 条线`
                    : t.status === "FAILED"
                      ? "没做成，已回池等重派（重试次数未记录）"
                      : STATUS_LABEL[t.status];
              return (
                <button
                  key={t.id}
                  type="button"
                  aria-pressed={selected === t.id}
                  aria-label={`依赖卡：${plainTaskTitle(t)}，${word}`}
                  onClick={() =>
                    setSelected((cur) => (cur === t.id ? "" : t.id))
                  }
                  className={`block min-h-[56px] w-full rounded-[20px] bg-[var(--surface)] px-4 py-3 text-left transition-opacity ${
                    dimmed ? "opacity-40" : ""
                  } ${selected === t.id ? "shadow-[inset_0_0_0_2px_var(--accent)]" : ""}`}
                >
                  <span className="flex items-center gap-2.5">
                    <StatusDot status={t.status} stale={stale} />
                    <span className="min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
                      {plainTaskTitle(t)}
                    </span>
                  </span>
                  <span className="mt-1 block pl-[18px] text-[13px] leading-5 text-[var(--dim)]">
                    {word}
                    {deps.length > 0
                      ? ` · 等：${deps.map((x) => plainTaskTitle(x)).join("、")}`
                      : ""}
                  </span>
                </button>
              );
            })}
          </div>
        </section>
      ))}
      {sel && (
        <div className="obs-item space-y-3">
          {missingDeps.length > 0 && sel.status !== "待拍板" && (
            <p className="grp px-5 py-4 text-[15px] leading-6 text-[var(--text)]">
              「{plainTaskTitle(sel)}」等汇合，还差{" "}
              {missingDeps.map((d) => `「${plainTaskTitle(d)}」`).join("、")}
              这{missingDeps.length}条线做完才能往下走。等汇合不算卡住。
            </p>
          )}
          {sel.status === "待拍板" && !cardHidden.has(sel.id) && (
            <DecisionOptionCard
              t={sel}
              now={now}
              chiefName={chiefName}
              onChoose={onChooseDecision}
              onUndo={onUndoDecision}
              onWriteOwn={onWriteOwn}
              onOpen={onOpenTask}
            />
          )}
          {sel.status === "待拍板" && cardHidden.has(sel.id) && (
            <p className="grp px-5 py-4 text-[15px] leading-6 text-[var(--text)]">
              你已经定过这件了，下游等总指挥往下派就会亮起来。
            </p>
          )}
          <button
            type="button"
            aria-label={`打开完整页：${plainTaskTitle(sel)}`}
            onClick={() => onOpenTask(sel)}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-semibold text-[var(--text)]"
          >
            打开完整页
          </button>
        </div>
      )}
    </div>
  );
}

// 任务树：按 dependsOn 的父子层级展开——一件任务挂在它等的前置下面，
// 每行带主人和状态，点标题打开完整页，点箭头展开/收起下面挂的。
// 一件任务等多个前置时在每个前置下面都出现，并标明等几件前置。
function TaskTree({
  snap,
  onOpenTask,
}: {
  snap: Snapshot;
  onOpenTask: (t: Task) => void;
}) {
  const now = useNow(30000);
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden } = useDecisionsCtx();
  const [openOverride, setOpenOverride] = useState<Record<string, boolean>>(
    {},
  );
  const byId = new Map<string, Task>(snap.tasks.map((t) => [t.id, t]));
  const parentsOf = (t: Task) =>
    t.dependsOn.filter((d) => byId.has(d) && d !== t.id);
  const childrenOf = new Map<string, Task[]>();
  const roots: Task[] = [];
  for (const t of snap.tasks) {
    const parents = parentsOf(t);
    if (parents.length === 0) roots.push(t);
    else
      for (const p of parents)
        childrenOf.set(p, [...(childrenOf.get(p) ?? []), t]);
  }
  const sortKids = (list: Task[]) =>
    [...list].sort((a, b) => {
      const da = a.status === "DONE" ? 1 : 0;
      const db = b.status === "DONE" ? 1 : 0;
      if (da !== db) return da - db;
      const oa = BOARD_ORDER.indexOf(a.status);
      const ob = BOARD_ORDER.indexOf(b.status);
      if (oa !== ob) return oa - ob;
      return (
        (parseTime(b.lastActivityAt) ?? 0) -
        (parseTime(a.lastActivityAt) ?? 0)
      );
    });
  // 下面一共挂了几件（去重、防环），给行尾的计数用。
  // 性能（加速前端22）：原每行全子树遍历，447 件时 O(n²)；改记忆化
  // 后代集合（每节点只算一次，环上节点以空集断环），计数口径不变。
  const belowSets = new Map<string, Set<string>>();
  const belowSetOf = (id: string, path: Set<string>): { set: Set<string>; cyclic: boolean } => {
    const hit = belowSets.get(id);
    if (hit) return { set: hit, cyclic: false };
    if (path.has(id)) return { set: new Set([id]), cyclic: true };
    path.add(id);
    const out = new Set<string>();
    let cyclic = false;
    for (const c of childrenOf.get(id) ?? []) {
      out.add(c.id);
      const sub = belowSetOf(c.id, path);
      if (sub.cyclic) cyclic = true;
      for (const x of sub.set) out.add(x);
    }
    path.delete(id);
    // 环上算出的集合依赖入口，不缓存（下次从别的入口重算），口径与原全遍历一致。
    if (!cyclic) belowSets.set(id, out);
    return { set: out, cyclic };
  };
  const belowCount = (id: string): number => belowSetOf(id, new Set()).set.size;
  const openTasks = snap.tasks.filter((t) => t.status !== "DONE").length;
  const topLevel = sortKids(roots.length > 0 ? roots : snap.tasks);
  // 性能（加速前端28）：顶层根节点原全量渲染（真数据 826 根），桌面
  // 任务页首屏被长树占满、搜索与看板沉到树后。照既有模式限量：
  // initial=20（桌面口径；手机端同组件在背景折叠层内），页脚 total
  // 为顶层件数，标题「共 N 件 · 未做完 M 件」仍全量不藏件；排序
  // DONE 在后，首屏先露未完成。「全部展开/收起」同步放开/收回
  // 顶层限量，不让按钮只开子层级却看不见其余顶层件。
  const treeList = useListLimit(topLevel.length);
  const setAll = (value: boolean) => {
    setOpenOverride(
      Object.fromEntries(snap.tasks.map((t) => [t.id, value])),
    );
    if (value) treeList.all();
    else treeList.collapse();
  };
  const renderNode = (
    t: Task,
    depth: number,
    path: Set<string>,
  ): React.ReactNode => {
    const kids = sortKids(childrenOf.get(t.id) ?? []).filter(
      (c) => !path.has(c.id),
    );
    const isOpen =
      openOverride[t.id] ?? (depth < 1 && t.status !== "DONE");
    const stale = taskStale(t, now);
    const statusWord = decidedHidden.has(t.id)
      ? "你已定"
      : stale
        ? "可能卡住"
        : STATUS_LABEL[t.status];
    const parents = parentsOf(t).length;
    const below = belowCount(t.id);
    return (
      <div key={`${t.id}-${depth}-${[...path].join("/")}`}>
        <div className="flex items-start gap-1">
          {kids.length > 0 ? (
            <button
              type="button"
              aria-expanded={isOpen}
              aria-label={`${isOpen ? "收起" : "展开"}「${plainTaskTitle(t)}」下面挂的 ${kids.length} 件`}
              onClick={(e) => {
                if (isOpen) returnFocusFromCollapse(e.currentTarget);
                setOpenOverride((prev) => ({ ...prev, [t.id]: !isOpen }));
              }}
              className="grid min-h-[48px] w-11 shrink-0 place-items-center text-[var(--faint)]"
            >
              <span
                aria-hidden="true"
                className={`chevron ${isOpen ? "open" : ""}`}
              >
                ▾
              </span>
            </button>
          ) : (
            <span aria-hidden="true" className="w-11 shrink-0" />
          )}
          <button
            type="button"
            aria-label={`打开任务：${plainTaskTitle(t)}，${t.owner ? displayName(t.owner) : "还没定负责人"}，${statusWord}`}
            onClick={() => onOpenTask(t)}
            className="min-h-[48px] min-w-0 flex-1 rounded-[14px] px-2 py-1.5 text-left hover:bg-[var(--surface-alt)]"
          >
            <span className="flex items-center gap-2">
              <StatusDot status={t.status} stale={stale} />
              <span
                className={`line-clamp-2 min-w-0 flex-1 text-[15px] font-semibold leading-6 ${
                  t.status === "DONE"
                    ? "text-[var(--faint)]"
                    : "text-[var(--text)]"
                }`}
              >
                {plainTaskTitle(t)}
              </span>
              {below > 0 && (
                <span className="shrink-0 rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-[12px] font-medium tabular-nums text-[var(--dim)]">
                  下面 {below} 件
                </span>
              )}
            </span>
            <span className="one-line mt-0.5 block pl-[16px] text-[13px] leading-5 text-[var(--dim)]">
              {t.owner ? displayName(t.owner) : "统筹在派"} ·{" "}
              {statusWord}
              {t.status === "待拍板" && !decidedHidden.has(t.id) ? " · 等你点头" : " · 不用你管"}
              {parents > 1 ? ` · 等 ${parents} 件前置` : ""}
            </span>
          </button>
        </div>
        {isOpen && kids.length > 0 && (
          <div
            data-collapse-panel
            className={
              depth < 5
                ? "ml-[17px] border-l border-[var(--border)] pl-1.5"
                : ""
            }
          >
            {kids.map((c) =>
              renderNode(c, depth + 1, new Set([...path, t.id])),
            )}
          </div>
        )}
      </div>
    );
  };
  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-1 pb-1.5">
        <h2 className="text-[17px] font-bold leading-6 text-[var(--text)]">
          任务树
          <span className="ml-1.5 text-[13px] font-normal tabular-nums text-[var(--faint)]">
            {tasksUnwiredOf(snap) ? "任务未接通，空着不等于没活" : `共 ${snap.tasks.length} 件 · 未做完 ${openTasks} 件`}
          </span>
        </h2>
        <span className="ml-auto flex gap-1">
          <button
            type="button"
            aria-label="展开任务树全部层级"
            disabled={snap.tasks.length === 0}
            title={snap.tasks.length === 0 ? "任务树是空的，没有可展开的层级" : undefined}
            onClick={() => setAll(true)}
            className="flex min-h-[48px] items-center rounded-full px-3 text-[13px] font-medium text-[var(--accent)] hover:bg-[var(--surface-alt)]"
          >
            全部展开
          </button>
          <button
            type="button"
            aria-label="收起任务树全部层级"
            disabled={snap.tasks.length === 0}
            title={snap.tasks.length === 0 ? "任务树是空的，没有可收起的层级" : undefined}
            onClick={() => { returnFocusFromCollapse(); setAll(false); }}
            className="flex min-h-[48px] items-center rounded-full px-3 text-[13px] font-medium text-[var(--dim)] hover:bg-[var(--surface-alt)]"
          >
            全部收起
          </button>
        </span>
      </div>
      {snap.tasks.length === 0 ? (
        <p className="py-6 text-center text-[15px] text-[var(--dim)]">
          {tasksUnwiredOf(snap) ? `${snap.dataStatus.tasksNote}——任务树空着不等于没活干。` : "还没有任务，任务树是空的。"}
        </p>
      ) : (
        <>
          <div>
            {topLevel
              .slice(0, treeList.limit)
              .map((t) => renderNode(t, 0, new Set()))}
          </div>
          <ListMoreFooter label="任务树" total={topLevel.length} list={treeList} />
        </>
      )}
    </div>
  );
}

// 评测榜（promptfoo 式）：按真实记录算每个模型的交活/汇报，样本少明标。
// ---------- 上下文水位 / 自动压缩 / 压缩审批 ----------
// 真水位只认 context-live.json 的 contextTokens（当前上下文）和
// usedPct（窗口占比）；cumulativeTokens 是累计用量，单独小字显示，
// 永不冒充水位。context-live 读不到就明标未连接，不编数字、
// 不拿累计过线干提醒。
const fmtTokens = (n: number): string =>
  n >= 10000 ? `${(n / 10000).toFixed(1).replace(/\.0$/, "")} 万` : String(n);
type ContextSession = Snapshot["contextLive"]["sessions"][number];
type ContextApproval = Snapshot["contextLive"]["approvals"][number];
const DEFAULT_CONTEXT_POLICY_UI = {
  autoCompact: true,
  thresholdTokens: 200000,
  thresholdPct: 80,
  archiveIdleHours: 72,
};
function contextApprovalPending(a: ContextApproval): boolean {
  return (
    !a.decision &&
    !["done", "executed", "approved", "skipped", "skip", "archived", "compacted"].includes(
      a.status,
    )
  );
}
const compactTriggerLabel = (t: string): string =>
  t === "auto"
    ? "自动"
    : t === "approved" || t === "approve"
      ? "你批准"
      : t === "manual"
        ? "手动"
        : t === "chief"
          ? "统筹"
          : t || "未记录";

// 只有累计数时的一行：明说是累计用量，不是当前上下文，不画假水位条。
function WaterLine({ total }: { total: number }) {
  if (!total)
    return (
      <span className="text-[13px] text-[var(--dim)]">
        累计用量没读数，当前上下文未知
      </span>
    );
  return (
    <span className="text-[13px] tabular-nums text-[var(--dim)]">
      累计用量 {fmtTokens(total)} token（不是当前上下文）
    </span>
  );
}

// 读不到水位的人话原因 (采集器 unknownReason 原码只进详情, 行内给人话):
// 不编数字, 也不只写"未知"让人猜是坏了还是没接。
function contextUnknownText(s: ContextSession): string {
  const r = s.unknownReason || "";
  if (r.startsWith("unsupported")) return "这个平台还没接水位采集，读不到";
  if (r.startsWith("api-error")) return "上次请求失败，没拿到用量读数";
  if (r.startsWith("usage-zero")) return "上次用量是 0，算不出水位";
  if (r.startsWith("transcript-missing")) return "会话记录文件没找到，读不到";
  if (r.startsWith("empty")) return "会话还没产生用量读数";
  if (r) return "采集器没给出读数，原因在详情里";
  return "采集器没给出读数";
}

// 真水位一行：上下文 token + 占比（窗口未知明标未知但给绝对值）+
// 处置状态（排队/正在压缩/已压缩前后对比/已归档/等批准）+ 累计小字。
function ContextWaterLine({
  s,
  autoCompact,
  reference = false,
}: {
  s: ContextSession;
  autoCompact: boolean;
  reference?: boolean;
}) {
  const pct = s.usedPct >= 0 ? Math.min(100, s.usedPct) : -1;
  const last = s.lastCompact;
  const actionText =
    s.action === "archived"
      ? "已归档"
      : s.action === "compacting"
        ? "正在压缩"
        : s.action === "queued" || s.action === "compact-pending"
          ? "已排队等自动压缩"
          : s.action === "compacted"
            ? last && (last.beforeTokens || last.afterTokens)
              ? `已压缩 ${fmtTokens(last.beforeTokens)} → ${fmtTokens(last.afterTokens)} token`
              : "已压缩"
            : s.action === "awaiting-approval" ||
                s.action === "awaiting_approval" ||
                s.action === "approval"
              ? "等你批准压缩（去待我定）"
              : s.overLine
                ? autoCompact
                  ? "已过提醒线，自动压缩开着，等统筹处置"
                  : "已过提醒线，自动压缩关着，去待我定批准"
                : "";
  const [showSource,setShowSource]=useState(false);
  return <span style={{display:"inline-flex",maxWidth:"100%",minWidth:0,alignItems:"center",gap:10,flexWrap:"wrap"}}>
    <span className={`cw-ring${s.overLine?" cw-over":""}`} style={{position:"relative",width:54,height:54,display:"grid",placeItems:"center",flexShrink:0,borderRadius:"50%",background:pct>=0?`conic-gradient(${s.overLine?"var(--amber)":"var(--accent)"} ${pct}%, var(--border) 0)` : "var(--border)"}} aria-label={pct>=0?`上下文占用 ${pct}%`:"上下文占比未知"}>
      <span style={{width:43,height:43,display:"grid",placeItems:"center",borderRadius:"50%",background:"var(--surface)",fontSize:12,fontWeight:600}}>{pct>=0?`${Math.round(pct)}%`:"未知"}</span>
    </span>
    <span style={{flex:"1 1 120px",minWidth:0,fontSize:13,lineHeight:1.6}}><span style={{display:"block",fontWeight:600}}>{s.contextTokens>=0?`${fmtTokens(s.contextTokens)}${s.windowTokens>0?` / ${fmtTokens(s.windowTokens)}`:""} token`:"当前上下文无读数"}</span><span style={{display:"block",color:"var(--dim)"}}>{reference?"同平台参考，非本人 · ":""}{s.contextTokens<0?contextUnknownText(s):s.contextEstimated?"占比反推估算":pct<0?"窗口未知，占比算不出":"会话读数"}{actionText?` · ${actionText}`:""}</span><button type="button" className="cw-detail-btn" onClick={()=>setShowSource(true)} style={{fontSize:12,minHeight:36,color:"var(--accent)"}}>用量与压缩详情 ›</button></span>
    {showSource&&<BottomSheet open title="上下文用量与压缩记录" onClose={()=>setShowSource(false)}><div className="space-y-3 text-sm text-[var(--text)]"><p>当前上下文：{s.contextTokens>=0?`${fmtTokens(s.contextTokens)} token`:"无读数"}</p><p>窗口：{s.windowTokens>0?fmtTokens(s.windowTokens):"未知"} · 占比：{pct>=0?`${pct}%`:"未知"}</p><p>{reference?"同平台最近会话参考。":""}{s.contextEstimated?"占比为估算。":""}</p>{actionText&&<p>{actionText}</p>}{s.unknownReason&&<p>没读数原因：{s.unknownReason}</p>}{s.fallbackLowerBound>0&&<p>可见下限约 {fmtTokens(s.fallbackLowerBound)} token（不作占比）</p>}{last&&(last.beforeTokens>0||last.afterTokens>0)&&<p>上次压缩 {fmtTokens(last.beforeTokens)} → {fmtTokens(last.afterTokens)} token {last.at?clockText(last.at):""}</p>}{s.cumulativeTokens>0&&<p>累计用量 {fmtTokens(s.cumulativeTokens)} token</p>}{s.actionNote&&<p>{s.actionNote}</p>}</div></BottomSheet>}
  </span>;
}

// 自动压缩策略（谁在干顶部）：开关 + 提醒线 + 占比线，保存写后端
// context-policy.json 并通知统筹；写不了明标后端未同步。
function ContextPolicyCard({ snap }: { snap: Snapshot }) {
  const queryClient = useQueryClient();
  const controlQ = useQuery({
    queryKey: ["context-control"],
    queryFn: () => api.getContextControl({}),
    refetchInterval: 20000,
  });
  const hostPolicy = snap.contextLive.generatedAt
    ? snap.contextLive.policy
    : null;
  const effective =
    controlQ.data?.policy ?? hostPolicy ?? DEFAULT_CONTEXT_POLICY_UI;
  const [draft, setDraft] = useState<typeof effective | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const cur = draft ?? effective;
  const dirty =
    draft !== null && JSON.stringify(draft) !== JSON.stringify(effective);
  const save = useMutation({
    mutationFn: () =>
      api.saveContextPolicy({
        autoCompact: cur.autoCompact,
        thresholdTokens: cur.thresholdTokens,
        thresholdPct: Math.round(cur.thresholdPct),
        archiveIdleHours: Math.round(cur.archiveIdleHours) || 72,
      }),
    onSuccess: async (r) => {
      setDraft(null);
      setError("");
      setNotice(
        r.synced
          ? "已保存。"
          : `已保存，待同步。`,
      );
      await queryClient.invalidateQueries({ queryKey: ["context-control"] });
      await queryClient.invalidateQueries({ queryKey: ["live"] });
    },
    onError: (e) => {
      setNotice("");
      setError(
        `没存上：${e instanceof Error ? e.message : "服务异常"}。改动还在页面上，再点一次保存。`,
      );
    },
  });
  const savedUnsynced =
    !!controlQ.data?.policy && !controlQ.data.policySynced && !dirty;
  const statusLine = savedUnsynced
    ? `上次保存待同步。`
    : controlQ.data?.policy
      ? "已保存。过线自动处置，需要你拍板的进待我定。"
      : hostPolicy
        ? "改了点保存。"
        : "默认自动开。水位未连接。";
  return (
    <section aria-label="自动压缩策略" className="grp px-5 py-4 cw-policy">
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-[17px] font-semibold text-[var(--text)]">
          自动压缩
        </p>
        <span className="text-[13px] text-[var(--dim)]">
          {cur.autoCompact ? "开着，过线自动压" : "关着，过线等你批准"}
        </span>
        <button
          type="button"
          aria-pressed={cur.autoCompact}
          aria-label={cur.autoCompact ? "关掉自动压缩" : "打开自动压缩"}
          onClick={() => setDraft({ ...cur, autoCompact: !cur.autoCompact })}
          className={`ml-auto flex min-h-[48px] items-center rounded-full px-4 text-[14px] font-semibold ${
            cur.autoCompact
              ? "bg-[var(--accent)] text-[var(--on-accent)]"
              : "bg-[var(--surface-alt)] text-[var(--dim)]"
          }`}
        >
          {cur.autoCompact ? "自动开" : "自动关"}
        </button>
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        {statusLine}
      </p>
      <div className="mt-3 space-y-2"><div className="flex items-baseline justify-between"><b className="text-[25px] tabular-nums">{Math.round(cur.thresholdPct)}%</b><span className="wx3-meta">占比阈值</span></div><div style={{height:12,background:"var(--surface-alt)",borderRadius:6,position:"relative"}}><div style={{width:`${Math.max(0,Math.min(100,cur.thresholdPct))}%`,height:"100%",background:"var(--accent)",borderRadius:6,transition:"width .15s"}}/></div><input type="range" aria-label="拖动压缩占比阈值" min={10} max={99} step={1} value={Math.max(10,Math.min(99,cur.thresholdPct))} onChange={e=>setDraft({...cur,thresholdPct:Number(e.target.value)})} className="w-full accent-[var(--accent)]"/><p className="wx3-meta">这里显示策略阈值，不是实际占用。Token 提醒线独立生效，按原有策略保存。</p></div>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="min-w-[150px] flex-1 text-[13px] text-[var(--dim)]">
          提醒线（token，{fmtTokens(cur.thresholdTokens)}）
          <input
            {...FIELDS.saveContextPolicy.thresholdTokens}
            aria-label="压缩提醒线 token 数"
            value={cur.thresholdTokens}
            onChange={(e) =>
              setDraft({
                ...cur,
                thresholdTokens: Math.max(
                  0,
                  Math.trunc(Number(e.target.value) || 0),
                ),
              })
            }
            className="mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base tabular-nums text-[var(--text)] outline-none"
          />
        </label>
        <label className="min-w-[110px] flex-1 text-[13px] text-[var(--dim)]">
          占比线（%）
          <input
            {...FIELDS.saveContextPolicy.thresholdPct}
            aria-label="压缩占比线百分比"
            value={Math.round(cur.thresholdPct)}
            onChange={(e) =>
              setDraft({
                ...cur,
                thresholdPct: Math.max(
                  0,
                  Math.trunc(Number(e.target.value) || 0),
                ),
              })
            }
            className="mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base tabular-nums text-[var(--text)] outline-none"
          />
        </label>
        <button
          type="button"
          aria-label="保存自动压缩策略"
          disabled={!dirty || save.isPending}
          onClick={() => {
            if (cur.thresholdTokens < 10000) {
              setError("提醒线至少 1 万 token，改大一点再保存。");
              return;
            }
            if (cur.thresholdPct < 10 || cur.thresholdPct > 99) {
              setError("占比线填 10 到 99 之间的数。");
              return;
            }
            save.mutate();
          }}
          className="flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
        >
          {save.isPending ? "保存中…" : "保存策略"}
        </button>
      </div>
      {notice && (
        <p role="status" className="mt-2 text-[14px] leading-6 text-[var(--text)]">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </section>
  );
}

// 最近压缩记录（负责人留痕）：谁、何时、压前压后、自动还是批准。
// 数据来自 context-live log；没有就明说还没有。
function ContextLogCard({ snap }: { snap: Snapshot }) {
  const log = [...snap.contextLive.log].reverse(); const [selected,setSelected]=useState(0); const entry=log[Math.min(selected,Math.max(0,log.length-1))];
  const eventLabel = (e: (typeof log)[number]): string =>
    e.event === "archived"
      ? `已归档${e.idleHours > 0 ? `（闲置 ${Math.round(e.idleHours)} 小时）` : ""}`
      : e.event === "policy-created"
        ? "自动压缩策略已建立"
        : e.event === "compacted"
          ? "已压缩"
          : e.event === "approved"
            ? "批准压缩"
            : e.event === "skipped" || e.event === "skip"
              ? "先别做"
              : e.event === "failed"
                ? "压缩失败"
                : e.event || "";
  const titleOf = (e: (typeof log)[number]): string =>
    e.title ||
    snap.contextLive.sessions.find((x) => x.sessionId === e.sessionId)
      ?.title ||
    "";
  return (
    <section aria-label="最近压缩记录" className="grp px-5 py-4 cw-log">
      <p className="text-[17px] font-semibold text-[var(--text)]">
        最近压缩记录
      </p>
      {log.length === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          还没有压缩记录。
          {snap.contextLive.generatedAt
            ? "暂无记录。"
            : "水位未连接。"}
        </p>
      ) : (
        <><div className="space-y-3 py-3">{entry&&<><div className="text-sm text-[var(--dim)]">{eventLabel(entry)} · {entry.at?clockText(entry.at):"未知时间"}</div>{entry.event==="compacted"&&entry.beforeTokens>0&&entry.afterTokens>=0?<><div className="text-2xl font-semibold tabular-nums">{fmtTokens(entry.beforeTokens-entry.afterTokens)} token 净释放</div>{[["压缩前",entry.beforeTokens],["压缩后",entry.afterTokens]].map(([label,v])=><div key={label}><div className="flex justify-between text-sm"><span>{label}</span><span>{fmtTokens(Number(v))}</span></div><div className="h-3 rounded-full bg-[var(--surface-alt)] overflow-hidden"><div className="h-full bg-[var(--accent)]" style={{width:`${Number(v)/Math.max(entry.beforeTokens,entry.afterTokens,1)*100}%`,transition:"width 200ms"}}/></div></div>)}</>:<p className="text-sm text-[var(--dim)]">没有可核实的实际压缩前后值</p>}<input aria-label="压缩记录回放" type="range" min={0} max={Math.max(0,log.length-1)} value={Math.min(selected,log.length-1)} onChange={e=>setSelected(Number(e.target.value))} className="w-full accent-[var(--accent)]"/><div className="flex justify-between text-xs text-[var(--dim)]"><span>最新</span><span>{Math.min(selected+1,log.length)} / {log.length}</span><span>较早</span></div></>}</div><ul className="grp-divide mt-1">
          {log.map((e, i) => (
            <li
              key={`${e.at}-${e.agent}-${i}`}
              className="py-2 text-[14px] leading-6 text-[var(--dim)]"
            >
              <button type="button" className="block w-full text-left cw-log-row" onClick={()=>setSelected(i)}>{e.agent ? (
                <span className="font-semibold text-[var(--text)]">
                  {sessionAgentLabel(e.agent)}
                </span>
              ) : null}
              {titleOf(e) ? `「${titleOf(e)}」` : ""}
              {eventLabel(e) ? ` ${eventLabel(e)}` : ""}
              {e.at ? ` · ${clockText(e.at)}` : ""}
              {(e.beforeTokens > 0 || e.afterTokens > 0) && (
                <span className="tabular-nums">
                  {" "}
                  · {fmtTokens(e.beforeTokens)} → {fmtTokens(e.afterTokens)}{" "}
                  token
                </span>
              )}
              {e.trigger ? ` · ${compactTriggerLabel(e.trigger)}` : ""}
              {e.result ? ` · ${e.result}` : ""}</button>
            </li>
          ))}
        </ul></>
      )}
    </section>
  );
}

// 待我定压缩审批卡：读 context-live approvals，谁、当前多少、预计
// 压后多少写清；批准立刻写后端并通知统筹执行，先别做卡不复活。
function ContextApprovalCards({ snap }: { snap: Snapshot }) {
  const queryClient = useQueryClient();
  const [local, setLocal] = useState<
    Record<string, { decision: string; synced: boolean }>
  >({});
  const [pending,setPending]=useState<{id:string;decision:"approve"|"skip"}|null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const approvals = snap.contextLive.approvals;
  const list = useListLimit(approvals.length, TOP_CARD_INITIAL);
  if (approvals.length === 0) return null;
  const executedOf = (a: ContextApproval) =>
    snap.contextLive.log.find(
      (e) =>
        (e.approvalId && e.approvalId === a.id) ||
        (a.sessionId && e.sessionId === a.sessionId && e.afterTokens > 0),
    );
  const decide = async (a: ContextApproval, decision: "approve" | "skip") => {
    if (busy) return;
    setBusy(`${a.id}-${decision}`);
    setError("");
    try {
      const r = await api.decideContextApproval({
        id: a.id,
        decision,
        agent: a.agent,
        sessionId: a.sessionId,
        title: a.title,
        contextTokens: a.contextTokens,
        estAfterTokens: a.estAfterTokens,
      });
      setLocal((cur) => ({
        ...cur,
        [a.id]: { decision: r.decision.decision, synced: r.decision.synced },
      }));
      await queryClient.invalidateQueries({ queryKey: ["live"] });
      await queryClient.invalidateQueries({ queryKey: ["context-control"] });
    } catch (e) {
      setError(
        `决定没存上：${e instanceof Error ? e.message : "服务异常"}。卡还在，再点一次。`,
      );
    } finally {
      setBusy("");
    }
  };
  return (
    <>
      {error && (
        <p role="alert" className="text-sm text-[var(--red)]">
          {error}
        </p>
      )}
      {approvals.slice(0, list.limit).map((a) => {
        const decision = local[a.id]?.decision || a.decision;
        const synced = local[a.id]?.synced ?? a.decisionSynced;
        const executed = decision === "approve" ? executedOf(a) : undefined;
        const saved = Math.max(0, a.contextTokens - a.estAfterTokens);
        return (
          <section
            key={a.id}
            aria-label={`压缩审批：${sessionAgentLabel(a.agent)}`}
            className="grp approve-card px-5 py-4"
          >
            <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
              压缩审批：{sessionAgentLabel(a.agent)}
              {a.title ? `「${a.title}」` : ""}
            </p>
            <p className="mt-1 text-[14px] leading-6 tabular-nums text-[var(--dim)]">
              当前上下文 {fmtTokens(a.contextTokens)} token
              {a.estAfterTokens > 0
                ? `，预计压后约 ${fmtTokens(a.estAfterTokens)} token${saved > 0 ? `（省 ${fmtTokens(saved)}）` : ""}`
                : ""}
              。统筹也可以直接批，你点了立刻执行。
            </p>
            {a.contextTokens>0&&a.estAfterTokens>0&&<div className="my-3 space-y-2"><div className="flex justify-between text-sm"><span>预计保留 {fmtTokens(a.estAfterTokens)}</span><span>预计释放 {fmtTokens(saved)}</span></div><div className="h-3 overflow-hidden rounded-full bg-[var(--surface-alt)]"><div className="h-full bg-[var(--accent)]" style={{width:`${Math.min(100,a.estAfterTokens/a.contextTokens*100)}%`}}/></div><p className="text-xs text-[var(--dim)]">预计值</p></div>}
            {(a.note || a.estCostUsd > 0) && (
              <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
                {a.note ? `为什么要你批：${a.note}` : ""}
                {a.estCostUsd > 0
                  ? `${a.note ? " · " : ""}预计花费约 $${a.estCostUsd.toFixed(2)}`
                  : ""}
              </p>
            )}
            {executed ? (
              <p role="status" className="mt-2 text-[14px] font-medium leading-6 text-[var(--text)]">
                已执行：{fmtTokens(executed.beforeTokens)} →{" "}
                {fmtTokens(executed.afterTokens)} token
                {executed.at ? `（${clockText(executed.at)}）` : ""}
              </p>
            ) : decision === "approve" ? (
              <p role="status" className="mt-2 text-[14px] font-medium leading-6 text-[var(--text)]">
                已批准，等统筹执行。
                {synced
                  ? "已保存。"
                  : "已保存，待同步。"}
              </p>
            ) : decision === "skip" ? (
              <p role="status" className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
                已定先别做，这张卡不会再回来。
              </p>
            ) : (
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  aria-label={`批准压缩${sessionAgentLabel(a.agent)}的会话`}
                  disabled={!!busy}
                  onClick={() => setPending({id:a.id,decision:"approve"})}
                  className="approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
                >
                  {busy === `${a.id}-approve` ? "批准中…" : "批准压缩"}
                </button>
                <button
                  type="button"
                  aria-label={`先别压缩${sessionAgentLabel(a.agent)}的会话`}
                  disabled={!!busy}
                  onClick={() => setPending({id:a.id,decision:"skip"})}
                  className="approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50"
                >
                  {busy === `${a.id}-skip` ? "保存中…" : "先别做"}
                </button>
              </div>
            )}
            <BottomSheet open={pending?.id===a.id} title="核对压缩决定" onClose={()=>setPending(null)}><div className="space-y-3 py-3"><DetailLine label="会话" value={a.title||sessionAgentLabel(a.agent)}/><DetailLine label="决定" value={pending?.decision==="approve"?"批准压缩":"先别做"}/><DetailLine label="预计压缩后" value={a.estAfterTokens>0?fmtTokens(a.estAfterTokens):"未知"}/><button disabled={!!busy||!!decision} className="approve-act min-h-[48px] w-full rounded-xl bg-[var(--accent)] text-[var(--on-accent)]" onClick={()=>{if(pending&&pending.id===a.id&&!decision){const op=pending.decision;setPending(null);void decide(a,op)}}}>确认决定</button></div></BottomSheet>
          </section>
        );
      })}
      <ListMoreFooter label="压缩审批" total={approvals.length} list={list} />
    </>
  );
}

// 队列区（谁在干页）：四类真计数 + 待核对单列 + 按队员分道。
// 暂停/继续/取消/插队/确认已送到都走服务端落盘，失败明说；
// 已取消不复活（服务端保证），在跑的已投递不放假暂停按钮。
type QueueEntry = ApiResponse<typeof api, "getQueue">["entries"][number];

// ---------- 处置卡 / 互发 / 事件流 / 记忆审计 / 截屏 / 远程 ----------
// 审美沿用现行 grp/胶囊样式，不新增视觉令牌；头像用现有 Avatar。
function DispositionCards({ snap, bots, chiefCn }: { snap: Snapshot; bots: Bot[]; chiefCn: string }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const roomsQ = useQuery({ queryKey: ["rooms"], queryFn: () => api.getRooms({}) });
  const logQ = useQuery({ queryKey: ["dispositions"], queryFn: () => api.getDispositions({}) });
  const leads = (roomsQ.data?.rooms ?? [])
    .filter((r) => r.kind !== "single" && r.leadCn && r.leadCn !== chiefCn)
    .map((r) => r.leadCn);
  const actors: string[] = ["我", chiefCn, ...[...new Set<string>(leads)]];
  const [section,setSection]=useState("stuck"); const [selected,setSelected]=useState(""); const [pending,setPending]=useState<"resume"|"reassign"|"cancel"|null>(null); const [note,setNote]=useState("");
  const [actor, setActor] = useState(chiefCn); // 默认统筹处置, 不默认推给绽
  const [reassignTo, setReassignTo] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const nowMs = Date.now();
  const stuck = snap.tasks.filter(
    (t) =>
      t.status === "FAILED" ||
      t.status === "停滞/待输入" ||
      t.status === "BLOCKED" ||
      taskStale(t, nowMs),
  );
  // 加速前端31：处置区卡住件真数据近400件（BLOCKED为主）原全量渲染，
  // 桌面任务页+手机背景区共用本组件，照顶部卡口径 initial=10 限量；
  // 先按状态筛选再限量，标题「N 件卡住」全量不变，页脚可展开全部。
  const stuckList = useListLimit(stuck.length, TOP_CARD_INITIAL);
  // 加速前端36：处置历史原全量渲染（logQ dispositions），照卡住件同口径
  // initial=10 限量；先取全量数组同源 total 再 slice，页脚可展开全部，
  // 空态判定仍全量，标题「N 件卡住」不受影响。
  const dispositions = logQ.data?.dispositions ?? [];
  const logList = useListLimit(dispositions.length, TOP_CARD_INITIAL);
  const act = async (t: Task, op: "resume" | "reassign" | "cancel") => {
    const toKey = reassignTo[t.id] ?? "";
    if (op === "reassign" && !toKey) { setError("改派先选接手的人。"); return; }
    setBusy(`${t.id}-${op}`); setError(""); setDone("");
    try {
      const out = await api.disposeTask({
        taskId: t.id, op, actor,
        toOwner: op === "reassign" ? toKey : "",
        toOwnerCn: op === "reassign" ? displayName(toKey) : "",
        ownerCn: t.owner ? displayName(t.owner) : "",
        note: note.trim(),
      });
      setDone(`已处置：影响 ${out.affected.length} 条，指令${out.queueStatus === "queued" ? "已入队等投递" : out.queueStatus}。`);
      await queryClient.invalidateQueries({ queryKey: ["live"] });
      await queryClient.invalidateQueries({ queryKey: ["dispositions"] });
      await queryClient.invalidateQueries({ queryKey: ["queue-board"] });
    } catch (e) {
      // 乐观更新失败回滚：界面没先改状态，失败明说，卡原样保留。
      setError(`处置没成，已回滚：${e instanceof Error ? e.message : "服务异常"}。卡还在，可以重试。`);
    } finally { setBusy(""); }
  };
  const taskById = new Map<string, Task>(snap.tasks.map((x) => [x.id, x]));
  const waitsOf = (t: Task): string => {
    const deps = t.dependsOn
      .map((id) => taskById.get(id))
      .filter((d): d is Task => !!d && d.status !== "DONE");
    if (deps.length > 0)
      return `等 ${deps.map((d) => `${displayName(d.owner) || "没主人"} 的「${plainTaskTitle(d)}」`).join("、")}`;
    const ownerBot = bots.find((b) => b.name === t.owner);
    if (ownerBot?.running) return `${displayName(t.owner)} 正在忙别的`;
    return "等谁未知（数据源没给）";
  };
  return (
    <section aria-label="任务处置区" className="grp mb-3 px-4 py-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-[17px] font-bold text-[var(--text)]">处置区</h3>
        <span className="text-[13px] text-[var(--dim)]">
          {stuck.length > 0 ? `${stuck.length} 件卡住, 统筹在处置，不用你管` : "没有卡住的任务"}
        </span>
        <span className="ml-auto flex flex-wrap gap-1.5" role="group" aria-label="谁来处置">
          {actors.map((a) => (
            <button key={a} type="button" aria-label={`谁来处置：${a === "我" ? "我自己" : a === chiefCn ? `统筹 ${a}` : `负责人 ${a}`}`} aria-pressed={actor === a} onClick={() => setActor(a)}
              className={`min-h-[48px] rounded-full px-3 text-[13px] font-medium ${actor === a ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"}`}>
              {a === "我" ? "我自己" : a === chiefCn ? `统筹 ${a}` : `负责人 ${a}`}
            </button>
          ))}
        </span>
      </div>
      {stuck.length === 0 && (
        <p className="mt-1 text-[14px] leading-5 text-[var(--dim)]">
          没有卡住的活。真卡住了统筹先处置, 不推给你; 你想插手再点开看。
        </p>
      )}
      {stuck.length > 0 && (
        <p className="mt-1 text-[14px] leading-5 text-[var(--dim)]">
          起因：这几件没走通或久没动静。现在：统筹按续跑、改派、取消处置。你要决定：不用管, 处置完报结果。
        </p>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {done && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{done}</p>}
<ApprovedTabs label="异常处置" items={[{"id": "stuck", "label": "当前异常"}, {"id": "log", "label": "处置历史"}]} value={section} onChange={(v) => { setSection(v); stuckList.reset(); logList.reset(); }}/><div hidden={section!=="stuck"}>
      <div className="grp-divide mt-1">
        {stuck.slice(0, stuckList.limit).map((t) => (
          <div key={t.id} id={`disposition-${t.id}`} className="py-3">
            <button className="flex min-h-[48px] w-full items-center justify-between gap-2 text-left" onClick={()=>{setSelected(t.id);setPending(null);setNote("")}}><span className="min-w-0 break-words font-medium">{plainTaskTitle(t)}</span><span className="text-xs text-[var(--dim)]">{STATUS_LABEL[t.status]} ›</span></button>{selected===t.id&&<BottomSheet open={selected===t.id} title="异常任务处置" onClose={()=>{setSelected("");setPending(null)}}><div className="space-y-3 py-3"><strong>{plainTaskTitle(t)}</strong><div className="space-y-2">{t.dependsOn.map(id=>{const d=taskById.get(id);return d&&d.status!=="DONE"?<div key={id} className="rounded-lg border border-[var(--border)] p-2 text-center text-sm">{plainTaskTitle(d)} · {STATUS_LABEL[d.status]}<div aria-hidden="true">↓</div></div>:null})}<div className="rounded-lg border border-[var(--border)] p-2 text-center text-sm">{plainTaskTitle(t)}</div></div>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              主人 {t.owner ? displayName(t.owner) : "没登记"} · {STATUS_LABEL[t.status]}
              {t.lastActivityAt ? ` · 最后动静 ${clockText(t.lastActivityAt)}` : " · 最后动静未知"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              原指令：{t.acceptance ? cleanRecordText(t.acceptance) : "数据源没给原指令，未知"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              卡住原因：{t.statusNote ? cleanRecordText(t.statusNote) : "暂无说明"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">{waitsOf(t)}</p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <button type="button" disabled={!!busy} onClick={() => setPending("resume")}
                className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)] disabled:opacity-50">
                {busy === `${t.id}-resume` ? "续跑中…" : "续跑"}
              </button>
              <select aria-label={`改派给谁：${plainTaskTitle(t)}`} value={reassignTo[t.id] ?? ""}
                onChange={(e) => setReassignTo((cur) => ({ ...cur, [t.id]: e.target.value }))}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
                <option value="">改派给…</option>
                {bots.filter((b) => b.name !== t.owner).map((b) => (
                  <option key={b.name} value={b.name}>{displayName(b.name)}</option>
                ))}
              </select>
              <button type="button" disabled={!!busy} onClick={() => setPending("reassign")}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)] disabled:opacity-50">
                {busy === `${t.id}-reassign` ? "改派中…" : "改派"}
              </button>
              <button type="button" disabled={!!busy} onClick={() => setPending("cancel")}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--red)] disabled:opacity-50">
                {busy === `${t.id}-cancel` ? "取消中…" : "取消整支"}
              </button>
            </div>{pending&&<div className="space-y-2"><p className="font-medium">核对：{pending==="resume"?"续跑":pending==="reassign"?"改派":"取消整支"}</p><textarea aria-label="处置原因" value={note} onChange={e=>setNote(e.target.value)} className="w-full rounded-lg bg-[var(--surface-alt)] p-2" placeholder="说明原因（可选）"/><button disabled={!!busy||(pending==="reassign"&&!reassignTo[t.id])} className="min-h-[48px] w-full rounded-lg bg-[var(--accent)] text-[var(--on-accent)]" onClick={()=>{if(pending){void act(t,pending);setPending(null)}}}>确认处置</button></div>}{error&&<p role="alert">{error}</p>}{done&&<p role="status">{done}</p>}</div></BottomSheet>}
          </div>
        ))}
      </div>
      <ListMoreFooter label="卡住任务" total={stuck.length} list={stuckList} />
      </div>
      {dispositions.length > 0 && (
        <div hidden={section!=="log"}>
          <div className="grp-divide">
            {dispositions.slice(0, logList.limit).map((d) => {
              const task = snap.tasks.find((t) => t.id === d.taskId);
              return (
                <p key={d.id} className="py-2 text-[13px] leading-5 text-[var(--dim)]">
                  {clockText(d.createdAt)} · {d.actor} {d.op === "resume" ? "续跑" : d.op === "reassign" ? `改派给 ${displayName(d.toOwner)}` : "取消整支"}
                  「{task ? plainTaskTitle(task) : "一条活"}」
                  {task && (task.status === "DONE" || task.status === "CANCELLED") ? " · 已终局，不能再处置" : ""}
                  {d.note ? ` · ${d.note}` : ""}
                </p>
              );
            })}
          </div>
          <ListMoreFooter label="处置历史" total={dispositions.length} list={logList} />
        </div>
      )}
    </section>
  );
}

function AgentMsgSection({ bots }: { bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const discQ = useQuery({ queryKey: ["member-discovery"], queryFn: () => api.getMemberDiscovery({}) });
  const queueQ = useQuery({
    queryKey: ["agent-msg-queue"],
    queryFn: () => api.getQueue({ status: "", limit: 200 }),
    refetchInterval: 20000,
  });
  const [action,setAction]=useState(""); const [discover,setDiscover]=useState(false);
  const [fromCn, setFromCn] = useState("");
  const [toCn, setToCn] = useState("");
  const [text, setText] = useState("");
  const [channel, setChannel] = useState<"free" | "subscription" | "metered">("subscription");
  const [allowMetered, setAllowMetered] = useState(false);
  const [replyTo, setReplyTo] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const names = bots.map((b) => displayName(b.name));
  const send = async () => {
    if (!fromCn || !toCn || !text.trim()) { setError("选好发件人、收件人，写一句话再发。"); return; }
    setError(""); setNotice("");
    try {
      const out = await api.sendAgentMessage({
        id: `am-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        fromCn, toCn, text: text.trim(), replyTo, channel, allowMetered,
      });
      setNotice(out.gated ? `闸门拦下：${out.gated}` : `已入队：${fromCn} → ${toCn}，等投递。`);
      setText(""); setReplyTo("");
      await queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] });
      await queryClient.invalidateQueries({ queryKey: ["queue-board"] });
      await queryClient.invalidateQueries({ queryKey: ["member-discovery"] });
    } catch (e) {
      setError(`没发出去：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  const entries = (queueQ.data?.entries ?? []).filter(
    (e) => names.includes(e.from) || names.includes(e.to),
  );
  const repliedIds = new Set(entries.map((e) => e.replyTo).filter(Boolean));
  const receiptOf = (e: (typeof entries)[number]): string =>
    e.status === "cancelled" ? "已取消"
    : e.status === "paused" ? `待我定放行${e.error ? `：${e.error}` : ""}`
    : e.status === "failed" ? `失败${e.error ? `：${e.error}` : ""}`
    : repliedIds.has(e.id) ? "已回复"
    : e.readAt ? `已读 ${clockText(e.readAt)}`
    : e.status === "delivered" ? "已送达，等回复"
    : "排队中，等投递";
  return (
    <section aria-label="队员互发" className="grp mb-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">队员互发</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        成员互发记录。单日 {discQ.data?.dailyLimit ?? 20} 条、单链 {discQ.data?.chainLimit ?? 5} 层上限，超限进待我定。
      </p>
      <HomePageRow title="成员发现" value={`${discQ.data?.members.length??0} 人`} onClick={()=>setDiscover(true)}/>{discover&&<HomeSubpage title="成员发现" onClose={()=>setDiscover(false)} nested>
        <div className="grp-divide">
          {(discQ.data?.members ?? []).map((m) => (
            <div key={m.key} className="flex flex-wrap items-center gap-2 py-2">
              <Avatar name={m.key} size={36} />
              <span className="min-w-0 flex-1 text-[14px] leading-5 text-[var(--text)]">
                {displayName(m.key)}
                <span className="block text-[13px] text-[var(--dim)]">
                  {m.duty ? cleanRecordText(m.duty).slice(0, 60) : "职责未登记"} · {m.busy} · 今日已发 {m.sentToday} · {m.gate}
                </span>
              </span>
              <button type="button" onClick={() => {setToCn(displayName(m.key));setDiscover(false);}}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                发给他
              </button>
            </div>
          ))}
          {(discQ.data?.members.length ?? 0) === 0 && (
            <p className="py-2 text-[14px] text-[var(--dim)]">暂无成员名单。</p>
          )}
        </div>
      </HomeSubpage>}
      <div className="mt-2 flex flex-wrap gap-2">
        <select aria-label="发件队员" value={fromCn} onChange={(e) => {setFromCn(e.target.value);setReplyTo("");setAllowMetered(false);}}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">谁发…</option>
          {names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <select aria-label="收件队员" value={toCn} onChange={(e) => {setToCn(e.target.value);setReplyTo("");setAllowMetered(false);}}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">发给谁…</option>
          {names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <select aria-label="渠道" value={channel} onChange={(e) => setChannel(e.target.value as typeof channel)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="free">免费</option>
          <option value="subscription">订阅</option>
          <option value="metered">非免费（按量）</option>
        </select>
      </div>
      {channel === "metered" && (
        <label className="mt-2 flex min-h-[48px] items-center gap-2 text-[14px] text-[var(--text)]">
          <input type="checkbox" checked={allowMetered} onChange={(e) => setAllowMetered(e.target.checked)} />
          显式放行非免费渠道（不勾就进待我定）
        </label>
      )}
      {replyTo && <p className="mt-1 text-[13px] text-[var(--dim)]">正在回复一条消息，线程串联。</p>}
      <div className="mt-2 flex gap-2">
        <input aria-label="互发内容" value={text} onChange={(e) => setText(e.target.value)}
          placeholder="派个小活或问一句" {...FIELDS.sendAgentMessage.text}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" onClick={() => void send()}
          className="min-h-[48px] shrink-0 rounded-full bg-[var(--accent)] px-5 text-[15px] font-medium text-[var(--on-accent)]">
          发送
        </button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
      <div className="grp-divide mt-2">
        {entries.filter(e=>!fromCn||!toCn||(e.from===fromCn&&e.to===toCn)||(e.from===toCn&&e.to===fromCn)).slice().reverse().map((e) => (
          <div key={e.id} style={{display:"flex",flexDirection:"column",alignItems:e.from===fromCn?"flex-end":"flex-start",padding:"10px 0"}}>
            <p className="text-[14px] leading-5 text-[var(--text)]">
              {e.replyTo ? "↳ " : ""}{e.from} → {e.to}
            </p>
            <p style={{maxWidth:"90%",padding:"10px 12px",borderRadius:8,background:"var(--surface-alt)",whiteSpace:"pre-wrap",overflowWrap:"anywhere"}}>{e.text}</p>
            <p className="mt-0.5 text-[13px] text-[var(--dim)]">
              {clockText(e.createdAt)} · 状态：{receiptOf(e)}
            </p>
            <button type="button" className="min-h-[44px] text-sm" aria-label={`消息操作 ${e.id}`} onClick={()=>setAction(e.id)}>•••</button>{action===e.id&&<HomeSubpage title="消息操作" onClose={()=>setAction("")} nested><div className="space-y-2">
              {!e.readAt && e.status !== "cancelled" && (
                <button type="button" aria-label={`标已读：${e.from}发给${e.to}`}
                  onClick={() => void api.markAgentMsgRead({ id: e.id }).then(() => queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] }))}
                  className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                  标已读
                </button>
              )}
              <button type="button" aria-label={`回复：${e.from}发给${e.to}`}
                onClick={() => { setFromCn(e.to); setToCn(e.from); setReplyTo(e.id); setAction(""); setAllowMetered(false); }}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                回复
              </button>
              {e.status === "failed" && (
                <button type="button" aria-label={`重新发送：${e.from}发给${e.to}`}
                  onClick={() => void api.retryQueue({ id: e.id }).then(() => queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] })).catch((err: unknown) => setError(`重发没成：${err instanceof Error ? err.message : "服务异常"}`))}
                  className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                  重新发送
                </button>
              )}
            </div></HomeSubpage>}
          </div>
        ))}
        {entries.filter(e=>!fromCn||!toCn||(e.from===fromCn&&e.to===toCn)||(e.from===toCn&&e.to===fromCn)).length === 0 && (
          <p className="py-2 text-[14px] text-[var(--dim)]">还没有队员互发记录。</p>
        )}
      </div>
    </section>
  );
}

function OverLimitCards() {
  const queryClient = useQueryClient();
  const queueQ = useQuery({
    queryKey: ["queue-board"],
    queryFn: () => api.getQueue({ status: "", limit: 200 }),
    refetchInterval: 20000,
  });
  const [error, setError] = useState(""); const [pending,setPending]=useState<{id:string;kind:"resume"|"cancel"}|null>(null); const [busy,setBusy]=useState(false); const [notice,setNotice]=useState("");
  const gated = (queueQ.data?.entries ?? []).filter(
    (e) => e.status === "paused" && e.error.includes("待我定"),
  );
  if (gated.length === 0 && !notice) return null;
  const op = async (id: string, kind: "resume" | "cancel") => {
    setError(""); setNotice("");setBusy(true);
    try {
      await api.queueOp({ id, op: kind });
      await queryClient.invalidateQueries({ queryKey: ["queue-board"] });
      await queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] });setNotice("操作已由服务确认");setPending(null);
    } catch (e) {
      setError(`没处理成：${e instanceof Error ? e.message : "服务异常"}`);
    } finally {setBusy(false);}
  };
  return (
    <section aria-label="互发超限待我定" className="grp mb-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">互发超限，等你放行</h3>
      {error && <p role="alert" className="mt-1 text-sm text-[var(--red)]">{error}</p>}
      <div className="grp-divide mt-1">
        {gated.map((e) => (
          <div key={e.id} className="py-3">
            <p className="text-[14px] leading-5 text-[var(--text)]">{e.from} → {e.to}：{cleanRecordText(e.text)}</p>
            <p className="mt-0.5 text-[13px] text-[var(--dim)]">{e.error}</p>
            <div className="mt-2 flex gap-2">
              <button type="button" onClick={()=>setPending({id:e.id,kind:"resume"})}
                className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)]">放行发送</button>
              <button type="button" onClick={()=>setPending({id:e.id,kind:"cancel"})}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--red)]">丢弃</button>
            </div>
          </div>
        ))}
      </div>
      {notice&&<p role="status">{notice}</p>}<BottomSheet open={!!pending} title="核对消息处置" onClose={()=>{if(!busy)setPending(null)}}>{pending&&<div className="space-y-3"><p>{pending.kind==="resume"?"放行本条消息":"丢弃本条消息"}</p><p className="whitespace-pre-wrap break-words">{gated.find(e=>e.id===pending.id)?.text||"记录已变化，请重新核对"}</p>{error&&<p role="alert">{error}</p>}<button type="button" className="row-btn" disabled={busy||!gated.some(e=>e.id===pending.id)} onClick={()=>void op(pending.id,pending.kind)}>{busy?"处理中…":"确认处置"}</button></div>}</BottomSheet>
    </section>
  );
}

function ScreenshotAsk({ bots }: { bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const history=useRef<ImageData[]>([]); const [undoCount,setUndoCount]=useState(0); const [step,setStep]=useState(0); const [sending,setSending]=useState(false); const generation=useRef(0);
  const [hasImage, setHasImage] = useState(false);
  const [redacted, setRedacted] = useState(false);
  const [toCn, setToCn] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const dragRef = useRef<{ x: number; y: number } | null>(null);
  const onFile = (file: File | undefined) => {
    if (!file) return;
    const request=++generation.current; setHasImage(false);setRedacted(false);setStep(0);setError("");
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      const canvas = canvasRef.current;
      if (!canvas||request!==generation.current) {URL.revokeObjectURL(url);return;}
      const scale = Math.min(1, 900 / img.width, 1600 / img.height);
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext("2d")?.drawImage(img, 0, 0, canvas.width, canvas.height);
      URL.revokeObjectURL(url);
      history.current=[];setUndoCount(0);setHasImage(true); setRedacted(false);
    };
    img.onerror=()=>{URL.revokeObjectURL(url);if(request===generation.current)setError("图片无法读取，请重新选择。");};
    img.src = url;
  };
  const pos = (e: React.PointerEvent) => {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const rect = canvas.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) / rect.width) * canvas.width,
      y: ((e.clientY - rect.top) / rect.height) * canvas.height,
    };
  };
  const send = async () => {
    const canvas = canvasRef.current;
    if(sending)return;
    if (!canvas || !hasImage) { setError("先选一张图。"); return; }
    if (!redacted) { setError("发送前必须涂黑确认：敏感处涂黑，勾上确认再发。"); return; }
    if (!toCn || !note.trim()) { setError("选好队员，写一句话再发。"); return; }
    setError(""); setNotice("");setSending(true);
    try {
      const dataUrl = canvas.toDataURL("image/png");
      const out = await api.sendScreenshotAsk({
        id: `shot-${Date.now()}`,
        toCn, note: note.trim(),
        imageBase64: dataUrl.split(",")[1] ?? "",
        mimeType: "image/png", redacted,
      });
      setNotice(`已发送给 ${toCn}，在队列查看。`);
      setNote("");
    } catch (e) {
      setError(`没发出去：${e instanceof Error ? e.message : "服务异常"}`);
    }finally{setSending(false);}
  };
  return (
    <section aria-label="截屏提问" className="grp mb-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">截屏提问</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        上传图片后拖动涂黑敏感处，确认后发送。
      </p>
      <label className="mt-2 flex min-h-[48px] cursor-pointer items-center rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">
        选图片
        <input type="file" accept="image/png,image/jpeg" className="sr-only" aria-label="选要提问的图片"
          onChange={(e) => onFile(e.target.files?.[0])} />
      </label>
      <div className="wx3-meta">第 {step+1} 步 / 2 · {step===0?"编辑并确认图片":"选择接收人"}</div><canvas ref={canvasRef} aria-label="涂黑画布：在图上拖动涂黑敏感处"
        className={`mt-2 w-full touch-none rounded-[16px] border border-[var(--border)] ${hasImage && step===0 ? "" : "hidden"}`}
        onPointerDown={(e)=>{const c=canvasRef.current;const g=c?.getContext("2d");if(!c||!g)return;history.current=[...history.current.slice(-11),g.getImageData(0,0,c.width,c.height)];setUndoCount(history.current.length);dragRef.current=pos(e);e.currentTarget.setPointerCapture(e.pointerId);setRedacted(false);}}
        onPointerMove={(e)=>{const start=dragRef.current,c=canvasRef.current,g=c?.getContext("2d"),before=history.current.at(-1);if(!start||!g||!before)return;const end=pos(e);g.putImageData(before,0,0);g.fillStyle="#000";g.fillRect(Math.min(start.x,end.x),Math.min(start.y,end.y),Math.abs(end.x-start.x),Math.abs(end.y-start.y));}}
        onPointerUp={()=>{dragRef.current=null;}} onPointerCancel={()=>{dragRef.current=null;}}/>
      {hasImage&&step===0&&<button type="button" aria-label="撤销涂黑" disabled={!undoCount} className="min-h-[44px] text-sm text-[var(--accent)]" onClick={()=>{const before=history.current.pop();if(before)canvasRef.current?.getContext("2d")?.putImageData(before,0,0);setUndoCount(history.current.length);setRedacted(false);}}>撤销上一处涂黑（{undoCount}）</button>}
      {hasImage && step===0 && (
        <label className="mt-2 flex min-h-[48px] items-center gap-2 text-[14px] text-[var(--text)]">
          <input type="checkbox" checked={redacted} onChange={(e) => setRedacted(e.target.checked)} />
          涂黑确认：敏感处已涂黑，可以发
        </label>
      )}
      {step===0?<button type="button" disabled={!hasImage||!redacted} title={!hasImage ? "先选一张截屏" : !redacted ? "先涂黑敏感处并确认" : undefined} className="row-btn" onClick={()=>setStep(1)}>继续选择接收人 ›</button>:<><button type="button" disabled={sending} className="row-btn" onClick={()=>{setStep(0);setRedacted(false);}}>返回检查图片</button><div className="mt-2 flex flex-wrap gap-2">
        <select aria-label="截屏提问发给谁" value={toCn} onChange={(e) => setToCn(e.target.value)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">发给谁…</option>
          {bots.map((b) => <option key={b.name} value={displayName(b.name)}>{displayName(b.name)}</option>)}
        </select>
        <input aria-label="截屏提问一句话" value={note} onChange={(e) => setNote(e.target.value)}
          placeholder="一句话问什么" {...FIELDS.sendScreenshotAsk.note}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" disabled={sending||!redacted||!toCn||!note.trim()} onClick={() => void send()}
          className="min-h-[48px] rounded-full bg-[var(--accent)] px-5 text-[15px] font-medium text-[var(--on-accent)]">
          发送
        </button>
      </div></>}
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
    </section>
  );
}

function FileTransferSection({ bots, initialPath = "" }: { bots: Bot[]; initialPath?: string }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const listQ = useQuery({ queryKey: ["file-transfers"], queryFn: () => api.getFileTransfers({}) });
  const [fromCn, setFromCn] = useState("");
  const [toCn, setToCn] = useState("");
  const [path, setPath] = useState(initialPath);
  const [note, setNote] = useState("");
  const [reviews, setReviews] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const names = bots.map((b) => displayName(b.name));
  const send = async () => {
    if (!fromCn || !toCn || !path.trim()) { setError("选好发送人、接收人，填文件定位。"); return; }
    setError(""); setNotice("");
    try {
      const out = await api.sendFileTransfer({
        id: `ft-${Date.now()}`, fromCn, toCn, path: path.trim(), note: note.trim(),
      });
      setNotice(`已登记并入队通知 ${toCn} 评审（${out.queueStatus}）。文件本体不搬家，跨工作区真传输未放开。`);
      setPath(""); setNote("");
      await queryClient.invalidateQueries({ queryKey: ["file-transfers"] });
    } catch (e) {
      setError(`没发出去：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  const review = async (id: string, reviewer: string) => {
    const text = (reviews[id] ?? "").trim();
    if (!text) { setError("评审意见写一句再回写。"); return; }
    setError("");
    try {
      await api.reviewFileTransfer({ id, reviewer, review: text });
      await queryClient.invalidateQueries({ queryKey: ["file-transfers"] });
    } catch (e) {
      setError(`评审没存上：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  return (
    <section aria-label="文件互发评审" className="grp mt-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">文件互发评审</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        发送和评审都有记录。
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        <select aria-label="文件发送人" value={fromCn} onChange={(e) => setFromCn(e.target.value)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">谁发…</option>{names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <select aria-label="文件接收人" value={toCn} onChange={(e) => setToCn(e.target.value)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">发给谁评审…</option>{names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
      </div>
      <input aria-label="文件定位路径" value={path} onChange={(e) => setPath(e.target.value)}
        placeholder="文件定位，如 work/某文件.md" {...FIELDS.sendFileTransfer.path}
        className="mt-2 min-h-[48px] w-full rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
      <div className="mt-2 flex gap-2">
        <input aria-label="文件说明" value={note} onChange={(e) => setNote(e.target.value)}
          placeholder="说明一句" {...FIELDS.sendFileTransfer.note}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" onClick={() => void send()}
          className="min-h-[48px] shrink-0 rounded-full bg-[var(--accent)] px-5 text-[15px] font-medium text-[var(--on-accent)]">发送评审</button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
      <div className="grp-divide mt-2">
        {(listQ.data?.transfers ?? []).map((t) => (
          <div key={t.id} className="py-3">
            <p className="text-[14px] leading-5 text-[var(--text)]">{t.fromCn} → {t.toCn}：{t.path}</p>
            <p className="mt-0.5 text-[13px] text-[var(--dim)]">
              {clockText(t.createdAt)} · {t.status === "reviewed" ? `已评审（${t.reviewer}）` : "等评审"}
              {t.note ? ` · ${t.note}` : ""}
            </p>
            {t.review && <p className="mt-1 text-[14px] leading-5 text-[var(--dim)]">评审：{cleanRecordText(t.review)}</p>}
            {t.status !== "reviewed" && (
              <div className="mt-2 flex gap-2">
                <input aria-label={`评审意见：${t.path}`} value={reviews[t.id] ?? ""}
                  onChange={(e) => setReviews((cur) => ({ ...cur, [t.id]: e.target.value }))}
                  placeholder={`${t.toCn} 的评审意见`} {...FIELDS.reviewFileTransfer.review}
                  className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
                <button type="button" onClick={() => void review(t.id, t.toCn)}
                  className="min-h-[48px] shrink-0 rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">回写评审</button>
              </div>
            )}
          </div>
        ))}
        {(listQ.data?.transfers.length ?? 0) === 0 && (
          <p className="py-2 text-[14px] text-[var(--dim)]">还没有文件互发记录。</p>
        )}
      </div>
    </section>
  );
}

// 巡检卡：watchdog 每 30 秒的逐线判定原样上屏，SSE 推送线在巡检
// 里单独标——推送死了巡检拉起、假活也判。读不到明标，不编造。
const PATROL_LINE_CN: Record<string, string> = {
  collector: "收集器", quota: "额度", orca: "Orca", infra: "基础设施",
  cost: "费用", context: "上下文压缩", queue: "消息队列", backup: "备份",
  sse: "实时更新",
};
function PatrolCard({ snap, pushMode }: { snap: Snapshot; pushMode?: "live" | "fallback" | "off" }) {
  const [filter,setFilter]=useState("all"); const [selected,setSelected]=useState("");
  const patrol = snap.patrol;
  const sseLine = patrol.lines.find((l) => l.key === "sse");
  const bad = patrol.lines.filter((l) => !l.ok);
  return (
    <section aria-label="巡检状态" className="grp px-5 py-4">
      <p className="text-[17px] font-bold leading-6 text-[var(--text)]">巡检</p>
      {patrol.lines.length === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          暂无巡检记录。{pushMode === "live" ? "实时更新中" : "20 秒刷新一次"}。
        </p>
      ) : (
        <>
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
            {patrol.at ? `${clockText(patrol.at)} 判定 · ` : ""}
            {bad.length === 0
              ? `${patrol.lines.length} 条线全正常`
              : `${bad.length} 条线有问题：${bad.map((l) => PATROL_LINE_CN[l.key] ?? l.key).join("、")}，巡检在自愈`}
            {patrol.healed.length > 0
              ? ` · 本轮已拉起 ${patrol.healed.map((k) => PATROL_LINE_CN[k] ?? k).join("、")}`
              : ""}
          </p>
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
            实时更新：
            {sseLine
              ? sseLine.ok
                ? `正常${pushMode === "live" ? "，实时更新中" : pushMode === "off" ? "，自动更新已关" : "，20 秒刷新一次"}`
                : `异常${sseLine.lastError ? `（${sseLine.lastError}）` : ""}，20 秒刷新一次`
              : "暂无巡检记录，20 秒刷新一次"}
          </p>
          <ApprovedTabs label="巡检筛选" value={filter} onChange={setFilter} items={[{id:"all",label:`全部 ${patrol.lines.length}`},{id:"bad",label:`异常 ${bad.length}`}]}/><div style={{display:"grid",gridTemplateColumns:"repeat(2,minmax(0,1fr))",gap:8,marginTop:10}}>{patrol.lines.filter(l=>filter==="all"||!l.ok).map(l=><button key={l.key} type="button" aria-label={`巡检 ${PATROL_LINE_CN[l.key]??l.key}`} onClick={()=>setSelected(l.key)} style={{border:"1px solid var(--border)",borderRadius:10,minHeight:64,padding:10,textAlign:"left"}}><span style={{color:l.ok?"var(--green)":"var(--red)"}}>● {l.ok?"正常":"异常"}</span><b style={{display:"block",overflowWrap:"anywhere"}}>{PATROL_LINE_CN[l.key]??l.key}</b></button>)}</div>{filter==="bad"&&!bad.length&&<p className="wx3-meta">本轮未记录异常。</p>}{patrol.lines.filter(l=>l.key===selected).map(l=><HomeSubpage key={l.key} title={PATROL_LINE_CN[l.key]??l.key} onClose={()=>setSelected("")} nested><section className="grp px-4 py-3"><DetailLine label="巡检判定" value={l.ok?"正常":"异常"}/><DetailLine label="最后判定" value={patrol.at?clockText(patrol.at):"未知"}/><DetailLine label="错误" value={l.lastError||"未记录"}/><DetailLine label="本轮恢复" value={patrol.healed.includes(l.key)?"已拉起":"未记录"}/></section></HomeSubpage>)}
        </>
      )}
    </section>
  );
}

function QueueBoard({ bots }: { bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [queueTab,setQueueTab]=useState("active");
  const [queueMenu,setQueueMenu]=useState("");
  const queueQ = useQuery({
    queryKey: ["queue-board"],
    queryFn: () => api.getQueue({ status: "", limit: 200 }),
    refetchInterval: 10000,
    refetchIntervalInBackground: false,
  });
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["queue-board"] });
    queryClient.invalidateQueries({ queryKey: ["queue"] });
  };
  const op = useMutation({
    mutationFn: (args: { id: string; op: "pause" | "resume" | "cancel" | "bump" | "confirmDelivered" }) =>
      api.queueOp(args),
    onSuccess: (_r, args) => {
      setError("");
      setNotice(
        args.op === "pause"
          ? "暂停了，投递员会跳过这条。"
          : args.op === "resume"
            ? "继续排队，已叫投递员。"
            : args.op === "cancel"
              ? "取消了，不会再投递，也不会复活。"
              : args.op === "bump"
                ? "插队到最前面了。"
                : "确认已送到，这条结了。",
      );
      invalidate();
    },
    onError: (e) => {
      setNotice("");
      setError(`没成：${e instanceof Error ? e.message : "服务异常"}。状态没变。`);
    },
  });
  const retry = useMutation({
    mutationFn: (id: string) => api.retryQueue({ id }),
    onSuccess: () => {
      setError("");
      setNotice("重新发送已入队，等投递确认。");
      invalidate();
    },
    onError: (e) => {
      setNotice("");
      setError(`重发没成：${e instanceof Error ? e.message : "服务异常"}。`);
    },
  });
  const data = queueQ.data;
  const entries = data?.entries ?? [];
  const isRunning = (e: QueueEntry) =>
    e.status === "delivered" && (e.roomStatus === "pending" || e.roomStatus === "delivered");
  const needsCheck = entries.filter((e) => e.status === "failed");
  const dead = entries.filter((e) => e.status === "dead");
  const active = entries.filter(
    (e) => e.status === "queued" || e.status === "sending" || e.status === "paused" || isRunning(e),
  );
  const history = entries.filter(
    (e) => e.status === "cancelled" || (e.status === "delivered" && !isRunning(e)),
  );
  // 加速前端33：消息队列历史（getQueue 上限200）原全量渲染，桌面手机
  // 共用本卡照顶部卡口径 initial=10 限量；先按状态筛选再限量，
  // tab「历史 N」与页脚 total 同源全量，页脚可展开全部。
  const historyList = useListLimit(history.length, TOP_CARD_INITIAL);
  // 加速前端34：进行中 tab（默认 tab，getQueue 上限200）原按道全量渲染，
  // 照顶部卡口径 initial=10 全局限量；先按状态筛选再 slice 后分道，
  // tab「进行中 N」、道头「N 条」与页脚 total 同源全量，页脚可展开全部。
  const activeList = useListLimit(active.length, TOP_CARD_INITIAL);
  // 加速前端35：异常 tab（getQueue 上限200）原 [...needsCheck,...dead]
  // 全量渲染，照顶部卡口径 initial=10 限量；先按状态筛选合并再 slice，
  // tab「异常 N」与页脚 total 同源全量，页脚可展开全部。
  const errorEntries = [...needsCheck, ...dead];
  const errorList = useListLimit(errorEntries.length, TOP_CARD_INITIAL);
  const lanes = new Map<string, QueueEntry[]>();
  for (const e of active) {
    const list = lanes.get(e.to) ?? [];
    list.push(e);
    lanes.set(e.to, list);
  }
  const visibleLanes = new Map<string, QueueEntry[]>();
  for (const e of active.slice(0, activeList.limit)) {
    const list = visibleLanes.get(e.to) ?? [];
    list.push(e);
    visibleLanes.set(e.to, list);
  }
  const botByCn = new Map(bots.map((b) => [displayName(b.name), b]));
  const statusWord = (e: QueueEntry) =>
    e.status === "dead"
      ? "死信"
      : e.status === "failed"
        ? "待核对"
        : e.status === "sending"
          ? "发送中"
          : e.status === "paused"
        ? "已暂停"
        : e.status === "queued"
          ? "排队中"
          : isRunning(e)
            ? "在跑，等回复"
            : e.status === "cancelled"
              ? "已取消"
              : "已投递";
  const btn =
    "q-op flex min-h-[48px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50";
  const entryRow = (e: QueueEntry, qi = 0) => (
    <li key={e.id} className={`q-row q-st-${e.status} py-2.5`} style={{ animationDelay: `${Math.min(qi, 8) * 45}ms` }}>
      <p className="flex flex-wrap items-baseline gap-x-2 text-[14px] leading-6">
        <span className="shrink-0 font-semibold text-[var(--text)]">{e.from} → {e.to}</span>
        <span
          className={`q-badge shrink-0 rounded-full px-2 py-0.5 text-[12px] font-semibold ${
            e.status === "failed" || e.status === "dead"
              ? "bg-[var(--accent-soft)] text-[var(--red)]"
              : e.status === "paused"
                ? "bg-[var(--surface-alt)] text-[var(--amber)]"
                : "bg-[var(--surface-alt)] text-[var(--dim)]"
          }`}
        >
          {statusWord(e)}
          {e.priority > 0 && (e.status === "queued" || e.status === "paused") ? " · 已插队" : ""}
        </span>
        <span className="shrink-0 tabular-nums text-[12px] text-[var(--faint)]">
          {listTimeLabel(e.createdAt)}{e.attempts > 0 ? ` · 第 ${e.attempts}/${e.maxAttempts} 次` : ""}
        </span>
      </p>
      <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{plainQueueStory(e).cause}。{plainQueueStory(e).progress}。</p>
      {e.error && (e.status === "failed" || e.status === "dead") && (
        <details className="mt-0.5">
          <summary className="flex min-h-[32px] cursor-pointer items-center text-[13px] text-[var(--dim)]">看技术原文</summary>
          <p className="text-[13px] leading-5 text-[var(--dim)]">{e.error}</p>
        </details>
      )}
      <div className="q-flow" style={{display:"flex",gap:4,alignItems:"center",marginTop:8}} aria-label={`投递状态：${statusWord(e)}`}>
        {(["提交","排队","投递","结果"] as const).map((stage,i)=>{const step=e.status==="queued"||e.status==="paused"?1:e.status==="sending"?2:3; return <span key={stage} className={`q-stage${i===step?" q-stage-now":""}${i<step?" q-stage-done":""}`} style={{flex:1,minWidth:0,display:"grid",gap:4,textAlign:"center",fontSize:11,color:i===step?"var(--text)":"var(--dim)"}}><span className="q-seg" style={{height:4,borderRadius:2,background:i<=step?(e.status==="failed"||e.status==="dead"?"var(--amber)":"var(--accent)"):"var(--border)",animationDelay:`${i*90}ms`}}/>{stage}</span>})}
      </div>
      {(["queued","paused","failed","dead"].includes(e.status))&&<button type="button" aria-label={`管理给${e.to}的消息`} onClick={()=>setQueueMenu(e.id)} className="q-more mt-2 inline-flex min-h-[44px] items-center text-[14px] text-[var(--accent)]">更多操作 ···</button>}
      {queueMenu===e.id&&<BottomSheet open title={`消息操作 · ${e.to}`} onClose={()=>setQueueMenu("")}><p className="text-sm text-[var(--dim)]">{statusWord(e)}</p>      <div className="mt-2 flex flex-wrap gap-2">
        {(e.status === "failed" || e.status === "dead") && (
          <>
            <button type="button" aria-label={`确认给${e.to}的消息已送到`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "confirmDelivered" })} className={btn}>
              已送到
            </button>
            <button type="button" aria-label={`重新发送给${e.to}的消息`} disabled={retry.isPending}
              onClick={() => retry.mutate(e.id)} className={btn}>
              {e.status === "dead" ? "死信重投" : "重新发送"}
            </button>
            <button type="button" aria-label={`丢弃给${e.to}的待核对消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "cancel" })} className={btn}>
              丢弃
            </button>
          </>
        )}
        {e.status === "queued" && (
          <>
            <button type="button" aria-label={`暂停给${e.to}的排队消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "pause" })} className={btn}>暂停</button>
            <button type="button" aria-label={`给${e.to}的消息插队提前`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "bump" })} className={btn}>插队</button>
            <button type="button" aria-label={`取消给${e.to}的排队消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "cancel" })} className={btn}>取消</button>
          </>
        )}
        {e.status === "paused" && (
          <>
            <button type="button" aria-label={`继续给${e.to}的已暂停消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "resume" })} className={btn}>继续</button>
            <button type="button" aria-label={`给${e.to}的已暂停消息插队`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "bump" })} className={btn}>插队</button>
            <button type="button" aria-label={`取消给${e.to}的已暂停消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "cancel" })} className={btn}>取消</button>
          </>
        )}
      </div>{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}</BottomSheet>}

    </li>
  );
  return (
    <section aria-label="消息队列" className="q-board grp px-5 py-4">
      <p className="text-[17px] font-bold leading-6 text-[var(--text)]">派活消息送到没有</p>
      {queueQ.isPending ? (
        <p className="mt-1 text-[14px] text-[var(--dim)]">读取队列中…</p>
      ) : queueQ.isError ? (
        <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">
          队列暂无数据。
        </p>
      ) : (
        <>
          <p className="q-counts mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[14px] leading-6 tabular-nums text-[var(--dim)]">
            <span>在跑 <b className="text-[var(--text)]">{data?.running ?? 0}</b></span>
            <span>排队中 <b className="text-[var(--text)]">{data?.queued ?? 0}</b></span>
            <span>发送中 <b className="text-[var(--text)]">{data?.sending ?? 0}</b></span>
            <span>已送到 <b className="text-[var(--text)]">{data?.delivered ?? 0}</b></span>
            <span>已暂停 <b className="text-[var(--text)]">{data?.paused ?? 0}</b></span>
            <span>
              统筹核对中 <b>{(data?.needsCheck ?? 0) + (data?.dead ?? 0)}</b>
            </span>
          </p>
          {notice && <p role="status" className="mt-1 text-[14px] font-medium text-[var(--text)]">{notice}</p>}
          {error && <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">{error}</p>}
          <ApprovedTabs label="消息队列分类" value={queueTab} onChange={v=>{setQueueTab(v);setQueueMenu("");historyList.reset();activeList.reset();errorList.reset();}} items={[{id:"active",label:`进行中 ${active.length}`},{id:"error",label:`异常 ${errorEntries.length}`},{id:"history",label:`历史 ${history.length}`}]} />
          {queueTab==="active" && (active.length===0?<p className="py-4 text-sm text-[var(--dim)]">没有在跑或排队的消息。</p>:<>{[...visibleLanes.entries()].map(([to,list],li)=><div key={to} className="q-lane mt-2 border-t border-[var(--border)] pt-2" style={{animationDelay:`${Math.min(li,6)*60}ms`}}><p className="flex items-center gap-2">{botByCn.get(to)&&<Avatar name={botByCn.get(to)!.name} running={botByCn.get(to)!.running} size={32}/>}<b>{to}</b><span className="text-sm text-[var(--dim)]">{lanes.get(to)?.length ?? list.length} 条</span></p><ul className="q-pane grp-divide">{list.map(entryRow)}</ul></div>)}<ListMoreFooter label="消息队列进行中" total={active.length} list={activeList} /></>)}
          {queueTab==="error"&&<><p className="py-2 text-sm text-[var(--dim)]">统筹负责核对未确认投递的消息。{errorEntries.length===0?"暂无异常。":"未确认前不当作成功。"}</p><ul className="q-pane grp-divide">{errorEntries.slice(0,errorList.limit).map(entryRow)}</ul><ListMoreFooter label="消息队列异常" total={errorEntries.length} list={errorList} /></>}
          {queueTab==="history"&&<>{history.length===0?<p className="py-4 text-sm text-[var(--dim)]">暂无历史消息。</p>:<><ul className="q-pane grp-divide">{history.slice(0,historyList.limit).map(entryRow)}</ul><ListMoreFooter label="消息队列历史" total={history.length} list={historyList} /></>}</>}

        </>
      )}
    </section>
  );
}

// 审批闭环卡：hook pending 卡可一键批（决策文件回写执行者），
// 归口默认统筹/频道负责人，我本人也能批，谁批留痕。原文不全
// （partial）绝不显批准；答不了的只给跳回命令，不拦截。
type ApprovalCard = ApiResponse<typeof api, "getApprovals">["cards"][number];
function ApprovalCards({ snap, chiefCn: chiefKey }: { snap: Snapshot; chiefCn: string }) {
  const { displayName } = usePrefsCtx();
  const chiefCn = displayName(chiefKey);
  const queryClient = useQueryClient();
  const { hidden: decidedHidden, decide: decideCard } = useDecisionsCtx();
  const [approverMode, setApproverMode] = useState<"me" | "lead">("me");
  const [error, setError] = useState(""); const [category,setCategory]=useState("all"); const [pending,setPending]=useState<Parameters<typeof api.decideApproval>[0]|null>(null);
  const [notice, setNotice] = useState("");
  const [answers, setAnswers] = useState<Record<string, Record<string, { selected: string[]; custom: string }>>>({});
  // 后果预览：碰到/聚焦处置按钮先展开「点了会怎样」，点选流程不变。
  const [preview, setPreview] = useState<Record<string, string>>({});
  const showPreview = (id: string, text: string) => setPreview((cur) => ({ ...cur, [id]: text }));
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const approvalsQ = useQuery({
    queryKey: ["approvals"],
    queryFn: () => api.getApprovals({}),
    refetchInterval: 10000,
    refetchIntervalInBackground: false,
  });
  const roomsQ = useQuery({
    queryKey: ["rooms"],
    queryFn: () => api.getRooms({}),
    refetchInterval: 20000,
    refetchIntervalInBackground: false,
  });
  const leads = (roomsQ.data?.rooms ?? [])
    .filter((r) => r.kind !== "single" && r.leadCn && r.leadCn !== chiefCn)
    .map((r) => ({ room: r.title, leadCn: r.leadCn }));
  const leadCn = leads[0]?.leadCn ?? chiefCn;
  const approver = approverMode === "me" ? "我" : leadCn;
  const decide = useMutation({
    mutationFn: (args: Parameters<typeof api.decideApproval>[0]) => api.decideApproval(args),
    onSuccess: (_r, args) => {
      setError("");
      setNotice(
        `已${args.kind === "allow" || args.kind === "approve_plan" ? "批准" : args.kind === "deny" ? "拒绝" : args.kind === "answer" ? "答题" : "退回继续规划"}（${args.approver}），结果已回写执行者。`,
      );
      queryClient.invalidateQueries({ queryKey: ["approvals"] });
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["decisions"] });
    },
    onError: (e) => {
      setNotice("");
      setError(`没批成：${e instanceof Error ? e.message : "服务异常"}。请重试。`);
    },
  });
  const hookCards = approvalsQ.data?.cards ?? [];
  const hookKeys = new Set(hookCards.map((c) => `${c.agent}|${c.summary}`));
  const sessionCards = snap.sessionsLive.waitingForYou.filter((w, i, arr) => {
    if (decidedHidden.has(`approval:${w.id}`)) return false;
    if (hookKeys.has(`${w.agent}|${w.text}`)) return false;
    // 同一个人同一件事只留一张, 不重复上屏
    return arr.findIndex((x) => x.agent === w.agent && x.text === w.text) === i;
  });
  const history = approvalsQ.data?.history ?? [];
  const kindWord = (k: string) =>
    k === "question" ? "提问" : k === "plan" ? "计划审批" : "权限审批";
  const primaryBtn =
    "approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50";
  const plainBtn =
    "approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50";
  const cardShell = (key: string, head: ReactNode, body: ReactNode) => (
    <li key={key} className="approve-card py-3">
      {head}
      {body}
    </li>
  );
  const renderHookCard = (c: ApprovalCard) => {
    const myAnswers = answers[c.id] ?? {};
    const reason = reasons[c.id] ?? "";
    const setAnswer = (q: string, patch: Partial<{ selected: string[]; custom: string }>) =>
      setAnswers((cur) => ({
        ...cur,
        [c.id]: {
          ...(cur[c.id] ?? {}),
          [q]: { selected: [], custom: "", ...(cur[c.id]?.[q] ?? {}), ...patch },
        },
      }));
    return cardShell(
      c.id,
      <p className="flex flex-wrap items-baseline gap-x-2 text-[15px] leading-6">
        <span className="shrink-0 font-semibold text-[var(--text)]">{sessionAgentLabel(c.agent)}</span>
        <span className="shrink-0 rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--accent)]">
          {kindWord(c.kind)}
        </span>
        <span className="text-[13px] text-[var(--dim)]">归口：{leadCn}（统筹/负责人）· 你也能批</span>
        {c.createdAtMs > 0 && (
          <span className="shrink-0 tabular-nums text-[12px] text-[var(--faint)]">
            {listTimeLabel(new Date(c.createdAtMs).toISOString())}
          </span>
        )}
      </p>,
      <>
        {(() => {
          const plain = plainApproval({ agent: sessionAgentLabel(c.agent), kind: c.kind, toolName: c.toolName, text: c.summary, leadCn });
          return (
            <>
              <p className="mt-1 text-[16px] font-semibold leading-6 text-[var(--text)]">{plain.title}</p>
              <p className="mt-0.5 text-[15px] leading-6 text-[var(--text)]">{plain.what}</p>
              <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{plain.why}</p>
            </>
          );
        })()}
        {c.detail && (
          <pre className="mt-1.5 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-[13px] leading-5 text-[var(--text)]">
            {c.detail}
          </pre>
        )}
        {c.cwd && <p className="mt-1 break-all text-[13px] leading-5 text-[var(--dim)]">目录：{c.cwd}</p>}
        {c.plan && (
          <div className="mt-1.5 max-h-56 overflow-auto rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5">
            <MarkdownText text={c.plan} />
          </div>
        )}
        {c.partial && (
          <p role="alert" className="mt-1.5 text-[14px] font-medium leading-6 text-[var(--red)]">
            这张卡原文不全，不能批准。只能拒绝，或跳回原会话看全文。
          </p>
        )}
        {c.kind === "question" && c.questions.map((q) => (
          <div key={q.question} className="mt-2.5">
            <p className="text-[15px] font-medium leading-6 text-[var(--text)]">{q.question}</p>
            <div className="mt-1.5 flex flex-wrap gap-2">
              {q.options.map((o) => {
                const on = (myAnswers[q.question]?.selected ?? []).includes(o);
                return (
                  <button
                    key={o}
                    type="button"
                    aria-pressed={on}
                    aria-label={`选「${o}」回答：${q.question}`}
                    onClick={() =>
                      setAnswer(q.question, {
                        selected: on
                          ? (myAnswers[q.question]?.selected ?? []).filter((x) => x !== o)
                          : [...(myAnswers[q.question]?.selected ?? []), o],
                      })
                    }
                    className={`approve-chip flex min-h-[48px] items-center rounded-full px-4 py-2 text-[14px] font-semibold ${
                      on ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
                    }`}
                  >
                    {o}
                  </button>
                );
              })}
            </div>
            <input
              type="text"
              aria-label={`补充回答：${q.question}`}
              placeholder="补充一句（可选）"
              value={myAnswers[q.question]?.custom ?? ""}
              onChange={(e) => setAnswer(q.question, { custom: e.target.value })}
              className="mt-2 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
            />
          </div>
        ))}
        {(c.kind !== "question" || c.partial) && (
          <input
            {...FIELDS.decideApproval.message}
            type="text"
            aria-label="拒绝或退回的理由（可选）"
            placeholder="拒绝/退回理由（可选，会带给执行者）"
            value={reason}
            onChange={(e) => setReasons((cur) => ({ ...cur, [c.id]: e.target.value }))}
            className="mt-2.5 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
        )}
        <div className="mt-2.5 flex flex-wrap gap-2">
          {c.kind === "permission" && !c.partial && (
            <button type="button" aria-label={`批准${sessionAgentLabel(c.agent)}的权限申请`} disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后立刻放行，他接着干。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后立刻放行，他接着干。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后立刻放行，他接着干。")}
              onClick={() => setPending({ cardId: c.id, kind: "allow", approver, message: "", answers: {}, partial: c.partial })}
              className={primaryBtn}>批准</button>
          )}
          {c.kind === "plan" && !c.partial && (
            <button type="button" aria-label="批准这个计划" disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后他按这个计划开工。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后他按这个计划开工。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后他按这个计划开工。")}
              onClick={() => setPending({ cardId: c.id, kind: "approve_plan", approver, message: "", answers: {}, partial: c.partial })}
              className={primaryBtn}>批准计划</button>
          )}
          {c.kind === "question" && !c.partial && (
            <button type="button" aria-label="提交答案" disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后答案回写给他，他按答案接着干。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后答案回写给他，他按答案接着干。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后答案回写给他，他按答案接着干。")}
              onClick={() => {
                const filled = Object.fromEntries(
                  c.questions.map((q) => [q.question, myAnswers[q.question] ?? { selected: [], custom: "" }]),
                );
                if (c.questions.some((q) => {
                  const a = filled[q.question];
                  return !a || (a.selected.length === 0 && !a.custom.trim());
                })) {
                  setError("每道题先选一个或补一句，再提交。");
                  return;
                }
                setPending({ cardId: c.id, kind: "answer", approver, message: "", answers: filled, partial: c.partial });
              }}
              className={primaryBtn}>提交答案</button>
          )}
          {c.kind === "plan" ? (
            <button type="button" aria-label="退回继续规划" disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后计划退回，他改完再交。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后计划退回，他改完再交。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后计划退回，他改完再交。")}
              onClick={() => setPending({ cardId: c.id, kind: "keep_planning", approver, message: reason, answers: {}, partial: c.partial })}
              className={plainBtn}>继续规划</button>
          ) : (
            <button type="button" aria-label={`拒绝${sessionAgentLabel(c.agent)}的申请`} disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后不放行，他换办法或等指示。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后不放行，他换办法或等指示。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后不放行，他换办法或等指示。")}
              onClick={() => setPending({ cardId: c.id, kind: "deny", approver, message: reason, answers: {}, partial: c.partial })}
              className={plainBtn}>拒绝</button>
          )}
        </div>
        <div className={`approve-consequence ${preview[c.id] ? "open" : ""}`} aria-live="polite">
          <div className="approve-consequence-inner">
            <p className="text-[13px] leading-5 text-[var(--dim)]">{preview[c.id] ?? ""}</p>
          </div>
        </div>
      </>,
    );
  };
  const total = hookCards.length + sessionCards.length; const matches=(k:string)=>category==="all"||category===k;
  // 顶部卡限量（加速前端25）：筛选后 hook+session 合并口径限量，
  // 标题/分类「全部」仍全量；切分类复位展开态防计数错位（免费池意见亲核采）。
  const hookShownAll = hookCards.filter(c=>matches(c.kind));
  const sessionShownAll = sessionCards.filter(w=>matches(w.kind));
  const filteredTotal = hookShownAll.length + sessionShownAll.length;
  const list = useListLimit(filteredTotal, TOP_CARD_INITIAL);
  const historyList = useListLimit(history.length, TOP_CARD_INITIAL);
  useEffect(() => { list.reset(); }, [category]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <section aria-label="审批与提问" className="grp px-5 py-4">
      <p className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-[17px] font-bold leading-6 text-[var(--text)]">
          {total > 0 ? `${total} 件等批准/回答` : "没有等批准的"}
        </span>
        <span className="text-[13px] text-[var(--dim)]">
          你点一个选项就行 · 也可以交给{leadCn}定
        </span>
      </p>
      {leads.length > 0 && (
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          频道负责人：{leads.map((l) => `${l.room} ${l.leadCn}`).join(" · ")}
        </p>
      )}
      {approvalsQ.data?.hookInstalled === false && (
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          有些申请在这里还批不了, 卡上会写清交给谁, 不用你去别处找。
        </p>
      )}
      {total > 0 && (
        <div className="mt-2 flex gap-2" role="group" aria-label="谁来批">
          {([["me", "我自己批"], ["lead", `${leadCn}批`]] as const).map(([mode, label]) => (
            <button
              key={mode}
              type="button"
              aria-pressed={approverMode === mode}
              aria-label={`以${label}的名义处置`}
              onClick={() => setApproverMode(mode)}
              className={`approve-chip flex min-h-[48px] flex-1 items-center justify-center rounded-full px-4 py-2 text-[14px] font-semibold ${
                approverMode === mode ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      )}
      {notice && <p role="status" className="mt-2 text-[14px] font-medium text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="mt-2 text-[14px] text-[var(--red)]">{error}</p>}
      {approvalsQ.data?.error && (
        <p className="mt-1 text-[13px] leading-5 text-[var(--amber)]">{approvalsQ.data.error}</p>
      )}
      <ApprovedTabs label="审批分类" value={category} onChange={setCategory} items={[{id:"all",label:`全部 ${total}`},...[["permission","权限"],["plan","计划"],["question","提问"],["history","历史"]].map(([id,label])=>({id,label}))]}/>
      {category==="history"?null:total === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          现在没有会话等你批准或回答。有人申请权限、提问或交计划，这里会出现卡，你或{leadCn}都能批；超时没人批就交回原客户端，不擅自放行。
        </p>
      ) : (
        <ul className="grp-divide mt-1 border-t border-[var(--border)]">
          {hookShownAll.slice(0, list.limit).map(renderHookCard)}
          {sessionShownAll.slice(0, Math.max(0, list.limit - hookShownAll.length)).map((w, i) => {
            const plain = plainApproval({
              agent: sessionAgentLabel(w.agent),
              kind: w.kind,
              text: `${w.title} ${w.text}`,
              leadCn,
            });
            return cardShell(
              w.id || `session-${i}`,
              <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
                {plain.title}
              </p>,
              <>
                <p className="mt-1 text-[15px] leading-6 text-[var(--text)]">{plain.what}</p>
                <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{plain.why}</p>
                {w.questions.map((q) => (
                  <p key={q.question} className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
                    他问的是：{q.question}
                    {q.options.length > 0 ? `（备选：${q.options.join(" / ")}）` : ""}
                  </p>
                ))}
                <div className="mt-2.5 flex flex-col gap-2">
                  {plain.options.map((o, oi) => (
                    <button
                      key={o.label}
                      type="button"
                      aria-label={`${o.label}：${o.effect}`}
                      onClick={() =>
                        void decideCard({
                          key: `approval:${w.id}`,
                          title: plain.title,
                          option: o.label,
                          messageText: `审批处置：${plain.title}。我选「${o.label}」（${o.effect}）。请按这个处置并回写执行者；原文：${w.text || w.title}`,
                        }).catch((e: unknown) =>
                          setError(`没记上：${e instanceof Error ? e.message : "服务异常"}。卡还在。`),
                        )
                      }
                      className={`approve-opt flex min-h-[52px] flex-col items-start justify-center rounded-2xl px-4 py-2 text-left ${oi === 0 ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"}`}
                    >
                      <span className="text-[15px] font-semibold leading-5">{o.label}</span>
                      <span className={`approve-effect text-[13px] leading-5 ${oi === 0 ? "opacity-80" : "text-[var(--dim)]"}`}>{o.effect}</span>
                    </button>
                  ))}
                </div>
                <details className="approve-raw mt-2">
                  <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-medium text-[var(--dim)]">
                    看原文（不用看也能批）
                  </summary>
                  <div className="rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-[13px] leading-5 text-[var(--text)]">
                    {(w.text || w.title) && <p className="break-all">{w.text || w.title}</p>}
                    {w.plan && <MarkdownText text={w.plan} />}
                    {w.answerHow && <p className="mt-1 break-all text-[var(--dim)]">{w.answerHow}</p>}
                    {w.jumpCommand && <p className="mt-1 break-all text-[var(--dim)]">跳回原会话：{w.jumpCommand}{w.cwd ? `（目录 ${w.cwd}）` : ""}</p>}
                  </div>
                </details>
              </>,
            );
          })}
        </ul>
      )}
      {category!=="history"&&total > 0 && (
        <ListMoreFooter label="审批与提问" total={filteredTotal} list={list} />
      )}
      {(category==="history"||category==="all")&&history.length > 0 && (
        <div className="mt-2 border-t border-[var(--border)] pt-2">
          <p className="text-[14px] font-semibold text-[var(--text)]">最近批过的</p>
          <ul className="mt-1 space-y-1">
            {history.slice(0, historyList.limit).map((h) => (
              <li key={h.id} className="flex flex-wrap gap-x-2 text-[13px] leading-5 text-[var(--dim)]">
                <span className="font-medium text-[var(--text)]">{sessionAgentLabel(h.agent)}</span>
                <span className="min-w-0 flex-1">{h.summary || kindWord(h.kind)}</span>
                <span>
                  {h.decisionKind === "allow" || h.decisionKind === "approve_plan"
                    ? "已批准"
                    : h.decisionKind === "deny"
                      ? "已拒绝"
                      : h.decisionKind === "answer"
                        ? "已答题"
                        : h.decisionKind === "keep_planning"
                          ? "退回规划"
                          : h.decisionKind
                            ? h.decisionKind
                            : "超时交回原客户端"}
                  {h.approver ? ` · ${h.approver}批` : ""}
                  {h.settledAtMs > 0 ? ` · ${listTimeLabel(new Date(h.settledAtMs).toISOString())}` : ""}
                </span>
              </li>
            ))}
          </ul>
          <ListMoreFooter label="最近批过的" total={history.length} list={historyList} />
        </div>
      )}
      <BottomSheet open={!!pending} title="核对审批决定" onClose={()=>{if(!decide.isPending)setPending(null)}}>{pending&&<div className="space-y-3"><DetailLine label="审批人" value={pending.approver}/><DetailLine label="操作" value={pending.kind}/><p className="whitespace-pre-wrap break-words">{hookCards.find(c=>c.id===pending.cardId)?.summary||"原申请已变化"}</p>{hookCards.find(c=>c.id===pending.cardId)?.detail&&<pre className="whitespace-pre-wrap break-all text-sm">{hookCards.find(c=>c.id===pending.cardId)?.detail}</pre>}{hookCards.find(c=>c.id===pending.cardId)?.plan&&<MarkdownText text={hookCards.find(c=>c.id===pending.cardId)!.plan}/>} {pending.message&&<p>{pending.message}</p>}{Object.entries<{selected:string[];custom:string}>(pending.answers||{}).map(([q,v])=><div key={q}><p>{q}</p><p className="text-sm">{v.selected.join("、")} {v.custom}</p></div>)}<button type="button" className={primaryBtn} disabled={decide.isPending||!hookCards.some(c=>c.id===pending.cardId&&(!c.partial||!["allow","approve_plan","answer"].includes(pending.kind)))} onClick={()=>{const args=pending;setPending(null);decide.mutate(args)}}>确认审批</button></div>}</BottomSheet>
    </section>
  );
}


// 队员档案页：真头像原样，状态/集群/等级分数勋章，职责与常驻指令
// 可编辑落盘，模型/思考/备用/线路/技能/记忆改了即改派活口径
// （服务端把档案写进派活指令；备用模型先登记不自动切）。
// 用户批准的十项呈现替换：复用原有页面、图标、业务接口和主题。
function ApprovedTabs({ label, items, value, onChange }: {label:string; items:{id:string;label:string}[];value:string;onChange:(id:string)=>void}) {
  return <div role="group" aria-label={label} style={{display:"flex", overflowX:"auto", gap:12, borderBottom:"1px solid var(--border)", background:"var(--surface)", padding:"0 8px"}}>{items.map(item=><button key={item.id} type="button" aria-label={`${label}：${item.label}`} aria-pressed={value===item.id} onClick={()=>onChange(item.id)} style={{flex:"1 0 auto",minHeight:48,minWidth:48,padding:"8px 4px",whiteSpace:"nowrap",fontSize:14,fontWeight:value===item.id?600:400,color:value===item.id?"var(--text)":"var(--dim)",borderBottom:`2px solid ${value===item.id?"var(--accent)":"transparent"}`}}>{item.label}</button>)}</div>;
}
function SharedApprovedView({label,initial,items}:{label:string;initial:string;items:{id:string;label:string;content:ReactNode}[]}){const [active,setActive]=useState(initial);return <div className="space-y-3"><ApprovedTabs label={label} value={active} onChange={setActive} items={items}/>{items.find(i=>i.id===active)?.content}</div>;}
function ApprovedDetail({ title, value, children }: {title:string;value?:string;children:ReactNode}) {
  const [open,setOpen]=useState(false);
  return <><HomePageRow title={title} value={value} onClick={()=>setOpen(true)}/>{open&&<HomeSubpage title={title} onClose={()=>setOpen(false)}>{children}</HomeSubpage>}</>;
}

// 费用真账逐条 + 记账入口（费用页按人区内）：逐条加总与汇总一致，
// 订阅/免费记额度消耗不硬折钱，分不清归属进 unknown 不摊派。
// ---------- reference pages: 更多网格 / 设置分组 / 站点列表 ----------
// Bottom big capsule search shared by the three pages （照截图）.
function BottomSearch({
  value,
  onChange,
  placeholder,
  label,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
  label: string;
}) {
  return (
    <div className="sticky bottom-3 z-10 mt-6">
      <div className="wx-bottom-search flex min-h-[48px] items-center gap-2 border border-[var(--border)] bg-[var(--surface)] py-1 pl-3 pr-1">
        <span className="shrink-0 text-[var(--text)]">
          <Icon d={ICON.search} size={22} />
        </span>
        <input
          type="text"
          inputMode="search"
          aria-label={label}
          placeholder={placeholder}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="min-w-0 flex-1 bg-transparent text-[16px] text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        {value ? (
          <button
            type="button"
            aria-label="清空搜索"
            onClick={() => onChange("")}
            className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--surface-alt)]"
          >
            <Icon d={ICON.x} size={18} />
          </button>
        ) : null}
      </div>
    </div>
  );
}

type MoreItem = {
  label: string;
  meta: string;
  icon: string;
  color: string;
  run: () => void;
  isGroup?: boolean;
};

// Retain the existing two-column grid. Group entries navigate, never expand in place.
// 2026-12-18 增补（只增加）：顶部搜索过滤 + 最近用过快捷行，卡片与网格原样。
const MORE_RECENT_KEY = "more-recent-v1";
function MorePage({ items }: { items: MoreItem[] }) {
  const [query, setQuery] = useState("");
  const [recent, setRecent] = useState<string[]>(() => {
    try {
      const raw = JSON.parse(localStorage.getItem(MORE_RECENT_KEY) ?? "[]");
      return Array.isArray(raw) ? raw.filter((x) => typeof x === "string") : [];
    } catch { return []; }
  });
  const runItem = (item: MoreItem) => {
    setRecent((prev) => {
      const next = [item.label, ...prev.filter((l) => l !== item.label)].slice(0, 6);
      try { localStorage.setItem(MORE_RECENT_KEY, JSON.stringify(next)); } catch { /* 存不下不挡打开 */ }
      return next;
    });
    item.run();
  };
  const q = query.trim().toLowerCase();
  const shown = q ? items.filter((it) => `${it.label} ${it.meta}`.toLowerCase().includes(q)) : items;
  const recentItems = q ? [] : recent.flatMap((l) => items.filter((it) => it.label === l));
  return <div>
    <div className="more-tools">
      <span aria-hidden="true" className="more-tools-ico"><Icon d={ICON.search} size={20} /></span>
      <input type="search" inputMode="search" aria-label="搜索功能" placeholder="搜索功能"
        value={query} onChange={(e) => setQuery(e.target.value)} className="more-search-input" />
      {query && <button type="button" aria-label="清空搜索" onClick={() => setQuery("")} className="more-search-clear">
        <Icon d={ICON.x} size={18} /></button>}
    </div>
    {recentItems.length > 0 && (
      <div className="more-recent" aria-label="最近用过">
        <span className="more-recent-label">最近用过</span>
        <span className="chips-scroll more-recent-chips">
          {recentItems.map((item) => (
            <button key={item.label} type="button" aria-label={`打开${item.label}`}
              onClick={() => runItem(item)} className="more-chip">
              <Icon d={item.icon} size={16} />{item.label}
            </button>
          ))}
        </span>
      </div>
    )}
    {q && <p role="status" className="more-result-count">找到 {shown.length} 个功能</p>}
    {shown.length === 0 ? (
      <div className="more-empty">
        <p>没有这个功能，换个词试试。</p>
        <button type="button" onClick={() => setQuery("")} className="more-empty-clear">清除搜索</button>
      </div>
    ) : <div className="more-grid">{shown.map((item, i) => (
    <button key={item.label} type="button" aria-label={`打开${item.label}`} onClick={() => runItem(item)}
      style={{ "--lc-i": i } as React.CSSProperties} className="more-card">
      <span className="more-card-top">
        <span aria-hidden="true" className="more-card-ico"><Icon d={item.icon} size={26} /></span>
        {item.isGroup && <span aria-hidden="true" className="more-card-chev">›</span>}
      </span>
      <span className="more-card-text">
        <span className="more-card-label">{item.label}</span>
        {item.meta && <span className="more-card-meta">{item.meta.split(/(\d[\d,.]*)/g).map((part, k) => /^\d/.test(part) ? <span key={k} className="more-card-num">{part}</span> : part)}</span>}
      </span>
    </button>
  ))}</div>}
  </div>;
}


// 性能（加速前端22）：任务页原手机/桌面两棵树同时挂载、CSS 藏一棵，
// 390px 下隐藏的桌面树仍渲染全部 418 张卡+处置区+任务树（约 1750 个
// 隐藏按钮），每次重渲染全量重算。按 md 断点（768px，与 Tailwind md
// 一致）只挂载当前一棵，窗口跨断点时切换；UI 呈现不变。
function useMdUp(): boolean {
  const [mdUp, setMdUp] = useState(
    () => typeof window !== "undefined" && window.matchMedia("(min-width: 768px)").matches,
  );
  useEffect(() => {
    const mq = window.matchMedia("(min-width: 768px)");
    const onChange = () => setMdUp(mq.matches);
    onChange();
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);
  return mdUp;
}

export function App() {
  const mdUp = useMdUp();
  const routeOwner = useId();
  const queryClient = useQueryClient();
  const [auto, setAuto] = useState(true);
  const [notice, setNotice] = useState("");
  const [view, setView] = useState<View>(() =>
    typeof window !== "undefined" &&
    window.matchMedia("(max-width: 767px)").matches
      ? { kind: "chat" }
      : { kind: "tasks" },
  );
  const viewRef = useRef(view);
  viewRef.current = view;
  const routeIdRef = useRef(0);
  const nextRouteIdRef = useRef(1);
  const routeViewsRef = useRef(new Map<number, View>());
  const routeStackRef = useRef<number[]>([0]);
  const pendingRouteRef = useRef<{
    id: number;
    fromId: number;
    view: View;
    routeState: Record<string, unknown>;
    remainingHomeSubpages: number;
  } | null>(null);
  const profileOrigin = useRef<View>({ kind: "agents" });
  const roomOrigins = useRef<Map<string,View>>(new Map());
  const detailOrigins = useRef<Map<string, View>>(new Map());
  const [mobileOpen, setMobileOpen] = useState(true);
  // Side big-type menu （照截图） + the three reference pages' local state.
  const [menuOpen, setMenuOpen] = useState(false);
  const [settingsQuery, setSettingsQuery] = useState("");
  const [sitesQuery, setSitesQuery] = useState("");
  const [sitesTab, setSitesTab] = useState<"mine" | "shared">("mine");
  const [sitesOpen, setSitesOpen] = useState("");
  const [sideSearch, setSideSearch] = useState("");
  const [onlyRunning, setOnlyRunning] = useState(false);
  // Sidebar clusters fold by default too: one row per cluster
  // （群名 + 人数）, member list only when tapped open (or editing).
  const [sideOpen, setSideOpen] = useState<Set<string>>(new Set());
  const [composer, setComposer] = useState("");
  const [templateRoom, setTemplateRoom] = useState<RoomRef | null>(null);
  const [pendingDraft, setPendingDraft] = useState<{
    roomId: string;
    text: string;
    nonce: number;
  } | null>(null);
  const [highlight, setHighlight] = useState<{ roomId: string; messageId: string } | null>(null);
  const [searchText, setSearchText] = useState("");
  const [kindFilter, setKindFilter] = useState("");
  const [groupMeta, setGroupMeta] = useState<{
    kinds: { name: string; count: number }[];
    total: number;
    source: string;
  }>({ kinds: [], total: 0, source: "" });
  const now = useNow(1000);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  // Chat scroll state: away from the newest message shows 回到底部；
  // a message landing while reading above turns it into 有新消息.
  const [awayFromBottom, setAwayFromBottom] = useState(false);
  const [newBelow, setNewBelow] = useState(false);
  const latestSeenRef = useRef("");
  const scrollPosRef = useRef<Map<string, number>>(new Map());
  const touchRef = useRef<{ x: number; y: number } | null>(null);
  const onMainScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    scrollPosRef.current.set(viewKeyRef.current, el.scrollTop);
    const away =
      el.scrollHeight - el.scrollTop - el.clientHeight > 320;
    setAwayFromBottom(away);
    if (!away) setNewBelow(false);
  };
  const scrollToBottom = () => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({
      top: el.scrollHeight,
      behavior: prefersReducedMotion() ? "auto" : "smooth",
    });
    setNewBelow(false);
  };
  const sideScrollRef = useRef<HTMLDivElement | null>(null);
  // Each page starts at its top on the phone; conversation pages keep
  // their own stick-to-bottom behaviour instead.
  const viewKey = routeViewKey(view);
  const viewKeyRef = useRef(viewKey);
  viewKeyRef.current = viewKey;
  useEffect(() => {
    if (["room", "bot", "group"].includes(view.kind)) return;
    // 返回主页面恢复上次位置，不每次回顶部重找（参考图 P1）
    scrollRef.current?.scrollTo({ top: scrollPosRef.current.get(viewKey) ?? 0 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewKey]);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  useEffect(() => {
    if (!composer && composerRef.current) composerRef.current.style.height = "auto";
  }, [composer]);

  // 实时态：SSE 推送为主（服务端 waitLiveEvents 持宿主 sse_server.py
  // 的 EventSource，sessions/quota/health/context 一变就推，页面收到
  // 立即刷 live/队列）；SSE 没接上时明标 fallback、20 秒轮询兜底，
  // 巡检（watchdog sse 线）负责拉起。切后台暂停，回前台立即刷。
  const [pushMode, setPushMode] = useState<"live" | "fallback" | "off">("fallback");
  useEffect(() => {
    if (!auto) { setPushMode("off"); return; }
    let cancelled = false;
    let seq = 0;
    const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
    void (async () => {
      while (!cancelled) {
        if (typeof document !== "undefined" && document.hidden) { await sleep(2000); continue; }
        try {
          const r = await api.waitLiveEvents({ sinceSeq: seq, waitMs: seq === 0 ? 0 : 20000 });
          if (cancelled) return;
          if (!r.ok) { setPushMode("fallback"); await sleep(5000); continue; }
          setPushMode("live");
          seq = Math.max(seq, r.latestSeq);
          if (r.resync || r.events.length > 0) {
            queryClient.invalidateQueries({ queryKey: ["live"] });
            queryClient.invalidateQueries({ queryKey: ["queue"] });
            queryClient.invalidateQueries({ queryKey: ["queue-board"] });
          }
        } catch {
          if (cancelled) return;
          setPushMode("fallback");
          await sleep(5000);
        }
      }
    })();
    return () => { cancelled = true; };
  }, [auto, queryClient]);
  const [pull, setPull] = useState<PullState>(PULL_IDLE);
  const dataMsRef = useRef<number | null>(null);
  const live = useQuery({
    queryKey: ["live"],
    // 后台轮询也设上限：请求挂住 15 秒就报错进状态机，不无限等；
    // react-query 保留上一份真数据，横条继续如实标年龄。
    queryFn: () =>
      withPullTimeout(
        api.getLiveState({}),
        PULL_DISPATCH_TIMEOUT_MS,
        "读取超时：15 秒还没回来，可能是网络慢或服务忙。",
      ),
    retry: false,
    // 推送通时只留 60 秒安全网；没通才 20 秒轮询兜底。
    refetchInterval: auto ? (pushMode === "live" ? 60000 : 20000) : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
  const routesQ = useQuery({
    queryKey: ["routes"],
    queryFn: () => api.getRoutes({}),
    // 名册变化远慢于消息：60 秒一轮，减轻整份 routes 解析的卡顿。
    refetchInterval: auto ? 60000 : false,
    refetchIntervalInBackground: false,
  });
  // 实时搜查：后端 realtime_search.py 读 realtime_watch 账本后写快照；
  // 30 秒一轮与搜查器自身节奏相当，读不到时 api 层回空状态。
  const realtimeQ = useQuery({
    queryKey: ["realtime-search"],
    queryFn: () => api.getRealtimeSearch({}),
    refetchInterval: auto ? 30000 : false,
    refetchIntervalInBackground: false,
  });
  const realtime = (realtimeQ.data ?? null) as RealtimeData | null;
  const sanshengQ = useQuery({
    queryKey: ["sansheng"],
    queryFn: () => api.getSansheng({}),
    refetchInterval: auto ? 30000 : false,
    refetchIntervalInBackground: false,
  });
  const sansheng = (sanshengQ.data ?? null) as SanshengData | null;
  const dashboardQ = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api.getDashboard({}),
    refetchInterval: auto ? 60000 : false,
    refetchIntervalInBackground: false,
  });
  const dashboard = (dashboardQ.data ?? null) as DashboardData | null;
  const pullOnMutate = () =>
    setPull({
      phase: "dispatching",
      startedAt: Date.now(),
      baselineMs: dataMsRef.current,
      reason: "",
    });
  const pullOnSuccess = (r: { ok?: boolean; message?: string }) => {
    if (r && r.ok === false) {
      setPull((prev) => ({
        ...prev,
        phase: "failed",
        reason: r.message || "拉取没派出去。",
      }));
      return;
    }
    setPull((prev) =>
      prev.phase === "dispatching"
        ? { ...prev, phase: "waiting", reason: r?.message ?? "" }
        : prev,
    );
  };
  const pullOnError = (e: unknown) =>
    setPull((prev) => ({
      ...prev,
      phase: "failed",
      reason: e instanceof Error ? e.message : "拉取请求失败，网络或服务异常。",
    }));
  const refresh = useMutation({
    mutationFn: () =>
      withPullTimeout(
        api.refreshFromWorkspace({}),
        PULL_DISPATCH_TIMEOUT_MS,
        "派拉取超时：15 秒没回应，请求可能没派出去。",
      ),
    onMutate: pullOnMutate,
    onSuccess: (r) => {
      pullOnSuccess(r);
      setNotice(r.message);
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["messages"] });
      queryClient.invalidateQueries({ queryKey: ["routes"] });
      queryClient.invalidateQueries({ queryKey: ["agent-route"] });
    },
    onError: (e) => {
      pullOnError(e);
      setNotice("刷新没派出去，稍后再试。");
    },
  });
  // 数据过期时自动拉取（静默，不弹通知）；2 分钟内只触发一次，
  // 防重复派活。触发条件在下面 dataStale 的 effect 里。
  const autoRefresh = useMutation({
    mutationFn: () =>
      withPullTimeout(
        api.refreshFromWorkspace({}),
        PULL_DISPATCH_TIMEOUT_MS,
        "派拉取超时：15 秒没回应，请求可能没派出去。",
      ),
    onMutate: pullOnMutate,
    onSuccess: (r) => {
      pullOnSuccess(r);
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["routes"] });
    },
    onError: pullOnError,
  });
  const lastAutoRefreshRef = useRef(0);

  // ----- 传话： composer sends to the chief; search mode keeps filtering --
  const [composerMode, setComposerMode] = useState<"send" | "search">("send");
  const [quickOpen, setQuickOpen] = useState(false);
  // 输入区快捷面板/侧边大菜单条件渲染卸载时焦点掉 body（真渲染13 390
  // 实测）：关闭前焦点在面板/菜单内则还给各自触发钮。
  const quickBtnRef = useRef<HTMLButtonElement>(null);
  const quickPanelRef = useRef<HTMLDivElement>(null);
  const menuBtnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const closeMenu = () => {
    returnFocusIfInside(menuBtnRef.current, menuRef.current);
    setMenuOpen(false);
  };
  const [composerError, setComposerError] = useState("");
  const [noticeAction, setNoticeAction] = useState<{
    label: string;
    run: () => void;
  } | null>(null);
  const [botTabRequest, setBotTabRequest] = useState<{
    tab: "inbox" | "route" | "traffic";
    nonce: number;
  } | null>(null);
  const inboxQ = useQuery({
    queryKey: ["inbox"],
    queryFn: () => api.getInbox({ limit: 100 }),
    refetchInterval: auto ? 5000 : false,
    refetchIntervalInBackground: false,
  });
  const unreplied = inboxQ.data?.unreplied ?? 0;
  const roomsQ = useQuery({
    queryKey: ["rooms"],
    queryFn: () => api.getRooms({}),
    refetchInterval: auto ? 10000 : false,
    refetchIntervalInBackground: false,
  });
  // Cards she just decided: key -> chosen option. Keeps the card on
  // screen briefly （已定 + 撤销） before it joins the hidden decided set.
  // localDecided is the optimistic copy of decisions not yet confirmed
  // by a live fetch: it keeps the card hidden (and the count dropped)
  // even if the linger timer expires before the server list refreshes,
  // so a decided card can never flash back.
  const [justDecided, setJustDecided] = useState<Record<string, string>>({});
  const [localDecided, setLocalDecided] = useState<Record<string, DecisionEntry>>({});
  const justDecidedTimers = useRef<Record<string, ReturnType<typeof setTimeout>>>({});
  const sendMessage = useMutation({
    mutationFn: (args: Parameters<typeof api.sendMessage>[0]) => api.sendMessage(args),
    onMutate: async (args) => {
      await queryClient.cancelQueries({ queryKey: ["inbox"] });
      const nowIso = new Date().toISOString();
      queryClient.setQueryData<InboxData>(["inbox"], (old) => ({
        messages: [
          ...(old?.messages ?? []),
          {
            id: args.id,
            text: args.text,
            contextName: args.contextName ?? "",
            contextSeat: args.contextSeat ?? 0,
            contextFn: args.contextFn ?? "",
            contextModel: args.contextModel ?? "",
            contextEffort: args.contextEffort ?? "",
            contextLatest: args.contextLatest ?? "",
            status: "pending" as const,
            reply: "",
            error: "",
            createdAt: nowIso,
            updatedAt: nowIso,
            repliedAt: null,
          },
        ],
        unreplied: (old?.unreplied ?? 0) + 1,
      }));
    },
    onSuccess: (r) => {
      queryClient.setQueryData<InboxData>(["inbox"], (old) =>
        old
          ? {
              ...old,
              messages: old.messages.map((m) => (m.id === r.message.id ? r.message : m)),
            }
          : old,
      );
      if (r.message.status === "failed") {
        setNotice(r.message.error || "没能唤醒总指挥，稍后重发。");
        setNoticeAction(null);
      }
    },
    onError: (e, args) => {
      queryClient.setQueryData<InboxData>(["inbox"], (old) =>
        old
          ? { ...old, messages: old.messages.filter((m) => m.id !== args.id) }
          : old,
      );
      setComposer((cur) => (cur.trim() ? cur : args.text));
      setNotice(
        `没发出去：${e instanceof Error ? e.message : "网络或服务异常"}。原文已放回输入框。`,
      );
      setNoticeAction(null);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["inbox"] }),
  });
  const resendMessage = useMutation({
    mutationFn: (id: string) => api.resendMessage({ id }),
    onSuccess: () => {
      setNotice("已叫总指挥了，他回复会直接出现在这里。");
      setNoticeAction(null);
    },
    onError: (e) =>
      setNotice(`重发失败：${e instanceof Error ? e.message : "稍后再试。"}`),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["inbox"] }),
  });
  const resendingId = resendMessage.isPending
    ? (resendMessage.variables ?? "")
    : "";

  // ----- self-edit （自动编辑）: local prefs state, autosaved whole -----
  const [editMode, setEditMode] = useState(false);
  const [prefs, setPrefs] = useState<Prefs>(DEFAULT_PREFS);
  const [prefsLoaded, setPrefsLoaded] = useState(false);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [confirmReset, setConfirmReset] = useState(false);
  const prefsQ = useQuery({
    queryKey: ["prefs"],
    queryFn: () => api.getPrefs({}),
    staleTime: Infinity,
  });
  useEffect(() => {
    if (prefsQ.data && !prefsLoaded) {
      setPrefs(prefsQ.data.prefs);
      setPrefsLoaded(true);
    }
  }, [prefsQ.data, prefsLoaded]);
  // Text-only font scaling: theme.css keys text sizes off this
  // attribute. Icons/layout are never scaled, so nothing distorts.
  useEffect(() => {
    document.documentElement.dataset.fontscale = prefs.fontScale;
  }, [prefs.fontScale]);
  const savePrefs = useMutation({
    mutationFn: (p: Prefs) => api.savePrefs({ prefs: p }),
    onSuccess: () => setSaveState("saved"),
    onError: () => setSaveState("error"),
  });
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const updatePrefs = (next: Prefs) => {
    setPrefs(next);
    setSaveState("saving");
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => savePrefs.mutate(next), 500);
  };
  const botPref = (name: string): BotPref => prefs.bots[name] ?? EMPTY_BOT_PREF;
  const setBotPref = (name: string, patch: Partial<BotPref>) =>
    updatePrefs({
      ...prefs,
      bots: { ...prefs.bots, [name]: { ...botPref(name), ...patch } },
    });
  const noteOf = (name: string) => prefs.bots[name]?.note.trim() ?? "";
  const consoleTitle = prefs.title.trim() || "工程控制台";

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setMobileOpen(false);
        searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const snap = live.data?.snapshot ?? null;
  const source = live.data?.source ?? "none";
  // 三档真状态随时间老化：没新数据时人也会从在干变可能卡住/已停，
  // 所以按 30 秒粒度的时间重算，不等下一次轮询。
  const botNow = Math.floor(now / 30000) * 30000;
  const allBots = useMemo(
    () => (snap ? buildBots(snap, routesQ.data, botNow) : []),
    [snap, routesQ.data, botNow],
  );
  // 真人/活动拆分：bots 只装真人，总人数/在干/群行/下拉/档案全吃这一份；
  // 活动条目单独走 activityBots，只在名册/动态明标呈现，不计人数。
  const bots = useMemo(() => allBots.filter((b) => !b.activity), [allBots]);
  const activityBots = useMemo(() => allBots.filter((b) => b.activity), [allBots]);
  const chief = useMemo(
    () =>
      bots.find((b) => b.name === "总指挥") ??
      bots.find((b) => b.fn === "总控调度" && b.running) ??
      bots.find((b) => b.fn === "总控调度") ??
      null,
    [bots],
  );
  // Chinese display names for everyone she can see: roster in seat
  // order first, then anyone else named in records/tasks. Her own
  // rename (prefs) always wins. Internal keys never render.
  const cnNames = useMemo(() => {
    const keys: string[] = [...bots]
      .sort((a, b) => (a.seat || 9999) - (b.seat || 9999))
      .map((b) => b.name);
    for (const m of snap?.messages ?? []) keys.push(m.from, m.to);
    for (const t of snap?.tasks ?? []) keys.push(t.owner, t.reviewer);
    return assignCnNames(keys, chief?.name ?? "");
  }, [bots, snap, chief]);
  const displayName = (name: string) =>
    prefs.bots[name]?.displayName.trim() ||
    cnNames.get(name) ||
    fallbackCnName(name);
  const prefsCtx = useMemo<PrefsCtx>(
    () => ({ prefs, displayName, noteOf }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [prefs, cnNames],
  );
  const sameModel = useMemo(() => {
    const groups = new Map<string, Bot[]>();
    for (const b of bots) {
      const model = modelText(b.model);
      if (model === "模型未记录" || b.seat <= 0) continue;
      groups.set(model, [...(groups.get(model) ?? []), b]);
    }
    const out = new Map<string, { index: number; total: number }>();
    for (const list of groups.values()) {
      [...list]
        .sort((a, b) => a.seat - b.seat)
        .forEach((b, i) => out.set(b.name, { index: i + 1, total: list.length }));
    }
    return out;
  }, [bots]);

  const openBot = (name: string) => {
    openView({ kind: "bot", name });
  };
  const openView = (v: View, returning = false) => {
    if (scrollRef.current) scrollPosRef.current.set(viewKeyRef.current, scrollRef.current.scrollTop);
    if (!returning && v.kind !== view.kind && !["chat", "decision", "tasks", "agents", "more", "room", "profile"].includes(v.kind)) {
      detailOrigins.current.set(v.kind === "panel" ? `panel:${v.panel}` : v.kind, view);
    }
    if (routeViewKey(viewRef.current) !== routeViewKey(v)) {
      const currentId = routeIdRef.current;
      const stateObject = window.history.state && typeof window.history.state === "object"
        ? window.history.state as Record<string, unknown>
        : {};
      if (returning) {
        const currentIndex = routeStackRef.current.indexOf(currentId);
        const previousId = currentIndex > 0 ? routeStackRef.current[currentIndex - 1] : undefined;
        const previousView = previousId === undefined ? undefined : routeViewsRef.current.get(previousId);
        if (previousView && routeViewKey(previousView) === routeViewKey(v)) {
          window.history.back();
          setSearchText("");
          setComposerError("");
          setKindFilter("");
          setMobileOpen(true);
          return;
        }
        const id = nextRouteIdRef.current++;
        routeViewsRef.current.set(id, v);
        routeIdRef.current = id;
        if (currentIndex >= 0) {
          routeStackRef.current[currentIndex] = id;
          routeStackRef.current.splice(currentIndex + 1);
        } else routeStackRef.current = [id];
        window.history.replaceState({ ...stateObject, [ROUTE_OWNER_STATE_KEY]: routeOwner, [ROUTE_VIEW_STATE_KEY]: id }, "");
      } else {
        const id = nextRouteIdRef.current++;
        const routeState: Record<string, unknown> = { ...stateObject, [ROUTE_OWNER_STATE_KEY]: routeOwner, [ROUTE_VIEW_STATE_KEY]: id };
        const activeHomeSubpages = document.querySelectorAll("[data-home-subpage]").length;
        if (stateObject.consoleDetail !== undefined) {
          delete routeState.consoleDetail;
          if (activeHomeSubpages > 0) {
            pendingRouteRef.current = {
              id,
              fromId: currentId,
              view: v,
              routeState,
              remainingHomeSubpages: activeHomeSubpages,
            };
            window.history.back();
            return;
          }
          // Forward can revisit a closed HomeSubpage history entry. If its UI
          // is no longer mounted, discard that marker and continue navigation.
          const cleanState = { ...stateObject };
          delete cleanState.consoleDetail;
          window.history.replaceState(cleanState, "");
        }
        const currentIndex = routeStackRef.current.indexOf(currentId);
        if (currentIndex >= 0) routeStackRef.current.splice(currentIndex + 1);
        else routeStackRef.current = [currentId];
        routeStackRef.current.push(id);
        routeViewsRef.current.set(id, v);
        routeIdRef.current = id;
        window.history.pushState(routeState, "");
      }
    }
    viewRef.current = v;
    setView(v);
    setSearchText("");
    setComposerError("");
    setKindFilter("");
    setMobileOpen(true);
  };
  useEffect(() => {
    const stateObject = (state: unknown): Record<string, unknown> =>
      state && typeof state === "object" ? state as Record<string, unknown> : {};
    routeViewsRef.current.clear();
    routeViewsRef.current.set(0, viewRef.current);
    routeStackRef.current = [0];
    routeIdRef.current = 0;
    nextRouteIdRef.current = 1;
    const current = stateObject(window.history.state);
    const staleDetailMarker = current.consoleDetail !== undefined;
    if (staleDetailMarker) delete current.consoleDetail;
    if (staleDetailMarker || current[ROUTE_OWNER_STATE_KEY] !== routeOwner || current[ROUTE_VIEW_STATE_KEY] !== 0) {
      window.history.replaceState({ ...current, [ROUTE_OWNER_STATE_KEY]: routeOwner, [ROUTE_VIEW_STATE_KEY]: 0 }, "");
    }
    const onPop = (event: PopStateEvent) => {
      const state = stateObject(event.state);
      if (state[ROUTE_OWNER_STATE_KEY] !== routeOwner || typeof state[ROUTE_VIEW_STATE_KEY] !== "number") return;
      if (state.consoleDetail !== undefined && document.querySelectorAll("[data-home-subpage]").length === 0) {
        const cleanState = { ...state };
        delete cleanState.consoleDetail;
        window.history.replaceState(cleanState, "");
      }
      const id = state[ROUTE_VIEW_STATE_KEY] as number;
      const pendingRoute = pendingRouteRef.current;
      if (pendingRoute && id === pendingRoute.fromId) {
        window.setTimeout(() => {
          if (pendingRouteRef.current !== pendingRoute) return;
          const activeHomeSubpages = document.querySelectorAll("[data-home-subpage]").length;
          if (activeHomeSubpages >= pendingRoute.remainingHomeSubpages) {
            pendingRouteRef.current = null;
            return;
          }
          pendingRoute.remainingHomeSubpages = activeHomeSubpages;
          if (activeHomeSubpages > 0) {
            window.history.back();
            return;
          }
          pendingRouteRef.current = null;
          const currentIndex = routeStackRef.current.indexOf(id);
          if (currentIndex >= 0) routeStackRef.current = routeStackRef.current.slice(0, currentIndex + 1);
          else routeStackRef.current = [id];
          routeStackRef.current.push(pendingRoute.id);
          routeViewsRef.current.set(pendingRoute.id, pendingRoute.view);
          routeIdRef.current = pendingRoute.id;
          window.history.pushState(pendingRoute.routeState, "");
          viewRef.current = pendingRoute.view;
          setView(pendingRoute.view);
          setSearchText("");
          setComposerError("");
          setKindFilter("");
          setMobileOpen(true);
        }, 0);
        return;
      }
      const restored = routeViewsRef.current.get(id);
      if (!restored) {
        const currentState = stateObject(window.history.state);
        window.history.replaceState({ ...currentState, [ROUTE_OWNER_STATE_KEY]: routeOwner, [ROUTE_VIEW_STATE_KEY]: routeIdRef.current }, "");
        return;
      }
      if (id === routeIdRef.current) return;
      const index = routeStackRef.current.indexOf(id);
      if (index >= 0) routeStackRef.current = routeStackRef.current.slice(0, index + 1);
      else routeStackRef.current.push(id);
      routeIdRef.current = id;
      viewRef.current = restored;
      setView(restored);
      setSearchText("");
      setComposerError("");
      setKindFilter("");
      setMobileOpen(true);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [routeOwner]);
  const openChiefInbox = () => {
    if (!chief) {
      setNotice("未连接：总指挥还没接上，暂时说不了话。");
      setNoticeAction(null);
      return;
    }
    openView({ kind: "bot", name: chief.name });
    setBotTabRequest({ tab: "inbox", nonce: Date.now() });
  };
  // 刷新钮必须有可见回执：先报正在刷新，完了报清是最新还是未连接的旧情况。
  const refreshNow = () => {
    setNotice("正在刷新…");
    setNoticeAction(null);
    queryClient.invalidateQueries({ queryKey: ["messages"] });
    queryClient.invalidateQueries({ queryKey: ["agent-route"] });
    void Promise.allSettled([live.refetch(), routesQ.refetch()]).then(([r]) => {
      const src = r.status === "fulfilled" ? r.value.data?.source : undefined;
      setNotice(src === "workspace" ? "已刷新，看到的是最新情况。" : "已刷新。未连接实时数据，看到的是上次留下的。");
    });
  };
  const openRoom = (room: RoomRef) => {
    if (view.kind !== "room" || view.room.id !== room.id) {
      const origin=view.kind==="room"?roomOrigins.current.get(view.room.id):undefined;
      if(!(origin?.kind==="room"&&origin.room.id===room.id))roomOrigins.current.set(room.id,view);
    }
    openView({ kind: "room", room });
  };
  // Single chat with anyone; the chief's single chat is his own
  // full-screen conversation, same as everyone else's.
  const openSingle = (bot: Bot) => {
    if (chief && bot.name === chief.name) openChiefInbox();
    else openRoom(singleRoomRef(bot, displayName));
  };
  const openProfileByName = (name: string) => {
    if (view.kind !== "profile") profileOrigin.current = view;
    openView({ kind: "profile", name });
  };
  const openProfile = (bot: Bot) => openProfileByName(bot.name);

  const heartbeatMs = snap ? parseTime(snap.heartbeat) : null;
  const heartbeatAge = heartbeatMs !== null ? now - heartbeatMs : null;
  const fresh =
    source === "workspace" && heartbeatAge !== null && heartbeatAge < 15 * 60 * 1000;
  // 数据本身的更新时间：心跳、feed 文件时间、快照更新时间取最新。
  // 页面读取时间不算——读得再勤，数据旧了就是旧了。
  // 没接上数据（source 非 workspace）时不报更新时间：空快照的 updated
  // 是本页生成时刻，拿它当数据更新就是假新鲜（刑部开箱条件）。
  // 年龄口径与空间版一致（实时A）：只认 heartbeat/sessions，次要源
  // （quota/orca/realtime 等）新鲜不许掩盖干活数据停更；阈值 180 秒。
  // 旧口径取九源最大值+15 分钟阈值，干活数据停 3 分钟横条还不报。
  const sessionsMs = snap ? parseTime(snap.sessionsLive.generatedAt) : null;
  const sessionsAge = sessionsMs !== null ? now - sessionsMs : null;
  const dataMs = snap && source === "workspace"
    ? Math.max(heartbeatMs ?? 0, sessionsMs ?? 0) || null
    : null;
  dataMsRef.current = dataMs;
  const dataAge = dataMs !== null ? now - dataMs : null;
  const dataStale = !!snap && source === "workspace" && (dataMs === null || (dataAge ?? 0) > 180_000);
  const runningBots = bots.filter((b) => b.running).length;
  // 正式人数=制度席位（contextLive逐席表，14席）；小弟=临时Agent单独计数，
  // 心跳新鲜未finish才算在跑，历史登记不混入正式人数。
  const formalSeats = snap?.contextLive?.seats?.length || null;
  const runningXiaodi = bots.filter((b) => b.running && !(b.seat > 0)).length;
  const peopleLabel = `正式${formalSeats ?? "席位未知"}${formalSeats ? "席" : ""} · 小弟${runningXiaodi}个在跑`;
  const realtimeMeta = realtime
    ? `${realtime.counts.sources} 源 · 最后查 ${
        realtime.lastCheckedAt ? listTimeLabel(realtime.lastCheckedAt) : "还没"
      } · ${realtime.eventsTotal ?? 0} 条变化`
    : "还没读到";
  const staleBots = bots.filter((b) => b.stale).length;
  const stoppedBots = bots.filter((b) => b.stopped).length;
  // sessions 超 90 秒没新数据就派一轮拉取（不等过期横条），2 分钟内
  // 只派一次防堆积，后台不派；已在派/等送达时不重复派。失败后等
  // 守卫到期自动再派，横条重试钮可立即手动派（绕守卫）。
  const autoRefreshMutate = autoRefresh.mutate;
  const pullPhase = pull.phase;
  useEffect(() => {
    const sessionsStale = !!snap && source === "workspace" &&
      (sessionsAge === null || sessionsAge > 90 * 1000);
    if (!dataStale && !sessionsStale) return;
    if (pullPhase === "dispatching" || pullPhase === "waiting") return;
    if (typeof document !== "undefined" && document.hidden) return;
    if (Date.now() - lastAutoRefreshRef.current < 2 * 60 * 1000) return;
    lastAutoRefreshRef.current = Date.now();
    autoRefreshMutate();
  }, [dataStale, sessionsAge, snap, source, now, pullPhase, autoRefreshMutate]);
  // 成功只认时间戳真前进：新数据比本轮 baseline 新才清拉取态；
  // 请求返回但时间戳没动（送达没回来）不算成功，继续等到超时明标。
  useEffect(() => {
    if (pull.phase === "idle") return;
    const advanced =
      dataMs !== null && pull.baselineMs !== null && dataMs > pull.baselineMs;
    if (advanced || !dataStale) setPull(PULL_IDLE);
  }, [dataMs, dataStale, pull.phase, pull.baselineMs]);
  // 送达超时明标：派发 15 秒、等送达 60 秒封顶，不无限「正在拉取」。
  useEffect(() => {
    if (pull.phase !== "dispatching" && pull.phase !== "waiting") return;
    const limit =
      pull.phase === "dispatching" ? PULL_DISPATCH_TIMEOUT_MS : PULL_DELIVERY_TIMEOUT_MS;
    if (now - pull.startedAt <= limit) return;
    setPull((prev) =>
      prev.phase === pull.phase && prev.startedAt === pull.startedAt
        ? {
            ...prev,
            phase: "failed",
            reason:
              prev.phase === "dispatching"
                ? "派拉取 15 秒没回应，请求可能没派出去。"
                : "这一轮拉取 60 秒还没送达（送达慢，可能还在路上，后台会继续派，可点重试）。",
          }
        : prev,
    );
  }, [now, pull.phase, pull.startedAt]);
  // 回前台立即刷真数据，不等下一个 20 秒轮询点。
  useEffect(() => {
    const onVisible = () => {
      if (document.hidden) return;
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["inbox"] });
      queryClient.invalidateQueries({ queryKey: ["rooms"] });
      queryClient.invalidateQueries({ queryKey: ["routes"] });
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onVisible);
    };
  }, [queryClient]);
  // 奖惩：她亲授的勋章/加分/扣分（服务端）+ 真实记录算的基础分。
  const awardsQ = useQuery({
    queryKey: ["awards"],
    queryFn: () => api.getAwards({}),
    refetchInterval: auto ? 15000 : false,
    refetchIntervalInBackground: false,
  });
  const awards = awardsQ.data?.awards ?? [];
  const scoreMeta = awardsQ.data
    ? { wired: !!awardsQ.data.wired, autoCount: awardsQ.data.autoCount ?? 0, readError: awardsQ.data.readError ?? "" }
    : null;
  const honorRows = useMemo(
    () => (snap ? computeHonors(bots, snap, awards) : []),
    [snap, bots, awards],
  );
  const honorByName = useMemo(
    () => new Map(honorRows.map((r) => [r.bot.name, r])),
    [honorRows],
  );
  const doneTasks = snap?.tasks.filter((t) => t.status === "DONE").length ?? 0;
  const openTasks = (snap?.tasks.length ?? 0) - doneTasks;
  const verifying = snap?.tasks.filter((t) => t.status === "VERIFYING").length ?? 0;
  // Decided cards vanish from every list/count at once; the card she
  // just tapped lingers a few seconds (justDecided) showing 已定 + 撤销.
  // decided = server decisions merged with the optimistic local copy,
  // so counts drop the moment she taps and stay dropped until the
  // server confirms (local entries are pruned once it does).
  const decidedMap = useMemo(() => {
    const m = new Map<string, DecisionEntry>();
    for (const d of live.data?.decisions ?? [])
      m.set(d.taskId, { option: d.option, decidedAt: d.decidedAt });
    for (const [k, v] of Object.entries(localDecided)) m.set(k, v);
    return m;
  }, [live.data?.decisions, localDecided]);
  const decidedHidden = useMemo(
    () => new Set(decidedMap.keys()),
    [decidedMap],
  );
  const cardHidden = useMemo(() => {
    const s = new Set(decidedHidden);
    for (const k of Object.keys(justDecided)) s.delete(k);
    return s;
  }, [decidedHidden, justDecided]);
  useEffect(() => {
    const server = new Set((live.data?.decisions ?? []).map((d) => d.taskId));
    setLocalDecided((prev) => {
      const keys = Object.keys(prev).filter((k) => !server.has(k));
      if (keys.length === Object.keys(prev).length) return prev;
      const next: Record<string, DecisionEntry> = {};
      for (const k of keys) {
        const v = prev[k];
        if (v) next[k] = v;
      }
      return next;
    });
  }, [live.data?.decisions]);
  // 待我定全站同一口径（waitingDecisionCount）：侧栏/底栏角标、待我定
  // 页首句、任务页汇总、页头副标题都用这个数。
  const decisionGates = snap
    ? waitingDecisionCount(snap, decidedHidden, decidedMap, now)
    : 0;
  // Newest visible message identity; a change while scrolled up flags
  // 有新消息 on the back-to-bottom button instead of yanking the reader.
  const latestMsgKey = `${snap?.messages[0]?.id ?? ""}|${inboxQ.data?.messages[inboxQ.data.messages.length - 1]?.id ?? ""}|${inboxQ.data?.messages[inboxQ.data.messages.length - 1]?.repliedAt ?? ""}|${roomsQ.data?.rooms[0]?.id ?? ""}|${roomsQ.data?.rooms[0]?.lastAt ?? ""}`;
  useEffect(() => {
    if (!latestSeenRef.current) {
      latestSeenRef.current = latestMsgKey;
      return;
    }
    if (latestMsgKey !== latestSeenRef.current) {
      latestSeenRef.current = latestMsgKey;
      if (awayFromBottom) setNewBelow(true);
    }
  }, [latestMsgKey, awayFromBottom]);
  // Native listener + an immediate position check on view/content
  // change, so 回到底部 is right even before the first scroll event.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const check = () => {
      const away =
      el.scrollHeight - el.scrollTop - el.clientHeight > 320;
      setAwayFromBottom(away);
      if (!away) setNewBelow(false);
    };
    el.addEventListener("scroll", check, { passive: true });
    const raf = requestAnimationFrame(check);
    return () => {
      el.removeEventListener("scroll", check);
      cancelAnimationFrame(raf);
    };
  }, [view.kind, latestMsgKey]);
  const decideTask = (t: Task) => {
    setComposerMode("send");
    setComposer(
      `【等我定的事「${plainTaskTitle(t)}」】我的决定：`,
    );
    openChiefInbox();
    requestAnimationFrame(() => composerRef.current?.focus());
  };
  const sendToChief = (text: string) => {
    if (sendMessage.isPending) return;
    const id =
      typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    sendMessage.mutate({
      id,
      text,
      contextName: "",
      contextSeat: 0,
      contextFn: "",
      contextModel: "",
      contextEffort: "",
      contextLatest: "",
    });
  };
  const newMsgId = () =>
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  // One tap decides, for every 待我定 card kind: the choice is stored
  // server-side under the card's stable key and sent to the chief in
  // the same action. The card shows 已定 + 撤销 for a few seconds, then
  // disappears for good (return, reload, and snapshot refresh
  // included). The optimistic local copy + merging the server's reply
  // into the live cache mean the card cannot flash back while a poll
  // is still in flight; a failed save restores the card and throws so
  // the card itself says it did not save.
  const startJustDecidedTimer = (key: string) => {
    const old = justDecidedTimers.current[key];
    if (old) clearTimeout(old);
    justDecidedTimers.current[key] = setTimeout(() => {
      setJustDecided((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
    }, 6000);
  };
  const decideCard = async ({ key, title, option, messageText }: DecideArgs) => {
    setLocalDecided((prev) => ({
      ...prev,
      [key]: { option, decidedAt: new Date().toISOString() },
    }));
    setJustDecided((prev) => ({ ...prev, [key]: option }));
    try {
      const r = await api.decideGate({
        id: newMsgId(),
        taskId: key,
        taskTitle: title,
        option,
        messageText: messageText ?? "",
      });
      // Merge the confirmed decision into the live cache at once; the
      // refetch that follows reads the same row back from the server.
      queryClient.setQueryData<Live>(["live"], (old) =>
        old
          ? {
              ...old,
              decisions: [
                ...old.decisions.filter((d) => d.taskId !== r.decision.taskId),
                r.decision,
              ],
            }
          : old,
      );
      setLocalDecided((prev) => ({
        ...prev,
        [key]: { option: r.decision.option, decidedAt: r.decision.decidedAt },
      }));
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["inbox"] });
      if (r.message.status === "failed") {
        setNotice(
          `决定已存下：${option}。但没能唤醒总指挥，去聊天里重发那条。`,
        );
        setNoticeAction(null);
      }
      startJustDecidedTimer(key);
    } catch (e) {
      const timer = justDecidedTimers.current[key];
      if (timer) clearTimeout(timer);
      setLocalDecided((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      setJustDecided((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      throw e;
    }
  };
  const undoCard = async ({ key, altKeys, title, option, messageText }: UndoArgs) => {
    const keys = [key, ...(altKeys ?? [])];
    const timer = justDecidedTimers.current[key];
    if (timer) clearTimeout(timer);
    const prevLocal = localDecided[key];
    setJustDecided((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
    setLocalDecided((prev) => {
      const next = { ...prev };
      for (const k of keys) delete next[k];
      return next;
    });
    queryClient.setQueryData<Live>(["live"], (old) =>
      old
        ? { ...old, decisions: old.decisions.filter((d) => !keys.includes(d.taskId)) }
        : old,
    );
    try {
      for (const k of keys) {
        await api.undoDecision({
          id: newMsgId(),
          taskId: k,
          // Alt keys are the same card under its fallback key: clear
          // the row silently, one undo message to the chief is enough.
          taskTitle: k === key ? title : "",
          option,
          messageText: k === key ? (messageText ?? "") : "",
        });
      }
    } catch (e) {
      // Undo did not save: the decision stands, say so on the card.
      if (prevLocal)
        setLocalDecided((prev) => ({ ...prev, [key]: prevLocal }));
      setJustDecided((prev) => ({ ...prev, [key]: option }));
      startJustDecidedTimer(key);
      queryClient.invalidateQueries({ queryKey: ["live"] });
      throw e;
    }
    await queryClient.invalidateQueries({ queryKey: ["live"] });
    queryClient.invalidateQueries({ queryKey: ["inbox"] });
    setNotice("已撤销，卡片回来了，重新点就行。");
    setNoticeAction(null);
  };
  const chooseDecision = (t: Task, option: string) =>
    decideCard({ key: t.id, title: t.title, option });
  const undoDecision = (t: Task, option: string) =>
    undoCard({ key: t.id, title: t.title, option });
  const decisionsCtx = useMemo<DecisionsCtx>(
    () => ({
      hidden: decidedHidden,
      cardHidden,
      decided: decidedMap,
      justDecided,
      decide: decideCard,
      undo: undoCard,
    }),
    // decideCard/undoCard close over fresh state each render; the memo
    // is only to keep the context value stable between polls.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [decidedHidden, cardHidden, decidedMap, justDecided, localDecided],
  );
  const quickAsk = (text: string) => {
    sendToChief(text);
    setNotice("");
    setNoticeAction(null);
    openChiefInbox();
  };
  const openTask = (t: Task) => openView({ kind: "task", id: t.id });
  // Diff annotation relays through the chief (the scheduling lead), who
  // forwards it to the task's workstation; the reply lands in 传话.
  const annotateTask = (t: Task, file: string, text: string) => {
    setComposerMode("send");
    setComposer(
      `【改动意见「${plainTaskTitle(t)}」${file ? ` · ${file}` : ""}】${text}（请转给${t.owner ? displayName(t.owner) : "负责的人"}处理，处理完回我）`,
    );
    openChiefInbox();
  };
  // Task-card actions （派活/催办/验收） prefill the chief composer with
  // the task named; she confirms before anything is sent.
  const composeTask = (t: Task, verb: string) => {
    setComposerMode("send");
    setComposer(`【任务「${plainTaskTitle(t)}」】${verb}`);
    openChiefInbox();
    requestAnimationFrame(() => composerRef.current?.focus());
  };
  const talkTask = (t: Task) => {
    setComposerMode("send");
    setComposer(`【任务「${plainTaskTitle(t)}」】`);
    openChiefInbox();
    requestAnimationFrame(() => composerRef.current?.focus());
  };
  // Prefill the composer (e.g. an Orca diff annotation) so the user
  // writes her own words before anything is sent to the chief.
  const composeToChief = (text: string) => {
    setComposerMode("send");
    setComposer(text);
    openChiefInbox();
    requestAnimationFrame(() => composerRef.current?.focus());
  };

  const useTemplate = (text: string) => {
    if (templateRoom) {
      setPendingDraft({ roomId: templateRoom.id, text, nonce: Date.now() });
      openRoom(templateRoom);
      setNotice(`模板填进「${templateRoom.title}」草稿了，确认再发。`);
    } else {
      composeToChief(text);
      setNotice(`模板填进跟${chiefDisplay}的草稿了，确认再发。`);
    }
    setNoticeAction(null);
  };
  const jumpToHit = (hit: SearchHitItem) => {
    if (hit.roomId) {
      const room: RoomRef = {
        id: hit.roomId,
        kind: hit.roomKind,
        title: hit.roomTitle || hit.where,
        members: hit.roomMembers,
      };
      setHighlight({ roomId: hit.roomId, messageId: hit.messageId });
      openRoom(room);
      return;
    }
    if (hit.kind === "task" && hit.taskId) {
      openView({ kind: "task", id: hit.taskId });
      return;
    }
    if (hit.botKey === "chief") {
      openChiefInbox();
      return;
    }
    if (hit.botKey && bots.some((b) => b.name === hit.botKey)) {
      openBot(hit.botKey);
      return;
    }
    setNotice("这条的原处现在打不开（人或任务不在名单里了）。");
    setNoticeAction(null);
  };

  const searchQ = sideSearch.trim().toLowerCase();
  // Custom order first (edit mode), then the roster's own order. Hidden
  // bots leave the list outside edit mode; pinned bots get their own
  // section on top.
  const byCustomOrder = (list: Bot[]) =>
    [...list].sort((a, b) => {
      const oa = prefs.bots[a.name]?.order;
      const ob = prefs.bots[b.name]?.order;
      if (oa != null && ob != null) return oa - ob;
      if (oa != null) return -1;
      if (ob != null) return 1;
      return 0;
    });
  const isHidden = (b: Bot) => !editMode && Boolean(prefs.bots[b.name]?.hidden);
  const hiddenCount = bots.filter((b) => prefs.bots[b.name]?.hidden).length;
  const pinnedBots = byCustomOrder(
    bots.filter((b) => b !== chief && prefs.bots[b.name]?.pinned && !isHidden(b)),
  );
  const visibleBots = byCustomOrder(
    bots.filter(
      (b) =>
        !isHidden(b) &&
        (!onlyRunning || b.running) &&
        (!searchQ ||
          `${b.name} ${displayName(b.name)} ${noteOf(b.name)} ${b.fn} ${b.model} ${seatText(b.seat)}`
            .toLowerCase()
            .includes(searchQ)),
    ),
  );
  // Move within the list the bot currently sits in (pinned section or its
  // function group); order values are rewritten for that whole list.
  const moveBot = (list: Bot[], bot: Bot, dir: -1 | 1) => {
    const i = list.findIndex((b) => b.name === bot.name);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= list.length) return;
    const next = [...list];
    const [moved] = next.splice(i, 1);
    if (!moved) return;
    next.splice(j, 0, moved);
    const botsNext = { ...prefs.bots };
    next.forEach((b, idx) => {
      botsNext[b.name] = { ...(botsNext[b.name] ?? EMPTY_BOT_PREF), order: idx };
    });
    updatePrefs({ ...prefs, bots: botsNext });
  };
  const dragRef = useRef<{ listKey: string; name: string } | null>(null);
  const dropBot = (listKey: string, list: Bot[], target: Bot) => {
    const drag = dragRef.current;
    dragRef.current = null;
    if (!drag || drag.listKey !== listKey || drag.name === target.name) return;
    const from = list.findIndex((b) => b.name === drag.name);
    const to = list.findIndex((b) => b.name === target.name);
    if (from < 0 || to < 0) return;
    const next = [...list];
    const [moved] = next.splice(from, 1);
    if (!moved) return;
    next.splice(to, 0, moved);
    const botsNext = { ...prefs.bots };
    next.forEach((b, idx) => {
      botsNext[b.name] = { ...(botsNext[b.name] ?? EMPTY_BOT_PREF), order: idx };
    });
    updatePrefs({ ...prefs, bots: botsNext });
  };
  const fnOrder = useMemo(() => {
    const order = (routesQ.data?.functions ?? []).map((f) => f.name);
    for (const b of bots) if (!order.includes(b.fn)) order.push(b.fn);
    return order;
  }, [routesQ.data, bots]);

  const currentBot =
    view.kind === "bot" || view.kind === "profile"
      ? bots.find((b) => b.name === view.name) ?? null
      : null;
  const currentTask =
    view.kind === "task" ? snap?.tasks.find((t) => t.id === view.id) ?? null : null;
  const headerTitle =
    view.kind === "chat"
      ? "总览"
      : view.kind === "more"
        ? "更多"
        : view.kind === "more-group"
          ? view.group
        : view.kind === "settings"
          ? "设置"
          : view.kind === "sites"
            ? "站点"
      : view.kind === "agents"
        ? "动态"
        : view.kind === "tasks"
          ? "任务"
      : view.kind === "task"
        ? (currentTask ? plainTaskTitle(currentTask) : "一件事")
        : view.kind === "orchestration"
          ? "谁等谁"
          : view.kind === "decision"
            ? "沟通"
            : view.kind === "group"
              ? "大家的记录"
              : view.kind === "fleet"
                ? "所有人全景"
                : view.kind === "bot"
                  ? displayName(view.name)
                  : view.kind === "profile"
                    ? `${displayName(view.name)}的档案`
                  : view.kind === "room"
                    ? view.room.title
                    : { honors: "奖惩榜", vision: "愿景导图", platforms: "平台", disputes: "验收与争议", replay: "以前的情况", budget: "费用", templates: "任务模板", daily: "日报", search: "历史搜索", feishu: "飞书提问", archlog: "日志与索引", memory: "记忆时间线", skills: "技能库", eval: "评测榜", browser: "浏览器", acp: "ACP 接入", files: "文件", events: "事件流", memaudit: "记忆审计", remote: "远程直连", realtime: "实时搜查", sansheng: "三省六部", dashboard: "数据仪表盘" }[view.panel];
  const headerSub =
    view.kind === "more"
      ? "细分功能都在这里"
      : view.kind === "more-group"
        ? "选择功能"
      : view.kind === "settings"
        ? "费用、平台、奖惩和常规设置"
        : view.kind === "sites"
          ? "项目、站点和工作区"
          : view.kind === "chat"
      ? decisionGates
        ? `${decisionGates} 件事等你拍板，点选项就行`
        : "没有等你拍板的事，有事在下面打字"
      : view.kind === "agents"
        ? `${peopleLabel}${staleBots ? ` · ${staleBots} 个可能卡住` : ""}（历史登记不计人数）`
        : view.kind === "tasks"
      ? snap && tasksUnwiredOf(snap) ? "任务未接通 · 空着不等于没活" : `${snap?.tasks.length ?? 0} 个任务 · 完成 ${doneTasks}/${snap?.tasks.length ?? 0}${decisionGates ? ` · ${decisionGates} 个等你拍板` : ""}`
      : view.kind === "task" && currentTask
        ? plainTaskSentence(currentTask, now)
        : view.kind === "orchestration"
          ? snap && tasksUnwiredOf(snap) ? "任务未接通 · 谁等谁、并排对照" : `${snap?.tasks.length ?? 0} 件事 · 做完 ${doneTasks} 件 · 谁等谁、并排对照`
          : view.kind === "decision"
            ? decisionGates
              ? `${decisionGates} 件事等你拍板`
              : "没有等你拍板的事"
            : view.kind === "fleet"
      ? `${peopleLabel} · 点一个人只看他`
      : view.kind === "group"
      ? `${peopleLabel} · ${groupMeta.total || snap?.messages.length || 0} 条记录${
          groupMeta.source === "stored" ? " · 存下来的情况" : ""
        }`
      : view.kind === "profile" && currentBot
        ? `${fnLabel(currentBot.fn)}集群 · 职责模型技能例程都在这改`
        : view.kind === "bot" && currentBot
        ? currentBot.name === chief?.name
          ? `总指挥 · 管派活的${currentBot.running ? " · 正在干活" : ""}`
          : `${fnLabel(currentBot.fn)}${currentBot.running ? " · 正在干活" : currentBot.stale ? " · 可能卡住" : " · 现在没在干活"}`
        : view.kind === "room"
          ? view.room.kind === "single"
            ? "单聊 · 直接跟他说话派活"
            : `${view.room.members.length} 人群聊 · @名字派给那个人`
          : view.kind === "panel"
            ? {
              honors: honorRows[0]
                ? `第一名 ${displayName(honorRows[0].bot.name)} ${honorRows[0].total} 分 · 你可以亲授勋章`
                : "积分排行榜 · 你可以亲授勋章",
              vision: "六条线 · 点卡片看详情",
              platforms: `${13 /* 平台数，与 ResourcePanels PLATFORMS 同步 */} 个平台 · 等级 · 模型 · 思考程度`,
              disputes: `等验收 ${verifying} 件`,
              replay: `${live.data?.history.length ?? 0} 个以前的时间点`,
              budget: snap?.costs.balanceUsd != null ? `中转还剩 $${snap.costs.balanceUsd.toFixed(2)} · 每模型费用明细` : "每模型费用明细",
              templates: "填参预览后填入草稿，不直接发",
              daily: "结论先行",
              search: "跨聊天任务想法，点跳回原处",
              feishu: "未绑定 · 绑定步骤和测试草稿",
              archlog: "现行 v1.3.164 RC6 · 总索引 528 条",
              memory: "新说法在上，旧说法已作废",
              skills: "装卸启停",
              eval: "按记录统计",
              browser: "只看面 · 任务步骤真事件",
              acp: "入口状态",
              files: "共享工作区 · 互发评审",
              events: "游标补齐 · 每行标数据源与时刻",
              memaudit: "谁改了记忆 · 可查可撤",
              remote: "待配对",
            }[view.panel]
          : "";

  // Chat surfaces are white and full-screen: a room or the chief's
  // conversation hides the phone tab bar so the talk owns the screen,
  // exactly like the reference; records pages share the white surface.
  const chiefChat = view.kind === "bot" && view.name === chief?.name;
  const fullChat = view.kind === "room" || chiefChat;
  const chatSurface = fullChat || view.kind === "bot" || view.kind === "group";

  // "@名字" alone jumps to a bot; anything longer is a message to send.
  const activeText = composerMode === "send" ? composer : searchText;
  const atQuery = /^@[^\s]*$/.test(activeText.trim())
    ? activeText.trim().slice(1).toLowerCase()
    : null;
  const atMatches =
    atQuery !== null
      ? bots
          .filter(
            (b) =>
              !prefs.bots[b.name]?.hidden &&
              (!atQuery ||
                `${b.name} ${displayName(b.name)} ${b.fn} ${seatText(b.seat)}`
                  .toLowerCase()
                  .includes(atQuery)),
          )
          .slice(0, 8)
      : [];
  const filterText =
    composerMode === "search" && atQuery === null ? searchText : "";
  // Sending from a workstation's conversation carries that bot as context;
  // the chief relays or answers — the message never pretends to reach a
  // closed workstation directly.
  const contextBot =
    view.kind === "bot" && currentBot && currentBot.name !== chief?.name
      ? currentBot
      : null;
  const chiefDisplay = chief ? displayName(chief.name) : "小总";
  const composerPlaceholder =
    composerMode === "search"
      ? "找这条对话里的话，或 @ 找人"
      : contextBot
        ? `关于${displayName(contextBot.name)}，跟${chiefDisplay}说…`
        : chiefChat
          ? "发消息…"
          : `跟${chiefDisplay}说话…`;
  const doSend = () => {
    const text = composer.trim();
    if (!text) {
      setComposerError("先写点什么再发。");
      return;
    }
    if (sendMessage.isPending) return;
    setComposerError("");
    setComposer("");
    const id =
      typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    sendMessage.mutate({
      id,
      text,
      contextName: contextBot?.name ?? "",
      contextSeat: contextBot?.seat ?? 0,
      contextFn: contextBot?.fn ?? "",
      contextModel: contextBot?.model ?? "",
      contextEffort: contextBot?.effort ?? "",
      contextLatest: (contextBot?.thinking || contextBot?.latest || "").slice(0, 1000),
    });
    if (contextBot) {
      setNotice(
        `已发给${chiefDisplay}，带了${displayName(contextBot.name)}的上下文。`,
      );
      setNoticeAction({ label: "看聊天", run: openChiefInbox });
    } else {
      setNotice("");
      setNoticeAction(null);
      if (view.kind === "chat" || view.kind === "group") openChiefInbox();
    }
  };

  const botRow = (bot: Bot, chiefRow = false) => {
    const selected = view.kind === "bot" && view.name === bot.name;
    const note = noteOf(bot.name);
    // One plain line only; seat / model / thinking live in the detail.
    const line =
      note ||
      (chiefRow && bot.stale
        ? "可能卡住了，很久没动静"
        : bot.running
        ? bot.task
          ? `正在干活：${cleanRecordText(bot.task)}`
          : "正在干活"
          : `做${fnLabel(bot.fn)}这块`);
    return (
      <button
        key={bot.name}
        type="button"
        aria-label={`跟${displayName(bot.name)}单聊`}
        aria-current={selected || undefined}
        onClick={() => openSingle(bot)}
        className={`flex min-h-[64px] w-full items-center gap-3 rounded-[20px] px-3 py-2.5 text-left ${
          selected ? "md:bg-[var(--surface)]" : ""
        } hover:bg-[var(--surface)]`}
      >
        <Avatar name={bot.name} running={bot.running} chief={chiefRow} size={44} />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-1.5">
            <span className="min-w-0 flex-1 truncate text-[16px] font-semibold leading-6 text-[var(--text)]">
              {chiefRow ? `${shortBotName(displayName(bot.name))} · 管派活的` : shortBotName(displayName(bot.name))}
              {prefs.bots[bot.name]?.pinned && !chiefRow ? " 📌" : ""}
            </span>
            {chiefRow && unreplied > 0 && (
              <span className="shrink-0 rounded-full bg-[var(--accent)] px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-[var(--on-accent)]">
                {unreplied} 待回复
              </span>
            )}
            {bot.last && (
              <span className="shrink-0 text-xs tabular-nums text-[var(--faint)]">
                {clockText(bot.last)}
              </span>
            )}
          </span>
          <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
            {bot.running && bot.task
              ? line
              : `${line} · ${platformTag(bot.model, bot.effort, bot.name, bot.fn)}`}
          </span>
        </span>
        <span
          aria-hidden="true"
          className={`h-2.5 w-2.5 shrink-0 rounded-full ${
            bot.running
              ? "live-dot bg-[var(--green)]"
              : bot.stale
                ? "bg-[var(--amber)]"
                : "bg-[var(--border)]"
          }`}
        />
      </button>
    );
  };

  // Edit-mode row: rename, note, pin, hide, move up/down, drag to reorder.
  const botEditRow = (bot: Bot, listKey: string, list: Bot[], chiefRow = false) => {
    const pref = botPref(bot.name);
    const idx = list.findIndex((b) => b.name === bot.name);
    const iconBtn = (active: boolean) =>
      `grid h-12 w-12 shrink-0 place-items-center rounded-full md:h-11 md:w-11 ${
        active
          ? "bg-[var(--accent)] text-[var(--on-accent)]"
          : "bg-[var(--hover)] text-[var(--dim)]"
      } disabled:opacity-30`;
    return (
      <div
        key={bot.name}
        data-edit-only
        draggable
        onDragStart={() => {
          dragRef.current = { listKey, name: bot.name };
        }}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          dropBot(listKey, list, bot);
        }}
        className={`rounded-xl border border-dashed border-[var(--border)] px-2.5 py-2 ${
          pref.hidden ? "opacity-45" : ""
        }`}
      >
        <div className="flex max-w-full flex-wrap items-center gap-2">
          <span aria-hidden="true" className="hidden shrink-0 cursor-grab text-[var(--faint)] sm:block" title="拖动排序">
            ⠿
          </span>
          <Avatar name={bot.name} running={bot.running} chief={chiefRow} size={32} />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-medium text-[var(--text)]">
              {displayName(bot.name)}
              {pref.hidden ? "（已隐藏）" : ""}
              {pref.pinned ? "（置顶）" : ""}
            </span>
            <span className="block truncate text-xs text-[var(--dim)]">
              {fnLabel(bot.fn)} · {shortModel(bot.model)}
            </span>
          </span>
          <button
            type="button"
            aria-label={`上移 ${displayName(bot.name)}`}
            disabled={idx <= 0}
            onClick={() => moveBot(list, bot, -1)}
            className={iconBtn(false)}
          >
            <Icon d={ICON.chevUp} size={16} />
          </button>
          <button
            type="button"
            aria-label={`下移 ${displayName(bot.name)}`}
            disabled={idx < 0 || idx >= list.length - 1}
            onClick={() => moveBot(list, bot, 1)}
            className={iconBtn(false)}
          >
            <Icon d={ICON.chevDown} size={16} />
          </button>
          <button
            type="button"
            aria-label={pref.pinned ? `取消置顶 ${displayName(bot.name)}` : `置顶 ${displayName(bot.name)}`}
            aria-pressed={pref.pinned}
            onClick={() => setBotPref(bot.name, { pinned: !pref.pinned })}
            className={iconBtn(pref.pinned)}
          >
            <Icon d={ICON.pin} size={16} />
          </button>
          <button
            type="button"
            aria-label={pref.hidden ? `显示 ${displayName(bot.name)}` : `隐藏 ${displayName(bot.name)}`}
            aria-pressed={pref.hidden}
            onClick={() => setBotPref(bot.name, { hidden: !pref.hidden })}
            className={iconBtn(pref.hidden)}
          >
            <Icon d={pref.hidden ? ICON.eyeOff : ICON.eye} size={16} />
          </button>
        </div>
        <div className="mt-2 flex max-w-full flex-wrap gap-2 sm:pl-6">
          <input
            type="text"
            aria-label={`${displayName(bot.name)} 的名字`}
            placeholder={`名字（现在叫${displayName(bot.name)}，改了就叫新名字）`}
            value={pref.displayName}
            maxLength={40}
            onChange={(e) => setBotPref(bot.name, { displayName: e.target.value })}
            className="min-w-0 flex-1 basis-[130px] rounded-[16px] bg-[var(--surface)] px-2.5 py-1.5 text-sm text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)]"
          />
          <input
            type="text"
            aria-label={`${displayName(bot.name)} 的备注`}
            placeholder="备注"
            value={pref.note}
            maxLength={200}
            onChange={(e) => setBotPref(bot.name, { note: e.target.value })}
            className="min-w-0 flex-1 basis-[130px] rounded-[16px] bg-[var(--surface)] px-2.5 py-1.5 text-sm text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)]"
          />
        </div>
      </div>
    );
  };

  // Long-press reactions, persisted server-side; optimistic so the
  // emoji pins to the bubble the instant she taps it.
  const reactionsQ = useQuery({
    queryKey: ["reactions"],
    queryFn: () => api.getReactions({}),
    staleTime: 30000,
  });
  const setReaction = useMutation({
    mutationFn: (args: { messageKey: string; reaction: string }) =>
      api.setReaction(args),
    onMutate: async (args) => {
      await queryClient.cancelQueries({ queryKey: ["reactions"] });
      queryClient.setQueryData<{ reactions: Record<string, string> }>(
        ["reactions"],
        (old) => {
          const next = { ...(old?.reactions ?? {}) };
          if (args.reaction) next[args.messageKey] = args.reaction;
          else delete next[args.messageKey];
          return { reactions: next };
        },
      );
    },
    onError: () => {
      setNotice("反应没存上，稍后再试。");
      setNoticeAction(null);
      queryClient.invalidateQueries({ queryKey: ["reactions"] });
    },
  });
  const msgActions: MsgActions = {
    reactions: reactionsQ.data?.reactions ?? {},
    toggleReaction: (key, emoji) =>
      setReaction.mutate({
        messageKey: key,
        reaction:
          (reactionsQ.data?.reactions ?? {})[key] === emoji ? "" : emoji,
      }),
    // Quote into the chief composer (rooms override with their own).
    onReply: (who, text) => {
      setComposerMode("send");
      setComposer(
        (cur) =>
          `引用 ${who}：「${text.replace(/\s+/g, " ").slice(0, 160)}」\n${cur}`,
      );
      if (view.kind !== "bot" && view.kind !== "group") openChiefInbox();
      requestAnimationFrame(() => composerRef.current?.focus());
    },
  };

  const panelNav: { id: Panel; label: string; icon: string; meta: string }[] = [
    {
      id: "honors",
      label: "奖惩榜",
      icon: ICON.rank,
      meta: honorRows[0]
        ? `第一 ${displayName(honorRows[0].bot.name)} ${honorRows[0].total} 分`
        : "",
    },
    { id: "vision", label: "愿景导图", icon: ICON.vision, meta: "六条线" },
    { id: "platforms", label: "平台", icon: ICON.platform, meta: `${13 /* 平台数，与 ResourcePanels PLATFORMS 同步 */} 个平台` },
    { id: "disputes", label: "验收与争议", icon: ICON.disputes, meta: verifying ? `等验收 ${verifying}` : "" },
    { id: "replay", label: "以前的情况", icon: ICON.replay2, meta: `${live.data?.history.length ?? 0} 个时间点` },
    {
      id: "budget",
      label: "费用",
      icon: ICON.cost,
      meta: snap?.costs.balanceUsd != null ? `$${snap.costs.balanceUsd.toFixed(2)}` : "",
    },
    { id: "templates", label: "任务模板", icon: ICON.tmpl, meta: "填参填草稿" },
    { id: "daily", label: "日报", icon: ICON.daily2, meta: "" },
    { id: "search", label: "历史搜索", icon: ICON.hsearch, meta: "聊天 · 任务 · 人员 · 文件" },
    { id: "feishu", label: "飞书提问", icon: ICON.feishu2, meta: "未绑定" },
    { id: "archlog", label: "日志与索引", icon: ICON.list, meta: "总索引 528 条" },
    { id: "memory", label: "记忆时间线", icon: ICON.clock, meta: "新说法替代旧说法" },
    { id: "skills", label: "技能库", icon: ICON.star, meta: "席位技能 · 提示词同步真源" },
    { id: "eval", label: "评测榜", icon: ICON.chart, meta: "按记录算" },
    { id: "browser", label: "浏览器", icon: ICON.site, meta: "只看 · 任务事件" },
    { id: "acp", label: "ACP 接入", icon: ICON.platform, meta: "入口状态" },
    { id: "files", label: "文件", icon: ICON.folder, meta: "工作区 · 互发评审" },
    { id: "events", label: "事件流", icon: ICON.list, meta: "游标补齐不漏不重" },
    { id: "memaudit", label: "记忆审计", icon: ICON.clock, meta: "谁改了记忆可查可撤" },
    { id: "remote", label: "远程直连", icon: ICON.site, meta: "待配对" },
  ];

  return (
    <PrefsContext.Provider value={prefsCtx}>
    <DecisionsContext.Provider value={decisionsCtx}>
    <MsgActionsContext.Provider value={msgActions}>
    <OneScreen
      maxWidth="100%"
      className="relative overflow-hidden bg-[var(--bg)] text-[var(--text)]"
    >
      <OneScreen.Fill className="overflow-hidden">
        {/* Font size scales text only (theme.css html[data-fontscale]):
            no transform/zoom on the page, so icons and layout keep
            their real shapes and reflow instead of distorting. */}
        <div className="flex h-full w-full max-w-none">
      {/* ---------- sidebar: the bot roster ---------- */}
      <aside
        aria-label="bot 列表"
        className={`${mobileOpen ? "hidden" : "flex"} min-h-0 min-w-0 w-full shrink-0 flex-col bg-[var(--sidebar)] md:flex md:w-[300px]`}
      >
        <div className="shrink-0 px-4 pb-2 pt-2 md:pt-4">
          <div className="mt-2 flex max-w-full flex-wrap items-center gap-2 px-1">
            <h2 className="hidden min-w-0 flex-1 truncate text-[22px] font-bold tracking-tight md:block">{consoleTitle}</h2>
            <button
              type="button"
              aria-pressed={editMode}
              aria-label={editMode ? "改完了" : "改这个页面"}
              onClick={(e) => {
                if (editMode)
                  returnFocusFromCollapse(e.currentTarget, { editExit: true });
                setEditMode((v) => !v);
                setConfirmReset(false);
              }}
              className={`flex min-h-[44px] shrink-0 items-center gap-1 rounded-full px-3 py-1.5 text-xs font-medium ${
                editMode
                  ? "bg-[var(--accent)] text-[var(--on-accent)]"
                  : "bg-[var(--hover)] text-[var(--dim)]"
              }`}
            >
              <Icon d={editMode ? ICON.check : ICON.pencil} size={13} />
              {editMode ? "完成" : "编辑"}
            </button>
          </div>
          {editMode && (
            <div data-edit-only className="obs-panel thin-scroll mt-3 max-h-[52dvh] overflow-y-auto rounded-[24px] bg-[var(--surface)] px-5 py-4">
              <p className="flex items-center gap-2 text-xs font-semibold text-[var(--text)]">
                编辑中
                <span role="status" className="font-normal text-[var(--dim)]">
                  {saveState === "saving"
                    ? "保存中…"
                    : saveState === "saved"
                      ? "已自动保存"
                      : saveState === "error"
                        ? "保存失败，改动还在页面上，再改一下重试"
                        : "改动自动保存"}
                </span>
              </p>
              <label className="mt-2 block text-xs text-[var(--dim)]">
                标题
                <input
                  type="text"
                  aria-label="控制台标题"
                  placeholder="工程控制台"
                  value={prefs.title}
                  maxLength={40}
                  onChange={(e) => updatePrefs({ ...prefs, title: e.target.value })}
                  className="mt-1 w-full rounded-lg bg-[var(--surface-alt)] px-2.5 py-1.5 text-sm text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)]"
                />
              </label>
              <div className="mt-2.5 flex max-w-full flex-wrap items-center gap-x-4 gap-y-2">
                <span className="flex max-w-full flex-wrap items-center gap-1.5 text-xs text-[var(--dim)]">
                  密度
                  {(
                    [
                      ["compact", "紧凑"],
                      ["cozy", "宽松"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={prefs.density === id}
                      aria-label={`密度${label}`}
                      onClick={() => updatePrefs({ ...prefs, density: id })}
                      className={`flex min-h-[44px] min-w-[64px] shrink-0 items-center justify-center whitespace-nowrap rounded-full px-3 py-1.5 text-xs font-medium ${
                        prefs.density === id
                          ? "bg-[var(--accent)] text-[var(--on-accent)]"
                          : "bg-[var(--surface-alt)] text-[var(--dim)]"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </span>
                <span className="flex max-w-full flex-wrap items-center gap-1.5 text-xs text-[var(--dim)]">
                  字号
                  {(
                    [
                      ["s", "小"],
                      ["m", "中"],
                      ["l", "大"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={prefs.fontScale === id}
                      aria-label={`字号${label}`}
                      onClick={() => updatePrefs({ ...prefs, fontScale: id })}
                      className={`flex min-h-[44px] min-w-[64px] shrink-0 items-center justify-center whitespace-nowrap rounded-full px-3 py-1.5 text-xs font-medium ${
                        prefs.fontScale === id
                          ? "bg-[var(--accent)] text-[var(--on-accent)]"
                          : "bg-[var(--surface-alt)] text-[var(--dim)]"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </span>
                {confirmReset ? (
                  <span className="flex max-w-full flex-wrap items-center gap-1.5 text-xs">
                    <span className="text-[var(--dim)]">恢复默认？改名/备注/置顶/隐藏/排序全清。</span>
                    <button
                      type="button"
                      onClick={() => {
                        updatePrefs(DEFAULT_PREFS);
                        setConfirmReset(false);
                      }}
                      className="inline-flex min-h-[44px] items-center rounded-full bg-[var(--red)] px-2.5 py-1 font-medium text-white"
                    >
                      确认恢复
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmReset(false)}
                      className="inline-flex min-h-[44px] items-center rounded-full bg-[var(--hover)] px-2.5 py-1 font-medium text-[var(--dim)]"
                    >
                      取消
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmReset(true)}
                    className="ml-auto inline-flex min-h-[44px] shrink-0 items-center whitespace-nowrap rounded-full bg-[var(--hover)] px-2.5 py-1 text-xs font-medium text-[var(--dim)]"
                  >
                    恢复默认
                  </button>
                )}
              </div>
              <p className="mt-2 text-xs leading-5 text-[var(--dim)]">
                下面每个人可改显示名、加备注、置顶、隐藏，上下移或拖动排序。隐藏的人
                退出编辑后不显示{hiddenCount > 0 ? `（现在隐藏 ${hiddenCount} 个）` : ""}。
              </p>
            </div>
          )}
          <div className="relative mt-2">
            <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--faint)]">
              <Icon d={ICON.search} size={16} />
            </span>
            <input
              ref={searchRef}
              type="search"
              aria-label="找人"
              placeholder="找人"
              value={sideSearch}
              onChange={(e) => setSideSearch(e.target.value)}
              className="w-full rounded-[20px] bg-[var(--surface)] py-2 pl-9 pr-3 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)] md:text-sm"
            />
          </div>
          <div className="mt-2 flex max-w-full flex-wrap items-center gap-2 px-1 text-xs text-[var(--dim)]">
            <span className="tabular-nums">
              <span className="text-base font-semibold text-[var(--text)]">{formalSeats}</span> 正式席
              {" · "}
              <span className="text-base font-semibold text-[var(--text)]">{runningXiaodi}</span> 小弟在跑
            </span>
            <button
              type="button"
              aria-pressed={onlyRunning}
              onClick={() => setOnlyRunning((v) => !v)}
              className={`ml-auto inline-flex min-h-[44px] shrink-0 items-center whitespace-nowrap rounded-full px-2.5 py-1 font-medium ${
                onlyRunning
                  ? "bg-[var(--accent)] text-[var(--on-accent)]"
                  : "bg-[var(--hover)] text-[var(--dim)]"
              }`}
            >
              只看正在干活的
            </button>
          </div>
        </div>

        <div ref={sideScrollRef} className="thin-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 pb-2">
          {live.isPending && !snap ? (
            <p className="px-3 py-10 text-center text-sm text-[var(--dim)]">读取中…</p>
          ) : !snap ? (
            <div className="px-3 py-10 text-center">
              <p className="text-sm text-[var(--dim)]">还没有数据。</p>
              <button
                type="button"
                onClick={() => refresh.mutate()}
                className="mt-3 rounded-full bg-[var(--accent)] px-5 py-2 text-sm font-medium text-[var(--on-accent)]"
              >
                从工作区读取
              </button>
            </div>
          ) : (
            <>
              {(
                [
                  {
                    id: "tasks",
                    label: "任务",
                    icon: ICON.branch,
                    sub: tasksUnwiredOf(snap) ? "任务未接通 · 空着不等于没活" : `共 ${snap.tasks.length} 件 · 做完 ${doneTasks} 件`,
                    badge: decisionGates > 0 ? `${decisionGates} 等你拍板` : "",
                    active: view.kind === "tasks" || view.kind === "task",
                    run: () => openView({ kind: "tasks" }),
                  },
                  {
                    id: "orchestration",
                    label: "谁等谁",
                    icon: ICON.waits,
                    sub: "谁等谁 · 并排对照",
                    badge: "",
                    active: view.kind === "orchestration",
                    run: () => openView({ kind: "orchestration" }),
                  },
                  {
                    id: "decision",
                    label: "沟通",
                    icon: ICON.gate,
                    sub: decisionGates ? `${decisionGates} 件事等你拍板` : "没有等你拍板的事",
                    badge: decisionGates > 0 ? String(decisionGates) : "",
                    active: view.kind === "decision",
                    run: () => openView({ kind: "decision" }),
                  },
                ] as const
              ).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  aria-label={`打开${item.label}`}
                  aria-current={item.active || undefined}
                  onClick={item.run}
                  className={`flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left ${
                    item.active ? "md:bg-[var(--hover)] hover:bg-[var(--hover)]" : "hover:bg-[var(--hover)]"
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className="grid h-9 w-9 shrink-0 place-items-center rounded-[10px] bg-[var(--surface-alt)] text-[var(--accent)]"
                  >
                    <Icon d={item.icon} size={17} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2">
                      <span className="text-sm font-medium text-[var(--text)]">{item.label}</span>
                      {item.badge && (
                        <span className="rounded-full bg-[var(--accent)] px-1.5 py-0.5 text-[11px] font-semibold tabular-nums text-[var(--on-accent)]">
                          {item.badge}
                        </span>
                      )}
                    </span>
                    <span className="block truncate text-xs text-[var(--dim)]">{item.sub}</span>
                  </span>
                </button>
              ))}
              <button
                type="button"
                aria-label="打开大家的记录"
                aria-current={view.kind === "group" || undefined}
                onClick={() => openView({ kind: "group" })}
                className={`flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left ${
                  view.kind === "group" ? "md:bg-[var(--hover)] hover:bg-[var(--hover)]" : "hover:bg-[var(--hover)]"
                }`}
              >
                <span
                  aria-hidden="true"
                  className="grid h-9 w-9 shrink-0 place-items-center rounded-[10px] bg-[var(--surface-alt)] text-[var(--accent)]"
                >
                  <Icon d={ICON.records} size={17} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium text-[var(--text)]">大家的记录</span>
                  <span className="block truncate text-sm text-[var(--dim)]">
                    所有人说过的话
                    {groupMeta.total ? ` · ${groupMeta.total} 条` : ""}
                    {snap.messages[0]
                      ? ` · 最近 ${clockText(snap.messages[0].time)}`
                      : ""}
                  </span>
                </span>
              </button>
              <button
                type="button"
                aria-label="打开所有人全景"
                aria-current={view.kind === "fleet" || undefined}
                onClick={() => openView({ kind: "fleet" })}
                className={`flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left ${
                  view.kind === "fleet" ? "md:bg-[var(--hover)] hover:bg-[var(--hover)]" : "hover:bg-[var(--hover)]"
                }`}
              >
                <span
                  aria-hidden="true"
                  className="grid h-9 w-9 shrink-0 place-items-center rounded-[10px] bg-[var(--surface-alt)] text-[var(--accent)]"
                >
                  <Icon d={ICON.panorama} size={17} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium text-[var(--text)]">所有人全景</span>
                  <span className="block truncate text-xs text-[var(--dim)]">
                    所有人 · 任务 · 往来
                  </span>
                  <span className="block truncate text-xs tabular-nums text-[var(--faint)]">
                    {peopleLabel}{staleBots ? ` · ${staleBots} 个可能卡住` : ""}
                  </span>
                </span>
              </button>
              {!searchQ && !onlyRunning && activityBots.length > 0 && (
                <div className="mt-2 px-1"><ActivityEvidenceSection items={activityBots} /></div>
              )}
              {chief && (!searchQ || visibleBots.includes(chief)) &&
                (editMode ? botEditRow(chief, "chief", [chief], true) : botRow(chief, true))}

              {pinnedBots.length > 0 && !searchQ && !onlyRunning && (
                <div className="mt-2">
                  <p className="px-2.5 py-1 text-xs font-semibold text-[var(--dim)]">
                    置顶{" "}
                    <span className="font-normal tabular-nums text-[var(--faint)]">
                      {pinnedBots.length} bot
                    </span>
                  </p>
                  <div className={editMode ? "space-y-1.5" : undefined}>
                    {pinnedBots.map((b) =>
                      editMode ? botEditRow(b, "pinned", pinnedBots) : botRow(b),
                    )}
                  </div>
                </div>
              )}

              {searchQ || onlyRunning ? (
                <div className={`mt-1 ${editMode ? "space-y-1.5" : ""}`}>
                  {visibleBots
                    .filter((b) => b !== chief)
                    .map((b) =>
                      editMode
                        ? botEditRow(b, "search", visibleBots.filter((x) => x !== chief))
                        : botRow(b),
                    )}
                  {visibleBots.length === 0 && (
                    <p className="px-3 py-8 text-center text-sm text-[var(--dim)]">
                      没有这样的人。
                    </p>
                  )}
                </div>
              ) : (
                clusterGroups(
                  bots.filter(
                    (b) =>
                      b !== chief &&
                      !isHidden(b) &&
                      !prefs.bots[b.name]?.pinned,
                  ),
                  fnOrder,
                ).map((g) => {
                  const list = byCustomOrder(g.bots).sort(
                    (x, y) =>
                      Number(y.running) - Number(x.running) ||
                      (parseTime(y.last) ?? 0) - (parseTime(x.last) ?? 0),
                  );
                  if (list.length === 0) return null;
                  const running = list.filter((b) => b.running).length;
                  const isCollapsed = !sideOpen.has(g.fn);
                  return (
                    <div key={g.fn} className="mt-1">
                      <div className="sticky top-0 z-10 flex items-center gap-1 rounded-lg bg-[var(--sidebar)] px-1 py-0.5">
                        <button
                          type="button"
                          aria-expanded={!isCollapsed}
                          aria-label={`${isCollapsed ? "展开" : "收起"}${fnLabel(g.fn)}的 ${list.length} 个人`}
                          onClick={(e) => {
                            if (!isCollapsed && !editMode)
                              returnFocusFromCollapse(e.currentTarget);
                            setSideOpen((prev) => {
                              const next = new Set(prev);
                              if (next.has(g.fn)) next.delete(g.fn);
                              else next.add(g.fn);
                              return next;
                            });
                          }}
                          className="flex min-h-[48px] min-w-0 flex-1 items-center gap-2 rounded-lg px-1.5 py-1.5 text-left hover:bg-[var(--hover)]"
                        >
                          <span
                            aria-hidden="true"
                            className={`h-2 w-2 shrink-0 rounded-full ${
                              running > 0
                                ? "live-dot bg-[var(--green)]"
                                : "bg-[var(--border)]"
                            }`}
                          />
                          <span className="one-line min-w-0 text-sm font-semibold text-[var(--text)]">
                            {fnLabel(g.fn)}群
                            <span className="ml-1 text-[13px] font-normal text-[var(--faint)]">
                              ({list.length}){running > 0 ? ` · ${running} 人在干活` : ""}
                            </span>
                          </span>
                          <span aria-hidden="true" className={`chevron ml-auto shrink-0 text-[var(--faint)] ${isCollapsed ? "" : "open"}`}>▾</span>
                        </button>
                        <button
                          type="button"
                          aria-label={`进${fnLabel(g.fn)}群聊`}
                          onClick={() =>
                            openRoom(
                              clusterRoomRef(
                                g.fn,
                                bots.filter((b) => b.fn === g.fn && !isHidden(b)),
                                displayName,
                              ),
                            )
                          }
                          className="flex min-h-[48px] shrink-0 items-center gap-1 rounded-full bg-[var(--surface-alt)] px-3 py-1.5 text-[13px] font-medium text-[var(--text)]"
                        >
                          <Icon d={ICON.users} size={14} />
                          群聊
                        </button>
                      </div>
                      <div className={`obs-collapse ${isCollapsed && !editMode ? "" : "open"}`} inert={isCollapsed && !editMode} aria-hidden={isCollapsed && !editMode}>
                        <div className={editMode ? "space-y-1.5" : undefined}>
                          {list.map((b) =>
                            editMode ? botEditRow(b, `cluster-${g.fn}`, list) : botRow(b),
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })
              )}
            </>
          )}
        </div>

        <div className="hidden shrink-0 border-t border-[var(--border)] px-2 py-2 md:block">
          <div className="grid grid-cols-5 gap-1">
            {panelNav.map((p) => {
              const selected = view.kind === "panel" && view.panel === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  aria-label={`查看${p.label}`}
                  aria-current={selected || undefined}
                  onClick={() => openView({ kind: "panel", panel: p.id })}
                  className={`flex flex-col items-center gap-0.5 rounded-xl px-1 py-1.5 text-xs font-medium ${
                    selected
                      ? "bg-[var(--hover)] text-[var(--text)]"
                      : "text-[var(--dim)] hover:bg-[var(--hover)]"
                  }`}
                >
                  <Icon d={p.icon} size={16} />
                  <span className="one-line max-w-full">{p.label}</span>
                </button>
              );
            })}
          </div>
          <div className="mt-1.5 flex items-center gap-2 px-1.5 text-xs text-[var(--dim)]">
            <span
              aria-hidden="true"
              className={`h-2 w-2 shrink-0 rounded-full ${fresh ? "live-dot bg-[var(--green)]" : "bg-[var(--faint)]"}`}
            />
            <span className="min-w-0 flex-1 truncate">
              {source === "workspace" ? "实时数据" : "未连接 · 上次留下的"}
              {heartbeatAge !== null ? ` · 最后更新 ${ageText(heartbeatAge)}` : ""}
            </span>
            <button
              type="button"
              aria-pressed={auto}
              aria-label={auto ? "暂停自动更新" : "恢复自动更新"}
              onClick={() => setAuto((v) => !v)}
              className="inline-flex min-h-[44px] shrink-0 items-center rounded-full bg-[var(--hover)] px-2.5 py-1 font-medium"
            >
              自动{auto ? "开" : "关"}
            </button>
            <button
              type="button"
              aria-label="刷新看看最新情况"
              disabled={refresh.isPending}
              onClick={() => {
                live.refetch();
                routesQ.refetch();
                refresh.mutate();
              }}
              className="inline-flex min-h-[44px] shrink-0 items-center rounded-full bg-[var(--accent)] px-3 py-1 font-medium text-[var(--on-accent)] disabled:opacity-50"
            >
              {refresh.isPending ? "派发中…" : "刷新"}
            </button>
          </div>
        </div>
      </aside>

      {/* ---------- main: conversation ---------- */}
      <main
        data-view={view.kind} data-panel={view.kind === "panel" ? view.panel : undefined} className={`wx-main ${mobileOpen ? "flex" : "hidden"} relative min-h-0 min-w-0 flex-1 flex-col md:flex ${chatSurface ? "bg-[var(--chat-bg)]" : "bg-[var(--bg)]"}`}
      >
        <header className={`wx-page-header relative z-20 shrink-0 bg-[var(--bg)] ${view.kind === "room" ? "hidden" : ""}`}>
          {/* Reference top bar: circular floating button left (menu on
              main pages, back on sub pages), centred title, circular
              action right. Desktop keeps title left + text actions. */}
          <div className="mx-auto flex w-full max-w-[768px] items-center justify-between gap-2.5 px-4 pb-1 pt-2 md:justify-start md:px-5 md:py-2.5">
            {["chat", "decision", "tasks", "agents", "more"].includes(view.kind) ? (
              <button
                ref={menuBtnRef}
                type="button"
                aria-label="打开菜单"
                aria-expanded={menuOpen}
                onClick={() => setMenuOpen(true)}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.menu} size={22} />
              </button>
            ) : (
              <button
                type="button"
                aria-label="返回上一页"
                onClick={() => {
                  if (view.kind === "profile") openView(profileOrigin.current, true);
                  else {
                    const origin = detailOrigins.current.get(view.kind === "panel" ? `panel:${view.panel}` : view.kind);
                    openView(origin ?? (view.kind === "task" ? {kind:"tasks"} : view.kind === "bot" ? {kind:"chat"} : {kind:"more"}), true);
                  }
                }}
                className={`float-btn ${view.kind === "more-group" || (view.kind === "panel" && detailOrigins.current.get(`panel:${view.panel}`)?.kind === "more-group") ? "" : "md:hidden"}`}
              >
                <Icon d={ICON.back} size={20} />
              </button>
            )}
            <div className="wx-page-title min-w-0 flex-1 text-center md:text-left">
              <h1
className="flex items-center justify-center gap-2 truncate text-base font-bold leading-6 tracking-tight text-[var(--text)] md:justify-start"
              >
                {view.kind === "bot" && currentBot && (
                  <Avatar
                    name={currentBot.name}
                    running={currentBot.running}
                    chief={isChief(currentBot.name, currentBot.fn)}
                    size={32}
                  />
                )}
                <span className="one-line min-w-0">{headerTitle}</span>
              </h1>
              {headerSub && (
                <p
                  className="one-line hidden text-[12px] leading-4 text-[var(--chat-meta)] md:block md:text-xs"
                >
                  {headerSub}
                </p>
              )}
            </div>
            {/* phone right action, per page */}
            {view.kind === "chat" || view.kind === "tasks" ? (
              <button
                type="button"
                aria-label="新建：跟总指挥派活"
                onClick={() => composeToChief("派个活：")}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.plus} size={22} />
              </button>
            ) : view.kind === "more" ? (
              <button
                type="button"
                aria-label="打开设置"
                onClick={() => openView({ kind: "settings" })}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.gear} size={22} />
              </button>
            ) : view.kind === "sites" ? (
              <button
                type="button"
                aria-label="新建站点：跟总指挥说"
                onClick={() => composeToChief("建个新站点：")}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.plus} size={22} />
              </button>
            ) : view.kind === "settings" ? (
              <button
                type="button"
                aria-label="数据从哪来"
                onClick={() => {
                  setNotice(
                    `${source === "workspace" ? "数据来自这台机器" : "未连接实时数据，看到的是上次留下的"}${heartbeatAge !== null ? `，最后更新 ${ageText(heartbeatAge)}` : ""}。`,
                  );
                  setNoticeAction(null);
                }}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.info} size={22} />
              </button>
            ) : (
              <button
                type="button"
                aria-label="刷新看看最新情况"
                onClick={refreshNow}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.refresh} size={20} />
              </button>
            )}
            <span className={`hidden shrink-0 items-center gap-3 text-xs tabular-nums text-[var(--dim)] ${chatSurface ? "" : "md:flex"}`}>
              <span>
                <span className="text-base font-semibold text-[var(--text)]">{runningBots}</span> 人在干活
              </span>
              <span>
                任务{" "}
                <span className="text-base font-semibold text-[var(--text)]">
                  {snap && tasksUnwiredOf(snap) ? "未接通" : `${doneTasks}/${snap?.tasks.length ?? 0}`}
                </span>
              </span>
            </span>
            <button
              type="button"
              aria-label={editMode ? "改完了" : "改这个页面"}
              aria-pressed={editMode}
              onClick={(e) => {
                if (editMode)
                  returnFocusFromCollapse(e.currentTarget, { editExit: true });
                setEditMode((v) => !v);
                setMobileOpen(false);
              }}
              className={`hidden min-h-[44px] w-auto shrink-0 items-center gap-1 rounded-full px-3.5 text-sm font-medium md:flex ${
                editMode
                  ? "bg-[var(--accent)] text-[var(--on-accent)]"
                  : "text-[var(--dim)] hover:bg-[var(--surface-alt)]"
              }`}
            >
              <Icon d={editMode ? ICON.check : ICON.pencil} size={16} />
              <span>{editMode ? "改完了" : "改页面"}</span>
            </button>
            <button
              type="button"
              aria-label="刷新看看最新情况"
              onClick={refreshNow}
              className="hidden min-h-[44px] w-auto shrink-0 items-center gap-1 rounded-full px-3.5 text-sm font-medium text-[var(--dim)] hover:bg-[var(--surface-alt)] md:flex"
            >
              <Icon d={ICON.refresh} size={16} />
              <span>刷新</span>
            </button>
          </div>
          {view.kind === "group" && groupMeta.kinds.length > 0 && (
            <div className="record-filter mx-auto w-full max-w-[768px] px-3 sm:px-4" role="group" aria-label="记录分类">
              <button
                type="button"
                aria-pressed={kindFilter === ""}
                onClick={() => setKindFilter("")}
                className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
                  kindFilter === ""
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--dim)]"
                }`}
              >
                全部<span className="n">{groupMeta.total}</span>
              </button>
              {groupMeta.kinds.map((k) => (
                <button
                  key={k.name}
                  type="button"
                  aria-pressed={kindFilter === k.name}
                  onClick={() => setKindFilter(kindFilter === k.name ? "" : k.name)}
                  className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
                    kindFilter === k.name
                      ? "bg-[var(--accent)] text-[var(--on-accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--dim)]"
                  }`}
                >
                  {kindLabel(k.name)}<span className="n">{k.count}</span>
                </button>
              ))}
            </div>
          )}
        </header>
        {snap?.dataStatus?.demo && (
          <div
            role="status"
            data-testid="demo-banner"
            className="shrink-0 border-b border-[var(--border)] bg-[var(--accent-soft)] px-4 py-2 text-center text-[13px] font-semibold leading-5 text-[var(--accent)]"
          >
            含演示数据，不是现况 · 仅用于本地预览，勿当真通账本
          </div>
        )}
        {/* App 层 stale 徽标（邮箱意见P5）：三省快照过期时全局明标，
            不必进面板才看得见；面板内已有横幅故该页不重复，demo
            横幅已明标不是现况故 demo 时不叠加，底栏五项不变。 */}
        {sansheng?.stale && !sansheng.readError && !snap?.dataStatus?.demo
          && !(view.kind === "panel" && view.panel === "sansheng") && (
          <div role="status" data-testid="sansheng-stale-badge"
            className="shrink-0 border-b border-[var(--border)] bg-[var(--accent-soft)] px-4 py-2 text-center text-[13px] font-medium leading-5 tabular-nums text-[var(--amber)]">
            三省六部数据已过期{sansheng.staleReason ? `：${sansheng.staleReason}` : ""}，下面不是现况
          </div>
        )}
        {dataStale && (
          <div
            role={pull.phase === "failed" ? "alert" : "status"}
            className="shrink-0 border-b border-[var(--border)] bg-[var(--accent-soft)] px-4 py-2 text-center text-[13px] font-medium leading-5 tabular-nums text-[var(--amber)]"
          >
            数据已过期
            {dataMs !== null
              ? ` · 最后更新 ${clockText(new Date(dataMs).toISOString())}（${ageText(dataAge ?? 0)}）`
              : " · 更新时间未知"}
            {pull.phase === "dispatching"
              ? ` · 正在派拉取（已等 ${Math.max(0, Math.floor((now - pull.startedAt) / 1000))} 秒，上限 15 秒）`
              : pull.phase === "waiting"
                ? ` · 已派拉取，等送达（送达通常要几分钟，已等 ${Math.max(0, Math.floor((now - pull.startedAt) / 1000))} 秒，60 秒还没送达会明标）`
                : pull.phase === "failed"
                  ? ` · 拉取失败：${pull.reason}`
                  : " · 还没派拉取"}
            <button
              type="button"
              aria-label="重试拉取最新数据"
              disabled={pull.phase === "dispatching" || pull.phase === "waiting"}
              onClick={() => {
                lastAutoRefreshRef.current = Date.now();
                autoRefreshMutate();
              }}
              className="ml-2 min-h-[44px] px-2 font-semibold text-[var(--accent)] underline disabled:opacity-40"
            >
              重试拉取
            </button>
          </div>
        )}

        <div
          ref={scrollRef}
          onScroll={onMainScroll}
          onTouchStart={(e) => {
            const t = e.touches[0];
            const target=e.target as HTMLElement;
            const innerScroll=target.closest(".thin-scroll");
            if(e.touches.length!==1||target.closest("input,textarea,button,a,[role=dialog],.wx-picker,.compact-room-tabs,svg")||(innerScroll&&innerScroll!==e.currentTarget)){touchRef.current=null;return;}
            touchRef.current = { x: t.clientX, y: t.clientY };
          }}
          onTouchCancel={()=>{touchRef.current=null;}}
          onTouchEnd={(e) => {
            const start = touchRef.current;
            touchRef.current = null;
            if (!start || window.innerWidth >= 768) return;
            const t = e.changedTouches[0];
            const dx = t.clientX - start.x;
            const dy = t.clientY - start.y;
            if (Math.abs(dx) < 90 || Math.abs(dy) > 60) return;
            const order = ["chat", "decision", "tasks", "agents", "more"] as const;
            const i = order.indexOf(view.kind as (typeof order)[number]);
            if (i < 0) return;
            const next = order[i + (dx < 0 ? 1 : -1)];
            if (next) openView({ kind: next });
          }}
          className="thin-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain"
        >
          <div
            className={`mx-auto w-full max-w-[768px] px-4 pt-1 sm:px-4 md:pt-4 ${
              view.kind === "room" ? "pb-4" : "pb-8"
            } `}
          >
            {!snap ? (
              <p className="py-16 text-center text-sm text-[var(--dim)]">
                {live.isPending ? "读取中…" : "读不到数据，点左下角刷新再试。"}
              </p>
            ) : view.kind === "chat" ? (
              <div key="chat" className="obs-panel">
                <ChatHome
                  snap={snap}
                  bots={bots.filter((b) => !isHidden(b))}
                  chief={chief}
                  fnOrder={fnOrder}
                  rooms={roomsQ.data?.rooms ?? []}
                  chiefUnreplied={unreplied}
                  onOpenRoom={openRoom}
                  chiefName={chief?.name ?? "总指挥"}
                  runningPeople={runningBots}
                  source={source}
                  heartbeatAge={heartbeatAge}
                  inboxMessages={inboxQ.data?.messages ?? []}
                  onChooseDecision={chooseDecision}
                  onUndoDecision={undoDecision}
                  onWriteOwn={decideTask}
                  onOpenTask={openTask}
                  onTalkTask={talkTask}
                  onBot={openBot}
                  onGoDecision={() => openView({ kind: "decision" })}
                  onGoTasks={() => openView({ kind: "tasks" })}
                  onGoGroup={() => openView({ kind: "group" })}
                  onGoAgents={() => openView({ kind: "agents" })}
                  onQuickAsk={quickAsk}
                  onCompose={composeToChief}
                  onChiefChat={openChiefInbox}
                  onGoPanel={(panel) => {
                    if (panel === "templates") setTemplateRoom(null);
                    openView({ kind: "panel", panel });
                  }}
                  onRefresh={() => {
                    live.refetch();
                    routesQ.refetch();
                    refresh.mutate();
                  }}
                />
              </div>
            ) : view.kind === "agents" ? (
              <div key="agents" className="obs-panel">
                <MobileAgents
                  snap={snap}
                  bots={bots.filter((b) => !isHidden(b))}
                  activityBots={activityBots}
                  chief={chief}
                  fnOrder={fnOrder}
                  honors={honorByName}
                  tasks={snap.tasks}
                  rooms={roomsQ.data?.rooms ?? []}
                  dataMs={dataMs}
                  now={now}
                  pushMode={pushMode}
                  realtime={realtime}
                  onOpenRealtime={() => openView({ kind: "panel", panel: "realtime" })}
                  onSingle={openSingle}
                  onProfile={openProfile}
                  onOpenRoom={openRoom}
                  onOpenHonors={() => openView({ kind: "panel", panel: "honors" })}
                />
              </div>
            ) : view.kind === "tasks" ? (
              <div key="tasks" className="obs-panel">
                <GoalEntry snapshot={sansheng}/>
                {!mdUp ? (
                <div className="md:hidden">
                  <MobileTasks
                    snap={snap}
                    bots={bots.filter((b) => !isHidden(b))}
                    chiefName={chief?.name ?? "总指挥"}
                    onOpenTask={openTask}
                    onTalkTask={talkTask}
                    onGoDecision={() => openView({ kind: "decision" })}
                    onComposeTask={composeTask}
                    onChooseDecision={chooseDecision}
                    onUndoDecision={undoDecision}
                    onWriteOwn={decideTask}
                    onQuickAsk={quickAsk}
                  />
                </div>
                ) : (
                <div className="hidden md:block">
                  <TasksPage
                    snap={snap}
                    bots={bots.filter((b) => !isHidden(b))}
                    chiefName={chief?.name ?? "总指挥"}
                    onOpenTask={openTask}
                    onDecision={() => openView({ kind: "decision" })}
                  />
                </div>
                )}
              </div>
            ) : view.kind === "task" ? (
              currentTask ? (
                <div key={view.id} className="obs-panel">
                  <TaskDetail
                    snap={snap}
                    task={currentTask}
                    onBot={openBot}
                    onOpenTask={openTask}
                    onBack={() => openView({ kind: "tasks" })}
                    onDecide={decideTask}
                    onAnnotate={annotateTask}
                    onTalk={talkTask}
                  />
                </div>
              ) : (
                <p className="py-16 text-center text-sm text-[var(--dim)]">
                  任务池里没有这个任务了。
                </p>
              )
            ) : view.kind === "orchestration" ? (
              <div key="orchestration" className="obs-panel">
                <OrchestrationPage
                  snap={snap}
                  onBot={openBot}
                  onOpenTask={openTask}
                  onDecision={() => openView({ kind: "decision" })}
                  onFleet={() => openView({ kind: "fleet" })}
                />
              </div>
            ) : view.kind === "decision" ? (
              <div key="decision" className="obs-panel">
                {/* 性能（加速前端23）：决策页原手机/桌面两棵树同时挂载、
                    CSS 藏一棵，隐藏树重复渲染审批/配额卡、决策门/待验收/
                    停滞全量列表并各跑 useNow 定时器。按 md 断点只挂当前
                    一棵（与任务页加速前端22同法），wrapper 类名不变；
                    跨断点往返丢瞬时展开/卡内输入态，件数口径不变。 */}
                {!mdUp ? (
                <div className="md:hidden">
                  <MobileDecision
                    snap={snap}
                    chiefName={chief?.name ?? "总指挥"}
                    unreplied={unreplied}
                    onChooseDecision={chooseDecision}
                    onUndoDecision={undoDecision}
                    onWriteOwn={decideTask}
                    onOpenTask={openTask}
                    onTalkTask={talkTask}
                    onChiefInbox={openChiefInbox}
                  />
                </div>
                ) : (
                <div className="hidden md:block">
                  <DecisionPage
                    snap={snap}
                    chiefName={chief?.name ?? "总指挥"}
                    unreplied={unreplied}
                    onBot={openBot}
                    onOpenTask={openTask}
                    onDecide={decideTask}
                    onChiefInbox={openChiefInbox}
                  />
                </div>
                )}
              </div>
            ) : view.kind === "group" ? (
              <div key="group" className="obs-panel">
                <GroupChat
                  queryText={filterText}
                  kind={kindFilter}
                  onResetFilters={()=>{setSearchText("");setKindFilter("");}}
                  auto={auto}
                  chiefName={chief?.name ?? "总指挥"}
                  onBot={openBot}
                  onKinds={(kinds, total, src) => setGroupMeta({ kinds, total, source: src })}
                  onResend={(id) => resendMessage.mutate(id)}
                  resendingId={resendingId}
                  scrollRef={scrollRef}
                />
              </div>
            ) : view.kind === "fleet" ? (
              <div key="fleet" className="obs-panel">
                <FleetPanel
                  snap={snap}
                  bots={bots}
                  formalSeats={formalSeats}
                  chief={chief}
                  fnOrder={fnOrder}
                  sameModel={sameModel}
                  auto={auto}
                  onBot={openProfileByName}
                />
              </div>
            ) : view.kind === "room" ? (
              <div key={view.room.id}>
                <RoomView
                  roomRef={view.room}
                  bots={bots}
                  chief={chief}
                  snap={snap}
                  auto={auto}
                  scrollRef={scrollRef}
                  onOpenRoom={openRoom}
                  onBotDetail={openBot}
                  onProfile={openProfileByName}
                  onChiefChat={openChiefInbox}
                  onRename={(key, name) => setBotPref(key, { displayName: name })}
                  onBack={() => openView(roomOrigins.current.get(view.room.id) ?? {kind:"chat"},true)}
                  highlightId={highlight?.roomId === view.room.id ? highlight.messageId : undefined}
                  pendingDraft={
                    pendingDraft?.roomId === view.room.id
                      ? { text: pendingDraft.text, nonce: pendingDraft.nonce }
                      : null
                  }
                  onOpenTemplates={() => {
                    setTemplateRoom(view.room);
                    openView({ kind: "panel", panel: "templates" });
                  }}
                />
              </div>
            ) : view.kind === "bot" ? (
              currentBot ? (
                <div key={view.name} className="obs-panel">
                  <BotChat
                    bot={currentBot}
                    sameModel={sameModel.get(currentBot.name) ?? null}
                    queryText={filterText}
                    auto={auto}
                    chiefBot={currentBot.name === chief?.name}
                    tabRequest={botTabRequest}
                    onBot={openBot}
                    onSingle={openSingle}
                    onProfile={openProfile}
                    onResend={(id) => resendMessage.mutate(id)}
                    resendingId={resendingId}
                    scrollRef={scrollRef}
                  />
                </div>
              ) : (
                <p className="py-16 text-center text-sm text-[var(--dim)]">
                  名单里没有这个人了。
                </p>
              )
            ) : view.kind === "profile" ? (
              currentBot ? (
                <div key={`profile-${view.name}`} className="obs-panel">
                  <ProfilePage
                    bot={currentBot}
                    snap={snap}
                    chief={chief}
                    honor={honorByName.get(currentBot.name)}
                    awards={awards}
                    onSingle={openSingle}
                    onOpenTask={openTask}
                    onGoTasks={() => openView({ kind: "tasks" })}
                    onGoFiles={() => openView({ kind: "panel", panel: "files" })}
                    onRecords={() => openBot(currentBot.name)}
                  />
                </div>
              ) : (
                <p className="py-16 text-center text-sm text-[var(--dim)]">
                  名单里没有这个人了。
                </p>
              )
            ) : view.kind === "more" ? (
              <div key="more" className="obs-panel">
                <MorePage
                  items={[
                    {
                      label: "站点",
                      meta: "项目和工作区",
                      icon: ICON.site,
                      color: "#9a4b27",
                      run: () => openView({ kind: "sites" }),
                    },
                    {
                      label: "大家的记录",
                      meta: groupMeta.total ? `${groupMeta.total} 条` : "全部往来",
                      icon: ICON.records,
                      color: "#0e9f6e",
                      run: () => openView({ kind: "group" }),
                    },
                    {
                      label: "所有人全景",
                      meta: peopleLabel,
                      icon: ICON.panorama,
                      color: "#7c5cd6",
                      run: () => openView({ kind: "fleet" }),
                    },
                    {
                      label: "谁等谁",
                      meta: "依赖和并排对照",
                      icon: ICON.waits,
                      color: "#e07b39",
                      run: () => openView({ kind: "orchestration" }),
                    },
                    {
                      label: "实时搜查",
                      meta: realtimeMeta,
                      icon: ICON.search,
                      color: "#9a4b27",
                      run: () => openView({ kind: "panel", panel: "realtime" }),
                    },
                    {
                      label: "三省六部",
                      meta: sansheng ? `流转 ${sansheng.tasks.length} 件 · 封驳 ${sansheng.rejections.length}` : "调度管家制度",
                      icon: ICON.chart,
                      color: "#9a4b27",
                      run: () => openView({ kind: "panel", panel: "sansheng" }),
                    },
                    {
                      label: "数据仪表盘",
                      meta: dashboard ? `工作空间 ${(dashboard.workspaceTotalBytes / 1e9).toFixed(1)} GB · 可清理 ${(dashboard.weights.cleanable.bytes / 1e6).toFixed(0)} MB` : "服务器与各空间占比",
                      icon: ICON.chart,
                      color: "#9a4b27",
                      run: () => openView({ kind: "panel", panel: "dashboard" }),
                    },
                    ...MORE_GROUPS.map(g => ({
                      label: g.label, meta: g.meta, icon: ICON[g.icon], color: "#9a4b27", isGroup: true,
                      run: () => openView({ kind: "more-group", group: g.label }),
                    })),
                    {
                      label: "设置",
                      meta: "账户和常规",
                      icon: ICON.gear,
                      color: "#111111",
                      run: () => openView({ kind: "settings" }),
                    },
                  ]}
                />
              </div>
            ) : view.kind === "more-group" ? (
              <div key={`more-group-${view.group}`} className="obs-panel">
                <MorePage items={(MORE_GROUPS.find(g => g.label === view.group)?.ids ?? []).flatMap(id => {
                  const item = panelNav.find(p => p.id === id);
                  return item ? [{ label: item.label, meta: item.meta, icon: item.icon, color: "#9a4b27", run: () => {
                    if (item.id === "templates") setTemplateRoom(null);
                    openView({ kind: "panel", panel: item.id });
                  } }] : [];
                })} />
              </div>
            ) : view.kind === "settings" ? (
              <div key="settings" className="obs-panel">
                <SettingsPage
                  chiefKey={chief?.name ?? "总指挥"}
                  chiefCn={chiefDisplay}
                  query={settingsQuery}
                  setQuery={setSettingsQuery}
                  footer={`${heartbeatAge !== null ? `最后更新 ${ageText(heartbeatAge)} · ` : ""}${peopleLabel}${staleBots ? ` · ${staleBots} 个可能卡住` : ""}`}
                  groups={[
                    [
                      {
                        label: "自定义控制台",
                        icon: ICON.sliders,
                        sub: "标题、字号、密度、每个人的名字和置顶",
                        run: () => {
                          setEditMode(true);
                          setMobileOpen(false);
                        },
                      },
                    ],
                    [
                      {
                        label: "费用",
                        icon: ICON.chart,
                        meta:
                          snap.costs.balanceUsd != null
                            ? `$${snap.costs.balanceUsd.toFixed(2)}`
                            : "额度",
                        run: () => openView({ kind: "panel", panel: "budget" }),
                      },
                      {
                        label: "平台",
                        icon: ICON.platform,
                        meta: `${13 /* 平台数，与 ResourcePanels PLATFORMS 同步 */} 个`,
                        run: () =>
                          openView({ kind: "panel", panel: "platforms" }),
                      },
                      {
                        label: "奖惩榜",
                        icon: ICON.rank,
                        meta: honorRows[0]
                          ? `第一 ${displayName(honorRows[0].bot.name)}`
                          : "",
                        run: () => openView({ kind: "panel", panel: "honors" }),
                      },
                      {
                        label: "通知",
                        icon: ICON.bell,
                        meta: "未连接",
                        run: () => {
                          setNotice("通知未开启。等你拍板的事在「沟通」里。");
                          setNoticeAction({
                            label: "看沟通",
                            run: () => openView({ kind: "decision" }),
                          });
                        },
                      },
                      {
                        label: "语音",
                        icon: ICON.wave,
                        meta: "未连接",
                        run: () => {
                          setNotice("语音暂不可用，先打字发。");
                          setNoticeAction(null);
                        },
                      },
                      {
                        label: "以前的情况",
                        icon: ICON.database,
                        meta: `${live.data?.history.length ?? 0} 个时间点`,
                        run: () => openView({ kind: "panel", panel: "replay" }),
                      },
                      {
                        label: "日志与索引",
                        icon: ICON.list,
                        meta: "528 条",
                        run: () => openView({ kind: "panel", panel: "archlog" }),
                      },
                    ],
                    [
                      {
                        label: "任务模板",
                        icon: ICON.tmpl,
                        meta: "填参填草稿",
                        run: () => {
                          setTemplateRoom(null);
                          openView({ kind: "panel", panel: "templates" });
                        },
                      },
                      {
                        label: "日报",
                        icon: ICON.daily2,
                        meta: "",
                        run: () => openView({ kind: "panel", panel: "daily" }),
                      },
                      {
                        label: "历史搜索",
                        icon: ICON.hsearch,
                        meta: "聊天 · 任务 · 人员 · 文件",
                        run: () => openView({ kind: "panel", panel: "search" }),
                      },
                      {
                        label: "飞书提问",
                        icon: ICON.feishu2,
                        meta: "未绑定",
                        run: () => openView({ kind: "panel", panel: "feishu" }),
                      },
                      {
                        label: "愿景导图",
                        icon: ICON.vision,
                        meta: "六条线",
                        run: () => openView({ kind: "panel", panel: "vision" }),
                      },
                      {
                        label: "验收与争议",
                        icon: ICON.disputes,
                        meta: verifying ? `等验收 ${verifying}` : "",
                        run: () =>
                          openView({ kind: "panel", panel: "disputes" }),
                      },
                    ],
                    [
                      {
                        label: "自动更新",
                        icon: ICON.refresh,
                        meta: auto ? "开" : "关",
                        run: () => setAuto((v) => !v),
                      },
                      {
                        label: refresh.isPending ? "正在刷新…" : "刷新看看",
                        icon: ICON.refresh,
                        run: () => {
                          live.refetch();
                          routesQ.refetch();
                          refresh.mutate();
                        },
                      },
                    ],
                  ]}
                />
              </div>
            ) : view.kind === "sites" ? (
              <div key="sites" className="obs-panel">
                <SitesPage
                  snap={snap}
                  bots={bots.filter((b) => !isHidden(b))}
                  fnOrder={fnOrder}
                  tab={sitesTab}
                  setTab={setSitesTab}
                  query={sitesQuery}
                  setQuery={setSitesQuery}
                  open={sitesOpen}
                  setOpen={setSitesOpen}
                  onTasks={() => openView({ kind: "tasks" })}
                  onComposeLine={(name) =>
                    composeToChief(`【站点「${name}」】`)
                  }
                  onOpenRoom={openRoom}
                />
              </div>
            ) : view.kind === "panel" ? (
              <div key={view.panel} className="obs-panel">
                {view.panel === "honors" && (
                  <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><HonorsPanel
                    snap={snap}
                    bots={bots}
                    chief={chief}
                    awards={awards}
                    score={scoreMeta}
                    onBot={openBot}
                  /></Suspense></ChunkBoundary>
                )}
                {view.panel === "disputes" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><DisputesPanel snap={snap} onBot={openBot} /></Suspense></ChunkBoundary>}
                {(view.panel === "replay"||view.panel==="events")&&<SharedApprovedView label="以前的情况与事件流" initial={view.panel} items={[{id:"replay",label:"以前的情况",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><ReplayPanel snap={snap} history={live.data?.history??[]} onBot={openBot}/></Suspense></ChunkBoundary>},{id:"events",label:"事件流",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><EventsPanel/></Suspense></ChunkBoundary>}]}/>}
                {view.panel === "vision" && <VisionPanel snap={snap} bots={bots} />}
                {(view.panel === "platforms"||view.panel==="eval"||view.panel==="budget")&&<SharedApprovedView label="平台、评测榜与费用" initial={view.panel} items={[{id:"platforms",label:"平台",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><PlatformsPanel bots={bots} snap={snap}/></Suspense></ChunkBoundary>},{id:"eval",label:"评测榜",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><EvalPanel snap={snap} bots={bots}/></Suspense></ChunkBoundary>},{id:"budget",label:"费用",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><BudgetPanel
                    snap={snap}
                    history={live.data?.history ?? []}
                    refreshing={refresh.isPending}
                    onRefreshCosts={() => {
                      refresh.mutate();
                      quickAsk(
                        "刷新费用和额度数据。",
                      );
                    }}
                  /></Suspense></ChunkBoundary>}]}/>}
                {view.panel === "templates" && (<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><TemplatesPanel
                    onUse={useTemplate}
                    targetLabel={templateRoom ? `「${templateRoom.title}」` : `跟${chiefDisplay}的聊天`}
                  /></Suspense></ChunkBoundary>)}
                {view.panel === "daily" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><DailyPanel/></Suspense></ChunkBoundary>}
                {view.panel === "archlog" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><ArchLogPanel/></Suspense></ChunkBoundary>}
                {(view.panel === "memory"||view.panel==="memaudit")&&<SharedApprovedView label="记忆时间线与记忆审计" initial={view.panel} items={[{id:"memory",label:"记忆时间线",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><MemoryPanel/></Suspense></ChunkBoundary>},{id:"memaudit",label:"记忆审计",content:<ChunkBoundary><Suspense fallback={<ChunkFallback/>}><MemoryAuditPanel/></Suspense></ChunkBoundary>}]}/>}
                {view.panel === "skills" && <SkillsPanel onAsk={quickAsk} />}
                
                {view.panel === "browser" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><BrowserPanel snap={snap} bots={bots.filter((b) => !isHidden(b))}/></Suspense></ChunkBoundary>}
                {view.panel === "acp" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><AcpPanel snap={snap}/></Suspense></ChunkBoundary>}
                {view.panel === "files" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><FilesPanel bots={bots.filter((b) => !isHidden(b))} snap={snap}/></Suspense></ChunkBoundary>}
                
                
                {view.panel === "remote" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><RemotePanel/></Suspense></ChunkBoundary>}
                {view.panel === "realtime" && (
                  <RealtimeSearchPanel
                    data={realtime}
                    onRefresh={() => realtimeQ.refetch()}
                    refreshing={realtimeQ.isFetching}
                  />
                )}
                {view.panel === "sansheng" && (
                  <><GoalEntry resources snapshot={sansheng}/><SanshengPanel data={sansheng}
                    onRefresh={() => sanshengQ.refetch()}
                    refreshing={sanshengQ.isFetching} /></>
                )}
                {view.panel === "dashboard" && (
                  <ChunkBoundary><Suspense fallback={<ChunkFallback/>}>
                    <DashboardPanel data={dashboard}
                      onRefresh={() => dashboardQ.refetch()}
                      refreshing={dashboardQ.isFetching}
                      onOrder={quickAsk} />
                  </Suspense></ChunkBoundary>
                )}
                {view.panel === "search" && <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><SearchPanel onJump={jumpToHit}/></Suspense></ChunkBoundary>}
                {view.panel === "feishu" && (
                  <FeishuPanel bots={bots} chiefName={chiefDisplay} />
                )}
                
              </div>
            ) : null}
            {routesQ.data?.modelNote && view.kind === "bot" && !chiefChat && (
              <p className="mt-8 text-xs leading-5 text-[var(--faint)]">{cleanRecordText(routesQ.data.modelNote)}</p>
            )}
          </div>
        </div>

        {awayFromBottom && snap && (chiefChat || view.kind === "room" || view.kind === "bot" || view.kind === "group") && (
          <button
            type="button"
            aria-label={newBelow ? "有新消息，回到底部看" : "回到底部"}
            onClick={scrollToBottom}
            className={`mist-strong obs-item absolute right-4 z-20 grid h-12 w-12 place-items-center rounded-full text-[var(--text)] ${
              view.kind === "room" ? "bottom-28" : chiefChat ? "bottom-24" : "bottom-24 md:bottom-32"
            }`}
          >
            <Icon d={ICON.chevDown} size={20} />
            {newBelow && (
              <span aria-hidden="true" className="live-dot absolute right-1 top-1 h-2.5 w-2.5 rounded-full border-2 border-[var(--surface)] bg-[var(--green)]" />
            )}
          </button>
        )}

        {view.kind !== "panel" && view.kind !== "fleet" && view.kind !== "room" && view.kind !== "profile" && snap && (
          <div
            className={`shrink-0 px-3 sm:px-4 ${chatSurface ? "bg-[var(--chat-bg)]" : ""} ${
              view.kind === "chat" || view.kind === "bot" || view.kind === "group"
                ? fullChat
                  ? "pb-safe"
                  : ""
                : "hidden"
            }`}
          >
            <div className="relative mx-auto w-full max-w-[768px] pb-3 pt-1">
              {quickOpen && (
                <div ref={quickPanelRef} data-collapse-panel className="obs-item absolute bottom-full left-0 right-0 mb-2 grid grid-cols-5 gap-1.5 rounded-[24px] border border-[var(--chat-line)] bg-[var(--chat-bg)] p-2 shadow-lg">
                  {(
                    [
                      {
                        label: "刷新",
                        icon: ICON.refresh,
                        run: () => {
                          live.refetch();
                          routesQ.refetch();
                          refresh.mutate();
                        },
                      },
                      {
                        label: "派活",
                        icon: ICON.branch,
                        run: () => {
                          setComposerMode("send");
                          setComposer("派个活：");
                          requestAnimationFrame(() =>
                            composerRef.current?.focus(),
                          );
                        },
                      },
                      {
                        label: "查预算",
                        icon: ICON.wallet,
                        run: () => openView({ kind: "panel", panel: "budget" }),
                      },
                      {
                        label: composerMode === "search" ? "说话" : "找话",
                        icon: ICON.search,
                        run: () => {
                          setComposerMode((m) => (m === "send" ? "search" : "send"));
                          setComposerError("");
                        },
                      },
                      {
                        label: "看制度",
                        icon: ICON.list,
                        run: () => {
                          openView({ kind: "chat" });
                          setTimeout(() => {
                            document
                              .querySelector<HTMLButtonElement>(
                                '[aria-label="点开看工程制度板块"]',
                              )
                              ?.click();
                            document
                              .getElementById("hook-institution")
                              ?.scrollIntoView({
                                behavior: "smooth",
                                block: "start",
                              });
                          }, 80);
                        },
                      },
                    ] as const
                  ).map((item) => (
                    <button
                      key={item.label}
                      type="button"
                      aria-label={item.label}
                      onClick={() => {
                        returnFocusIfInside(quickBtnRef.current, quickPanelRef.current);
                        setQuickOpen(false);
                        item.run();
                      }}
                      className="flex min-h-[56px] flex-col items-center justify-center gap-1 rounded-xl bg-[var(--bubble-other)] px-1 py-2 text-[13px] font-medium text-[var(--text)]"
                    >
                      <Icon d={item.icon} size={19} />
                      {item.label}
                    </button>
                  ))}
                </div>
              )}
              {atQuery !== null && atMatches.length > 0 && (
                <div className="obs-item absolute bottom-full left-0 right-0 mb-2 overflow-hidden rounded-[24px] bg-[var(--surface)] shadow-lg">
                  {atMatches.map((b) => (
                    <button
                      key={b.name}
                      type="button"
                      aria-label={`打开 ${displayName(b.name)} 的对话`}
                      onClick={() => {
                        setComposer("");
                        setSearchText("");
                        openSingle(b);
                      }}
                      className="flex min-h-[52px] w-full items-center gap-2.5 px-3 py-2 text-left hover:bg-[var(--surface-alt)]"
                    >
                      <Avatar name={b.name} running={b.running} chief={b.name === chief?.name} size={40} />
                      <span className="min-w-0 flex-1 truncate text-sm font-medium">{displayName(b.name)}</span>
                      <span className="shrink-0 text-xs text-[var(--dim)]">
                        做{fnLabel(b.fn)}这块
                      </span>
                    </button>
                  ))}
                </div>
              )}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const first = atMatches[0];
                  if (atQuery !== null && first) {
                    setComposer("");
                    setSearchText("");
                    openSingle(first);
                  } else if (composerMode === "send") {
                    doSend();
                  }
                }}
                className="wx-composer flex min-h-[56px] items-end gap-1 border border-[var(--chat-line)] py-1.5 pl-1.5 pr-1.5"
              >
                <button
                  type="button"
                  ref={quickBtnRef}
                  aria-label={quickOpen ? "收起快捷功能" : "快捷功能：刷新、派活、找话、查预算、看制度"}
                  aria-expanded={quickOpen}
                  onClick={() => {
                    if (quickOpen) returnFocusIfInside(quickBtnRef.current, quickPanelRef.current);
                    setQuickOpen((v) => !v);
                  }}
                  className={`grid h-11 w-11 shrink-0 place-items-center rounded-full ${
                    quickOpen
                      ? "bg-[var(--bubble-me)] text-white"
                      : "text-[var(--dim)] hover:bg-[var(--bubble-other)]"
                  }`}
                >
                  <Icon d={ICON.plus} size={22} />
                </button>
                {composerMode === "search" && (
                  <button
                    type="button"
                    aria-label="回到说话"
                    onClick={() => {
                      setComposerMode("send");
                      setComposerError("");
                      requestAnimationFrame(() => composerRef.current?.focus());
                    }}
                    className="flex min-h-[44px] shrink-0 items-center rounded-full bg-[var(--bubble-me)] px-3.5 text-sm font-medium text-white"
                  >
                    说话
                  </button>
                )}
                {composerMode === "search" ? (
                  <input
                    {...FIELDS.getMessages.query}
                    type="search"
                    aria-label="找这条对话里的话，或输入 @ 找人"
                    placeholder={composerPlaceholder}
                    value={searchText}
                    onChange={(e) => setSearchText(e.target.value)}
                    className="min-w-0 flex-1 bg-transparent py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--chat-meta)]"
                  />
                ) : (
                  <textarea
                    {...FIELDS.sendMessage.text}
                    ref={composerRef}
                    rows={1}
                    aria-label={`跟${chiefDisplay}说话`}
                    placeholder={composerPlaceholder}
                    value={composer}
                    onChange={(e) => {
                      setComposer(e.target.value);
                      setComposerError("");
                      const el = e.target;
                      el.style.height = "auto";
                      el.style.height = `${Math.min(132, el.scrollHeight)}px`;
                    }}
                    onKeyDown={(e) => {
                      if (
                        e.key === "Enter" &&
                        !e.shiftKey &&
                        !e.nativeEvent.isComposing
                      ) {
                        e.preventDefault();
                        const first = atMatches[0];
                        if (atQuery !== null && first) {
                          setComposer("");
                          setSearchText("");
                          openSingle(first);
                        } else {
                          doSend();
                        }
                      }
                    }}
                    className="thin-scroll ph-center max-h-[132px] min-w-0 flex-1 resize-none bg-transparent py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--chat-meta)]"
                  />
                )}
                {searchText && composerMode === "search" && (
                  <button
                    type="button"
                    aria-label="清空过滤"
                    onClick={() => setSearchText("")}
                    className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--bubble-other)]"
                  >
                    <Icon d={ICON.x} size={15} />
                  </button>
                )}
                {composerMode === "send" && !composer.trim() && atQuery === null ? (
                  <button
                    type="button"
                    aria-label="语音输入"
                    onClick={() => {
                      setNotice("语音暂不可用，先打字发。");
                      setNoticeAction(null);
                    }}
                    className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--bubble-other)]"
                  >
                    <Icon d={ICON.mic} size={22} />
                  </button>
                ) : (
                  <button
                    type="submit"
                    aria-label={
                      atQuery !== null
                        ? "打开这个人"
                        : composerMode === "send"
                          ? `发给${chiefDisplay}`
                          : "找"
                    }
                    disabled={composerMode === "send" && sendMessage.isPending}
                    className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] text-white disabled:opacity-50"
                  >
                    <Icon d={ICON.up} size={19} />
                  </button>
                )}
              </form>
              {composerError && (
                <p role="alert" className="pt-1.5 text-center text-xs text-[var(--red)]">
                  {composerError}
                </p>
              )}
            </div>
          </div>
        )}
              </main>
        </div>
      </OneScreen.Fill>

      {notice && (
        <div className="shrink-0 border-t border-[var(--border)] bg-[var(--bg)] px-4">
          <div className="flex items-center gap-2 py-1.5">
            <p role="status" className="obs-item min-w-0 flex-1 text-sm leading-6 text-[var(--dim)]">
              {notice}
            </p>
            {noticeAction && (
              <button
                type="button"
                onClick={() => {
                  noticeAction.run();
                  setNotice("");
                  setNoticeAction(null);
                }}
                className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
              >
                {noticeAction.label}
              </button>
            )}
            <button
              type="button"
              aria-label="关闭提示"
              onClick={() => {
                setNotice("");
                setNoticeAction(null);
              }}
              className="grid h-12 w-12 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--surface-alt)] md:h-7 md:w-7"
            >
              <Icon d={ICON.x} size={13} />
            </button>
          </div>
        </div>
      )}

      {/* ---------- side big-type menu （照截图） ---------- */}
      {menuOpen && (
        <div
          ref={menuRef}
          className="mist-strong absolute inset-0 z-40 flex flex-col md:hidden"
          role="dialog"
          aria-label="菜单"
        >
          <div className="thin-scroll min-h-0 flex-1 overflow-y-auto px-7 pb-4 pt-14">
            <nav aria-label="大菜单" className="space-y-1">
              {(
                [
                  { label: "总览", icon: ICON.chat, run: () => openView({ kind: "chat" }) },
                  { label: "站点", icon: ICON.site, run: () => openView({ kind: "sites" }) },
                  { label: "任务", icon: ICON.tasks, run: () => openView({ kind: "tasks" }) },
                  {
                    label: "沟通",
                    icon: ICON.gate,
                    badge: decisionGates,
                    run: () => openView({ kind: "decision" }),
                  },
                  { label: "动态", icon: ICON.users, run: () => openView({ kind: "agents" }) },
                  { label: "更多", icon: ICON.gridDots, run: () => openView({ kind: "more" }) },
                ] as const
              ).map((item) => (
                <button
                  key={item.label}
                  type="button"
                  aria-label={item.label}
                  onClick={() => {
                    closeMenu();
                    item.run();
                  }}
                  className="flex min-h-[60px] w-full items-center gap-5 py-2 text-left text-[28px] font-semibold leading-9 text-[var(--text)]"
                >
                  <Icon d={item.icon} size={30} />
                  <span className="flex-1">{item.label}</span>
                  {"badge" in item && item.badge > 0 && (
                    <span className="rounded-full bg-[var(--primary)] px-2.5 py-0.5 text-[14px] font-semibold tabular-nums text-white">
                      {item.badge}
                    </span>
                  )}
                </button>
              ))}
            </nav>

            <p className="mt-9 text-[15px] font-medium text-[var(--dim)]">置顶</p>
            <div className="mt-1">
              {chief && (
                <button
                  type="button"
                  aria-label={`跟${chiefDisplay}聊天`}
                  onClick={() => {
                    closeMenu();
                    openChiefInbox();
                  }}
                  className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--text)]"
                >
                  <Avatar name={chief.name} running={chief.running} chief size={30} />
                  <span className="one-line min-w-0 flex-1">
                    {chiefDisplay}
                    <span className="ml-1.5 text-[13px] text-[var(--faint)]">总指挥</span>
                  </span>
                  {unreplied > 0 && (
                    <span className="rounded-full bg-[var(--primary)] px-2 py-0.5 text-[12px] font-semibold tabular-nums text-white">
                      {unreplied}
                    </span>
                  )}
                </button>
              )}
              {pinnedBots.map((b) => (
                <button
                  key={b.name}
                  type="button"
                  aria-label={`跟${displayName(b.name)}单聊`}
                  onClick={() => {
                    closeMenu();
                    openSingle(b);
                  }}
                  className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--text)]"
                >
                  <Avatar name={b.name} running={b.running} size={30} />
                  <span className="one-line min-w-0 flex-1">{displayName(b.name)}</span>
                </button>
              ))}
            </div>

            <p className="mt-8 text-[15px] font-medium text-[var(--dim)]">聊天</p>
            <div className="mt-1">
              {(roomsQ.data?.rooms ?? [])
                .filter((r) => r.lastAt)
                .sort((a, b) => (parseTime(b.lastAt) ?? 0) - (parseTime(a.lastAt) ?? 0))
                .slice(0, 6)
                .map((r) => (
                  <button
                    key={r.id}
                    type="button"
                    aria-label={`打开聊天 ${r.title}`}
                    onClick={() => {
                      closeMenu();
                      if (r.kind === "single" && chief && r.id === `single:${chief.name}`)
                        openChiefInbox();
                      else
                        openRoom({
                          id: r.id,
                          kind: r.kind,
                          title: r.title,
                          members: r.members,
                        });
                    }}
                    className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--text)]"
                  >
                    <span className="shrink-0 text-[var(--dim)]">
                      <Icon d={r.kind === "single" ? ICON.chat : ICON.users} size={22} />
                    </span>
                    <span className="one-line min-w-0 flex-1">{r.title}</span>
                    <span className="shrink-0 text-[13px] tabular-nums text-[var(--faint)]">
                      {listTimeLabel(r.lastAt)}
                    </span>
                  </button>
                ))}
              {(roomsQ.data?.rooms ?? []).filter((r) => r.lastAt).length === 0 && (
                <p className="py-2 text-[15px] text-[var(--dim)]">
                  还没有聊过，点下面新建跟总指挥说话。
                </p>
              )}
              <button
                type="button"
                aria-label="查看全部聊天"
                onClick={() => {
                  closeMenu();
                  openView({ kind: "chat" });
                }}
                className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--dim)]"
              >
                <span aria-hidden="true" className="grid w-[22px] place-items-center">
                  ▾
                </span>
                查看全部
              </button>
            </div>
          </div>
          <div className="flex shrink-0 items-center justify-between gap-3 px-5 pb-safe pt-2">
            <button
              type="button"
              aria-label="新建：跟总指挥派活"
              onClick={() => {
                closeMenu();
                composeToChief("派个活：");
              }}
              className="flex min-h-[56px] items-center gap-2 rounded-full bg-[var(--primary)] px-7 py-3 text-[17px] font-semibold text-white shadow-[0_10px_28px_-8px_rgba(154,75,39,0.45)]"
            >
              <Icon d={ICON.compose} size={20} />
              新建
            </button>
            <div className="flex items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--surface)] p-1.5 shadow-[0_6px_24px_-8px_rgba(0,0,0,0.18)]">
              <button
                type="button"
                aria-label="历史搜索"
                onClick={() => {
                  closeMenu();
                  openView({ kind: "panel", panel: "search" });
                }}
                className="grid h-12 w-12 place-items-center rounded-full text-[var(--text)] hover:bg-[var(--surface-alt)]"
              >
                <Icon d={ICON.search} size={22} />
              </button>
              <button
                type="button"
                aria-label="打开设置"
                onClick={() => {
                  closeMenu();
                  openView({ kind: "settings" });
                }}
                className="grid h-12 w-12 place-items-center rounded-full text-[var(--text)] hover:bg-[var(--surface-alt)]"
              >
                <Icon d={ICON.gear} size={22} />
              </button>
            </div>
          </div>
          <button
            type="button"
            aria-label="关闭菜单"
            onClick={closeMenu}
            className="float-btn absolute right-4 top-4"
          >
            <Icon d={ICON.x} size={20} />
          </button>
        </div>
      )}

      {/* ---------- phone: fixed bottom navigation, exactly 5 ---------- */}
      <div className={`relative z-30 shrink-0 pb-safe md:hidden ${fullChat ? "hidden" : ""}`}>
        <nav aria-label="主导航" className="tabbar mist">
          <div className="tabbar-grid">
            {(
              [
                {
                  id: "chat",
                  label: "总览",
                  icon: ICON.tabChat,
                  active: mobileOpen && (view.kind === "chat" || view.kind === "room" || chiefChat),
                  badge: unreplied,
                  run: () => openView({ kind: "chat" }),
                },
                {
                  id: "decision",
                  label: "沟通",
                  icon: ICON.tabGate,
                  active: mobileOpen && view.kind === "decision",
                  badge: decisionGates,
                  run: () => openView({ kind: "decision" }),
                },
                {
                  id: "tasks",
                  label: "任务",
                  icon: ICON.tabTasks,
                  active: mobileOpen && (view.kind === "tasks" || view.kind === "task"),
                  badge: openTasks,
                  run: () => openView({ kind: "tasks" }),
                },
                {
                  id: "agents",
                  label: "动态",
                  icon: ICON.tabAgents,
                  active: mobileOpen && (view.kind === "agents" || view.kind === "bot" || view.kind === "profile"),
                  badge: 0,
                  run: () => openView({ kind: "agents" }),
                },
                {
                  id: "more",
                  label: "更多",
                  icon: ICON.tabMore,
                  active:
                    mobileOpen &&
                    (view.kind === "more" ||
                      view.kind === "more-group" ||
                      view.kind === "settings" ||
                      view.kind === "sites" ||
                      view.kind === "panel" ||
                      view.kind === "group" ||
                      view.kind === "fleet" ||
                      view.kind === "orchestration"),
                  badge: verifying,
                  run: () => openView({ kind: "more" }),
                },
              ] as const
            ).map((tab, ti, all) => (
              <button
                key={tab.id}
                type="button"
                aria-label={tab.label}
                aria-current={tab.active || undefined}
                onClick={tab.run}
                data-on={tab.active || undefined}
                className="tab-btn"
              >
                {ti === 0 && (
                  <span
                    aria-hidden="true"
                    className="tab-slider"
                    style={{
                      "--ti": all.findIndex((t) => t.active),
                      opacity: all.some((t) => t.active) ? 1 : 0,
                    } as React.CSSProperties}
                  />
                )}
                <span className="tab-inner">
                  <span
                    className="tab-ico"
                  >
                    <TabIcon name={tab.icon} size={24} />
                    {tab.badge > 0 && (
                      <span key={tab.badge} className="tab-badge">
                        {tab.badge}
                      </span>
                    )}
                  </span>
                  <span
                    className="tab-label"
                  >
                    {tab.label}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </nav>
      </div>
    </OneScreen>
    </MsgActionsContext.Provider>
    </DecisionsContext.Provider>
    </PrefsContext.Provider>
  );
}
