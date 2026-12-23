// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 60–424 行。
import { normalizeGoalRuntime } from "../goalRuntimePolicy";
import { ageText, ApprovedDetail, ApprovedTabs, Avatar, BottomSearch, CapBar, cleanRecordText, clockText, clusterGroups, clusterRoomRef, ContextWaterLine, CopyPathRow, CostLiveCard, DetailLine, effortText, EvolutionSection, ExpandableText, fmtTokens, fnLabel, FreshLine, GitSection, gitShort, HomePageRow, HomeSubpage, humanizeLog, Icon, ICON, IndexReminderCard, KindChip, LINES, listTimeLabel, LiveFreshLine, memberInput, modelText, MsgActionsContext, newRoomMsgId, parseTime, plainTaskTitle, Plaque, platformOf, platformTag, quotaWindows, type RoomRef, RT_KIND, rtChecked, rtStatus, sessionAgentLabel, shortModel, showTimeDivider, singleRoomRef, STATUS_LABEL, StatusDot, taskGroup, TierTag, useNow, useStickToBottom, waitedLong, WaterLine } from "./index";
import { api, type ApiResponse, BottomSheet, Component, createContext, DS_MAIN_LOOK, DS_MASK_ID, dsCharacterMarkup, dsFnv1a, DsLiveMark, dsLookOf, dsShapeId, dsShapeOf, lazy, PLACEHOLDER_FIELDS, type ReactNode, Suspense, useContext } from "./externals";

// 分包（2026-12-18）：RecordSearch/WorkLens/GoalRuntimePanel 按需加载，
// 首屏不背；ChunkBoundary 包全部 lazy 入口，chunk 下载失败只伤该面板、
// 显示「这一页没下载下来+重试」。重试必须整页刷新：React.lazy 缓存已
// reject 的 import，只清 err 重挂永远再抛错（死钮）；reload 拿新 index，
// 旧 hash 404 靠此恢复。h 为等高占位实高（不叠 py 撑高），mb-3 对齐
// 被占位组件的下边距（如 WorkLensTabs 实高 49 + margin 12）。
export class ChunkBoundary extends Component<{children:ReactNode;h?:number},{err:boolean}>{
 state={err:false}; static getDerivedStateFromError(){return{err:true}}
 render(){return this.state.err?<p style={this.props.h?{height:this.props.h}:undefined} className={this.props.h?"grp mb-3 flex items-center px-5 text-[14px]":"grp flex flex-wrap items-center px-5 py-4 text-[14px]"}>这一页没下载下来，<button type="button" className="min-h-[48px] px-4" onClick={()=>location.reload()}>重试</button></p>:this.props.children}
}
export const ChunkFallback=({h}:{h?:number})=><div aria-busy="true" style={h?{height:h}:{minHeight:120}} className={h?"grp mb-3 flex items-center px-5 text-[14px] text-[var(--dim)]":"grp px-5 py-4 text-[14px] text-[var(--dim)]"}>正在打开…</div>;
export const RecordSearch = lazy(()=>import("../ui/RecordSearch").then(m=>({default:m.RecordSearch})));
export const WorkLens = lazy(()=>import("../ui/WorkLens").then(m=>({default:m.WorkLens})));
// WorkLensTabs 与 WorkLens 同模块同 chunk，保留 lazy：改静态导入会把
// WorkLens+work-lens.css 拉回主包；同 chunk 不产生额外请求。
export const WorkLensTabs = lazy(()=>import("../ui/WorkLens").then(m=>({default:m.WorkLensTabs})));
// 组织快照已静态使用同一归一函数，避免再请求只转出该函数的空包。
export const GoalRuntimePanel = lazy(() => import("../ui/GoalRuntimePanel").then(m => ({
  default: ({value, generatedAt}: {value: unknown; generatedAt: unknown}) =>
    <m.GoalRuntimePanel runtime={normalizeGoalRuntime(value, generatedAt)} />,
})));
// MarkdownText 只在会话/决策/编排等非首屏出现：懒加载，下载中先按原文
// 占位（同 msg-prose 容器；非等高，原文含 markdown 语法符号，渲染后
// 标题/列表/代码块高度会变），失败走 ChunkBoundary 重试，不伤整页。
export const MarkdownTextLazy = lazy(()=>import("../markdown").then(m=>({default:m.MarkdownText})));
export function MarkdownText({text,dim}:{text:string;dim?:boolean}){
 return <ChunkBoundary><Suspense fallback={<div aria-busy="true" className={`msg-prose min-w-0 ${dim?"msg-prose-dim":""}`}><p className="whitespace-pre-wrap break-words">{text}</p></div>}><MarkdownTextLazy text={text} dim={dim}/></Suspense></ChunkBoundary>;
}
export const GoalControls = lazy(()=>import("../GoalControls"));
// 架构优化（2026-12-15）：重面板按需加载，首屏不背仪表盘+虚拟列表代码，
// 点开「数据仪表盘」才下这一包（构建产物单独 chunk，可验）。
export const DashboardPanel = lazy(() =>
  import("../dashboard").then((m) => ({ default: m.DashboardPanel })));
// 按页懒拆（大规模8）：架构日志/事件流/记忆审计/远程直连点开才下
// MiscPanels chunk；共享小件注入 deps，面板逻辑 UI 原样。
// 保持面板的完整依赖接口。只有用到的面板才加载这三个组件。
const FileTransferSection = lazy(() => import("./chunk33-screenshot-ask").then(m => ({ default: m.FileTransferSection })));
const ScreenshotAsk = lazy(() => import("./chunk33-screenshot-ask").then(m => ({ default: m.ScreenshotAsk })));
const BrowserExecutionReplay = lazy(() => import("./chunk29-browser-execution-replay").then(m => ({ default: m.BrowserExecutionReplay })));
export const miscDeps = () => ({ FileTransferSection, ScreenshotAsk, BrowserExecutionReplay, ApprovedTabs, ApprovedDetail, HomeSubpage, FreshLine, CopyPathRow, Icon, DetailLine, IndexReminderCard, usePrefsCtx, BottomSheet, humanizeLog, newRoomMsgId, listTimeLabel, clockText, cleanRecordText });
export const ArchLogPanel = lazy(()=>import("../pages/MiscPanels").then(m=>({default:()=><m.ArchLogPanel deps={miscDeps()}/>})));
export const EventsPanel = lazy(()=>import("../pages/MiscPanels").then(m=>({default:()=><m.EventsPanel deps={miscDeps()}/>})));
export const MemoryAuditPanel = lazy(()=>import("../pages/MiscPanels").then(m=>({default:()=><m.MemoryAuditPanel deps={miscDeps()}/>})));
export const RemotePanel = lazy(()=>import("../pages/MiscPanels").then(m=>({default:m.RemotePanel})));
export const MemoryPanel = lazy(()=>import("../pages/MiscPanels").then(m=>({default:()=><m.MemoryPanel deps={miscDeps()}/>})));
export const TemplatesPanel = lazy(()=>import("../pages/OutputPanels").then(m=>({default:(props:any)=><m.TemplatesPanel deps={miscDeps()} {...props}/>})));
export const DailyPanel = lazy(()=>import("../pages/OutputPanels").then(m=>({default:()=><m.DailyPanel deps={miscDeps()}/>})));
export const SearchPanel = lazy(()=>import("../pages/OutputPanels").then(m=>({default:(props:any)=><m.SearchPanel deps={miscDeps()} {...props}/>})));
// 专属部件与页面并行下载，其他面板不需要文件传输或浏览器回放。
export const FilesPanel = lazy(() => Promise.all([
  import("../pages/AccessPanels"), import("./chunk33-screenshot-ask"),
]).then(([m, { FileTransferSection }]) => ({
  default: (props: Omit<React.ComponentProps<typeof m.FilesPanel>, "deps">) => <m.FilesPanel deps={{ ...miscDeps(), FileTransferSection }} {...props} />,
})));
export const BrowserPanel = lazy(() => Promise.all([
  import("../pages/AccessPanels"), import("./chunk33-screenshot-ask"), import("./chunk29-browser-execution-replay"),
]).then(([m, { ScreenshotAsk }, { BrowserExecutionReplay }]) => ({
  default: (props: Omit<React.ComponentProps<typeof m.BrowserPanel>, "deps">) => <m.BrowserPanel deps={{ ...miscDeps(), ScreenshotAsk, BrowserExecutionReplay }} {...props} />,
})));
export const AcpPanel = lazy(()=>import("../pages/AccessPanels").then(m=>({default:(props:any)=><m.AcpPanel deps={miscDeps()} {...props}/>})));
// 按页懒拆（大规模16）：奖惩榜/争议/回放点开才下 HonorsPanels chunk。
const honorsDeps = ({ActivityRow, MessageRow}: typeof import("./chunk06-activity-row")) => ({ ActivityRow, MessageRow, Avatar, Icon, KindChip, ApprovedTabs, ApprovedDetail, usePrefsCtx, fnLabel, clockText, cleanRecordText, humanizeLog, CapBar, ExpandableText, BottomSheet, EvolutionSection, TierTag, parseTime, ageText, plainTaskTitle });
const loadHonors = () => Promise.all([import("../pages/HonorsPanels"), import("./chunk06-activity-row")]);
export const HonorsPanel = lazy(() => loadHonors().then(([m, rows]) => ({
  default: (props: Omit<React.ComponentProps<typeof m.HonorsPanel>, "deps">) => <m.HonorsPanel deps={honorsDeps(rows)} {...props} />,
})));
export const DisputesPanel = lazy(() => loadHonors().then(([m, rows]) => ({
  default: (props: Omit<React.ComponentProps<typeof m.DisputesPanel>, "deps">) => <m.DisputesPanel deps={honorsDeps(rows)} {...props} />,
})));
export const ReplayPanel = lazy(() => loadHonors().then(([m, rows]) => ({
  default: (props: Omit<React.ComponentProps<typeof m.ReplayPanel>, "deps">) => <m.ReplayPanel deps={honorsDeps(rows)} {...props} />,
})));
// 按页懒拆（大规模23）：平台/评测榜/费用点开才下 ResourcePanels chunk。
export const resourceDeps = () => ({ ApprovedDetail, ApprovedTabs, BottomSheet, CostLiveCard, DetailLine, FreshLine, HomeSubpage, Icon, ICON, LiveFreshLine, Plaque, clockText, fmtTokens, fnLabel, listTimeLabel, parseTime, platformOf, shortModel, useNow, usePrefsCtx, quotaWindows });
export const PlatformsPanel = lazy(()=>import("../pages/ResourcePanels").then(m=>({default:(props:any)=><m.PlatformsPanel deps={resourceDeps()} {...props}/>})));
export const BudgetPanel = lazy(()=>import("../pages/ResourcePanels").then(m=>({default:(props:any)=><m.BudgetPanel deps={resourceDeps()} {...props}/>})));
export const EvalPanel = lazy(()=>import("../pages/ResourcePanels").then(m=>({default:(props:any)=><m.EvalPanel deps={resourceDeps()} {...props}/>})));
// 按页懒拆（大规模25）：群聊详情/档案/技能库/三省/实时搜查/飞书/愿景/
// 全景/设置/站点点开才下各自 chunk；入口在定义处包 ChunkBoundary+
// Suspense，chunk 下载失败只伤该页、显示「这一页没下载下来+重试」。
const roomDeps = ({ChatBubble, ChatTimeDivider}: typeof import("./chunk05-long-press-menu")) => ({ ChatBubble, ChatTimeDivider, Avatar, BottomSheet, ICON, Icon, MsgActionsContext, STATUS_LABEL, cleanRecordText, clockText, clusterGroups, fnLabel, memberInput, newRoomMsgId, plainTaskTitle, platformTag, showTimeDivider, singleRoomRef, usePrefsCtx, useStickToBottom, waitedLong });
export const RoomViewChunk = lazy(()=>Promise.all([import("../pages/RoomPanels"), import("./chunk05-long-press-menu")]).then(([m, chat])=>({default:(props:React.ComponentProps<typeof m.RoomView>)=><m.RoomView deps={roomDeps(chat)} {...props}/>})));
export const RoomView = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><RoomViewChunk {...props}/></Suspense></ChunkBoundary>;
export const profileDeps = () => ({ ApprovedTabs, Avatar, ContextWaterLine, HomePageRow, HomeSubpage, Icon, StatusDot, STATUS_LABEL, TierTag, WaterLine, cleanRecordText, effortText, fnLabel, listTimeLabel, modelText, parseTime, plainTaskTitle, platformOf, platformTag, sessionAgentLabel, usePrefsCtx });
export const ProfilePageChunk = lazy(()=>import("../pages/ProfilePanels").then(m=>({default:(props:any)=><m.ProfilePage deps={profileDeps()} {...props}/>})));
export const ProfilePage = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><ProfilePageChunk {...props}/></Suspense></ChunkBoundary>;
export const SkillsPanelChunk = lazy(()=>import("../pages/ProfilePanels").then(m=>({default:(props:any)=><m.SkillsPanel deps={profileDeps()} {...props}/>})));
export const SkillsPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><SkillsPanelChunk {...props}/></Suspense></ChunkBoundary>;
export const moreDeps = () => ({ ApprovedTabs, Avatar, BottomSearch, DetailLine, GitSection, HomeSubpage, ICON, Icon, LINES, RT_KIND, cleanRecordText, clusterGroups, clusterRoomRef, fnLabel, gitShort, listTimeLabel, openGates, parseTime, plainTaskTitle, platformOf, rtChecked, rtStatus, shortModel, taskGroup, useDecisionsCtx, useNow, usePrefsCtx });
export const SanshengPanelChunk = lazy(()=>import("../pages/MorePanels").then(m=>({default:(props:any)=><m.SanshengPanel deps={moreDeps()} {...props}/>})));
export const SanshengPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><SanshengPanelChunk {...props}/></Suspense></ChunkBoundary>;
export const RealtimeSearchPanelChunk = lazy(()=>import("../pages/MorePanels").then(m=>({default:(props:any)=><m.RealtimeSearchPanel deps={moreDeps()} {...props}/>})));
export const RealtimeSearchPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><RealtimeSearchPanelChunk {...props}/></Suspense></ChunkBoundary>;
export const FeishuPanelChunk = lazy(()=>import("../pages/MorePanels").then(m=>({default:(props:any)=><m.FeishuPanel deps={moreDeps()} {...props}/>})));
export const FeishuPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><FeishuPanelChunk {...props}/></Suspense></ChunkBoundary>;
export const VisionMapChunk = lazy(()=>import("../pages/MorePanels").then(m=>({default:(props:any)=><m.VisionMap deps={moreDeps()} {...props}/>})));
export const VisionMap = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><VisionMapChunk {...props}/></Suspense></ChunkBoundary>;
export const VisionPanelChunk = lazy(()=>import("../pages/MorePanels").then(m=>({default:(props:any)=><m.VisionPanel deps={moreDeps()} {...props}/>})));
export const VisionPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><VisionPanelChunk {...props}/></Suspense></ChunkBoundary>;
export const FleetPanelChunk = lazy(()=>import("../pages/MorePanels").then(m=>({default:(props:any)=><m.FleetPanel deps={moreDeps()} {...props}/>})));
export const FleetPanel = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><FleetPanelChunk {...props}/></Suspense></ChunkBoundary>;
export const SettingsPageChunk = lazy(()=>import("../pages/MorePanels").then(m=>({default:(props:any)=><m.SettingsPage deps={moreDeps()} {...props}/>})));
export const SettingsPage = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><SettingsPageChunk {...props}/></Suspense></ChunkBoundary>;
export const SitesPageChunk = lazy(()=>import("../pages/MorePanels").then(m=>({default:(props:any)=><m.SitesPage deps={moreDeps()} {...props}/>})));
export const SitesPage = (props:any)=><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><SitesPageChunk {...props}/></Suspense></ChunkBoundary>;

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
    void import("../addons/quick-navigation.css")
      .then(() => import("../addons/quick-navigation.js"))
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

export type DsLook = { shape: string; color: string };
export type DsEngine = { pet: (on: boolean, dir?: number) => void; poke: () => void };
export type DsLiveMarkInstance = {
  update: (next: Record<string, unknown>) => void;
  act: (fn: (engine: DsEngine) => void) => void;
  destroy: () => void;
};
export const MAIN_LOOK = DS_MAIN_LOOK as DsLook;
export const MASK_ID = DS_MASK_ID as string;
export const characterMarkup = dsCharacterMarkup as (shape: string, color: string) => string;
export const lookOf = dsLookOf as (bot: { id: string }) => DsLook;
export const fnv1a = dsFnv1a as (text: string) => number;
export const shapeId = dsShapeId as (id: string) => string;
export const shapeOf = dsShapeOf as (id: string) => unknown;
export const LiveMark = DsLiveMark as new (
  node: HTMLElement,
  opts: Record<string, unknown>,
) => DsLiveMarkInstance;

export const FIELDS = PLACEHOLDER_FIELDS;

// DS-Bot layout, Codex/ChatGPT skin: every workstation is its own bot
// (long-lived identity, one continuous conversation), the chief is the
// pinned Main Bot, and the group chat is the real comms stream. Tasks /
// disputes / replay / budget live as quiet panels, not a tab wall.

export type Live = ApiResponse<typeof api, "getLiveState">;
export type Snapshot = NonNullable<Live["snapshot"]>;
export type Task = Snapshot["tasks"][number];
export type Status = Task["status"];
export type Message = Snapshot["messages"][number];
export type HistoryPoint = Live["history"][number];
// 任务链未接通且任务表为空：件数一律明标未接通，不许把 0 当真数、
// 不许拿在干人数/会话数冒充任务件数（刑部审加速前端11条件2）。
export const tasksUnwiredOf = (snap: Snapshot) =>
  !!snap.dataStatus?.tasksNote && snap.tasks.length === 0;
export type Routes = ApiResponse<typeof api, "getRoutes">;
export type InboxData = ApiResponse<typeof api, "getInbox">;
export type InboxMessage = InboxData["messages"][number];

export type Panel = "events" | "memaudit" | "remote" | "honors" | "vision" | "platforms" | "disputes" | "replay" | "budget" | "templates" | "daily" | "search" | "feishu" | "archlog" | "memory" | "skills" | "eval" | "browser" | "acp" | "files" | "realtime" | "sansheng" | "dashboard";
export const MORE_GROUPS = [
  { label: "看板", meta: "状态与资源", icon: "chart", ids: ["honors", "vision", "platforms", "disputes", "replay", "budget"] },
  { label: "产出", meta: "记录与产出", icon: "tmpl", ids: ["templates", "daily", "search", "archlog"] },
  { label: "记忆与技能", meta: "长期记忆与能力", icon: "clock", ids: ["memory", "skills", "eval", "memaudit"] },
  { label: "接入与文件", meta: "外部接入与文件", icon: "folder", ids: ["feishu", "browser", "acp", "files", "events", "remote"] },
] as const;
export type MoreGroup = (typeof MORE_GROUPS)[number]["label"];
export type View =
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

export const ROUTE_OWNER_STATE_KEY = "__engineeringConsoleOwner";
export const ROUTE_VIEW_STATE_KEY = "__engineeringConsoleView";
export const routeViewKey = (route: View): string => {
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

export type Bot = {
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
export function ActivityEvidenceSection({ items, limit = 8 }: { items: Bot[]; limit?: number }) {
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
export type BotPref = {
  displayName: string;
  note: string;
  pinned: boolean;
  hidden: boolean;
  order: number | null;
};
export type Prefs = {
  title: string;
  density: "compact" | "cozy";
  fontScale: "s" | "m" | "l";
  bots: Record<string, BotPref>;
};
export const DEFAULT_PREFS: Prefs = { title: "", density: "cozy", fontScale: "m", bots: {} };
export const EMPTY_BOT_PREF: BotPref = {
  displayName: "",
  note: "",
  pinned: false,
  hidden: false,
  order: null,
};

export type PrefsCtx = {
  prefs: Prefs;
  displayName: (name: string) => string;
  noteOf: (name: string) => string;
};
export const PrefsContext = createContext<PrefsCtx>({
  prefs: DEFAULT_PREFS,
  displayName: (name) => name,
  noteOf: () => "",
});
export const usePrefsCtx = () => useContext(PrefsContext);

// 待我定 decisions she already tapped — every card kind (task gate,
// 等拍板待办， quota alert, Orca gate, index reminder) stores its
// choice server-side the moment she taps, under a stable key, so the
// card disappears at once and never comes back on return, reload, or
// snapshot refresh. `hidden` is every decided key (all counts use it,
// so choosing a card drops the count immediately); `cardHidden` is
// the same minus the card she just tapped, which lingers a few
// seconds showing 已定 + 撤销 before joining the hidden set.
export type DecisionEntry = { option: string; decidedAt: string };
export type DecideArgs = {
  key: string;
  title: string;
  option: string;
  messageText?: string;
};
export type UndoArgs = DecideArgs & { altKeys?: string[] };
export type DecisionsCtx = {
  hidden: ReadonlySet<string>;
  cardHidden: ReadonlySet<string>;
  decided: ReadonlyMap<string, DecisionEntry>;
  justDecided: Readonly<Record<string, string>>;
  decide: (args: DecideArgs) => Promise<void>;
  undo: (args: UndoArgs) => Promise<void>;
};
export const DecisionsContext = createContext<DecisionsCtx>({
  hidden: new Set(),
  cardHidden: new Set(),
  decided: new Map(),
  justDecided: {},
  decide: async () => {},
  undo: async () => {},
});
export const useDecisionsCtx = () => useContext(DecisionsContext);
export const openGates = (tasks: Task[], hidden: ReadonlySet<string>) =>
  tasks.filter((t) => t.status === "待拍板" && !hidden.has(t.id));

// Stable decision keys per card kind (server stores them verbatim).
export const infraDecisionKey = (title: string) => `infra:${title}`;
export const quotaDecisionKey = (w: { key: string }) => `quota:${w.key}`;
export const quotaAltKey = (providerLabel: string, windowLabel: string) =>
  `quota-label:${providerLabel} ${windowLabel}`;
export const orcaDecisionKey = (id: string) => `orca:${id}`;
export const orcaAltKey = (question: string) => `orca-q:${question.trim()}`;
export const INDEX_DECISION_KEY = "index-reminder:example";

// A quota decision holds for its window only: once the window resets
// (reset time passed, or a full window length since she decided when
// no reset time is known) the alert may come back if still low.
export function quotaDecisionActive(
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
export function quotaWindowDecided(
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
export function orcaGateDecided(
  g: { id: string; question: string },
  hidden: ReadonlySet<string>,
): boolean {
  return hidden.has(orcaDecisionKey(g.id)) || hidden.has(orcaAltKey(g.question));
}
