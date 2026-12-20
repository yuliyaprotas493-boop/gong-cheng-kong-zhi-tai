// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 8298–8523 行。
import { ageText, type Bot, clockText, Icon, ICON, parseTime, type QuotaData, type Routes, type Snapshot, useNow } from "./index";
import { useState } from "./externals";

export type QuotaWindow = {
  key: string;
  providerLabel: string;
  windowLabel: string;
  remainPct: number | null;
  usedPct: number | null;
  detail: string;
  resetText: string;
  resetAt: string;
};
export function quotaWindows(q: QuotaData): QuotaWindow[] {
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

export function buildBots(snap: Snapshot, routes: Routes | undefined, now: number): Bot[] {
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

export function CopyPathRow({path,label}:{path:string;label?:string}){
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
export function FreshLine({ iso, label }: { iso: string; label: string }) {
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
export function quotaAlertWindows(snap: Snapshot) {
  return quotaWindows(snap.quota).filter(
    (w) => w.remainPct !== null && w.remainPct < 40,
  );
}

export type ProactiveItem = {
  key: string;
  label: string;
  detail: string;
  run: () => void;
};