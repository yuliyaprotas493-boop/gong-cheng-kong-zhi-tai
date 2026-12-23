import type { GoalFocus } from "../ui/GoalBrief";
import { ageText, ChunkBoundary, ChunkFallback, GoalControls, GoalRuntimePanel, HomePageRow, HomeSubpage, listTimeLabel, parseTime } from "./index";
import { Suspense, useState } from "./externals";

// ---------- 实时搜查（realtime_watch 状态） ----------
// 数据来自后端 realtime_search.py 读 realtime_watch 的账本后写出的快照；
// 「谁在干」放摘要卡，「更多 → 实时搜查」放全部源与变化事件。
export type RealtimeSource = {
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
export type RealtimeEvent = {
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
export type RealtimeData = {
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
export const RT_STATUS: Record<string, { text: string; cls: string }> = {
  ok: { text: "正常", cls: "bg-[var(--surface-alt)] text-[var(--green)]" },
  nochange: { text: "没变化", cls: "bg-[var(--surface-alt)] text-[var(--dim)]" },
  error: { text: "失败", cls: "bg-[var(--accent-soft)] text-[var(--red)]" },
  never: { text: "还没查", cls: "bg-[var(--surface-alt)] text-[var(--faint)]" },
};
export const RT_KIND: Record<string, string> = {
  new_entry: "新条目",
  page_changed: "页面变化",
  hub_push: "推送到达",
};
export const rtStatus = (s: string) => RT_STATUS[s] ?? RT_STATUS.never;
export const rtChecked = (iso: string, now: number) => {
  const ms = parseTime(iso);
  return ms === null ? "还没查过" : `${listTimeLabel(iso)} · ${ageText(Math.max(0, now - ms))}`;
};


const focusByRoute = new Map<string,GoalFocus>([
  ["chat","总览"], ["decision","沟通"], ["tasks","任务"], ["agents","动态"], ["more","更多"],
]);

// The authenticated goal API does not depend on the dashboard snapshot.
// Keep an open workspace mounted while a snapshot is arriving or refreshing.
export function GoalEntrance({kind,snapshot}:{kind:string;snapshot?:SanshengData|null}){
  const focus=focusByRoute.get(kind);
  return focus?<GoalEntry key={focus} focus={focus} snapshot={focus==="任务"?snapshot:undefined}/>:null;
}

export function GoalEntry({resources=false,snapshot,focus="任务"}:{resources?:boolean;focus?:GoalFocus;snapshot?:SanshengData|null}){
  const [open,setOpen]=useState(false);
  const [panel,setPanel]=useState("");
  const [title,value]=resources?["职能保底与资源","席位 · 线路 · 并发"]:{
    总览:["目标与决定","当前目标 · 等待原因"],
    沟通:["目标待办","需要你拍板的事项"],
    任务:["目标指挥台","计划 · 待办 · 成果 · 终端"],
    动态:["目标执行情况","活动席位 · 释放情况"],
    更多:["个人记忆与费用","适用范围 · 额度 · 支出"]
  }[focus];
  return <div className="grp mb-3 overflow-hidden">
    <HomePageRow title={title} value={value} onClick={()=>setOpen(true)}/>
    {open&&<HomeSubpage title={panel||title} onClose={()=>{setOpen(false);setPanel("")}}>
      <ChunkBoundary><Suspense fallback={<ChunkFallback/>}><GoalControls resources={resources} focus={focus} onTitle={setPanel}/></Suspense></ChunkBoundary>
      {snapshot&&<div className="grp p-4"><ChunkBoundary><Suspense fallback={<ChunkFallback/>}><GoalRuntimePanel value={snapshot.goalRuntime} generatedAt={snapshot.generatedAt}/></Suspense></ChunkBoundary></div>}
    </HomeSubpage>}
  </div>
}
// ---------- 三省六部（调度管家制度看板） ----------
// 数据来自后端 sansheng.py 快照；「更多 → 三省六部」看角色/流转/封驳/管家巡检。
export type SanshengData = {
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
