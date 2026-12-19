// 按页懒拆（2026-12-18 工部大规模23）：平台/评测榜/费用三面板及
// 额度环/费用流水从 App.tsx 抽出，点开才下载本 chunk，首屏主包不背。
// 共享小件由 App 注入 deps（context 传递给内部子组件），避免为拆页先
// 搬一整套共享层；面板逻辑与 UI 原样。quotaWindows 主包干活提醒也在
// 用，留 App 经 deps 注入，不静态导入本文件。
import { createContext, useContext, useEffect, useMemo, useState, type ComponentType } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, FIELDS } from "../api";
import { LedgerCard } from "../ui/RustLiveCards";
type Snapshot = any;
type Bot = any;
type HistoryPoint = any;
type QuotaData = any;
type QuotaWindow = any;
export type ResourceDeps = {
  ApprovedDetail: ComponentType<any>; ApprovedTabs: ComponentType<any>;
  BottomSheet: ComponentType<any>; CostLiveCard: ComponentType<any>;
  DetailLine: ComponentType<any>; FreshLine: ComponentType<any>;
  HomeSubpage: ComponentType<any>; Icon: ComponentType<any>; ICON: any;
  LiveFreshLine: ComponentType<any>; Plaque: ComponentType<any>;
  clockText: (v: string) => string; fmtTokens: (n: number) => string;
  fnLabel: (fn: string) => string; listTimeLabel: (v: string) => string;
  parseTime: (v: string) => number | null;
  platformOf: (model: string, name?: string, fn?: string) => string;
  shortModel: (model: string) => string;
  useNow: (ms: number) => number; usePrefsCtx: () => any;
  quotaWindows: (q: any) => any[];
};
const DepsCtx = createContext<ResourceDeps>(null as unknown as ResourceDeps);
const useDeps = () => useContext(DepsCtx);

type PlatformInfo = {
  name: string;
  tier: string;
  model: string;
  effort: string;
  who: string;
  status: string;
  costBig: string;
  costNote: string;
  costUsed: string;
  costUpdated: string;
  costBarPct: number | null;
  costBarLabel: string;
};
const PLATFORMS: PlatformInfo[] = [
  {
    name: "Muse",
    tier: "高端",
    model: "Muse Spark",
    effort: "思考未记录",
    who: "小总（总指挥）",
    status: "在用 · 总指挥调度、派活、汇总",
    costBig: "未记录",
    costNote: "额度暂未自动刷新",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Codex CLI",
    tier: "高端（6.2 Terra 中端）",
    model: "GPT Plus · 6.3 Astra 优先，6.2 Terra 少用",
    effort: "思考按额度压低",
    who: "按需派 GPT 的活（名单里对上的人列在下面）",
    status: "在用 · 曾撞 Plus 上限，6.3 已重置可用",
    costBig: "未记录",
    costNote: "Plus 剩余额度百分比未记录",
    costUsed: "近 24 小时消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Claude Code",
    tier: "高端",
    model: "Sonnet 5 主力（经中转通道，折扣分组）",
    effort: "思考未记录",
    who: "审美与提示词把关（名单里对上的人列在下面）",
    status: "在用 · 审美把关、提示词、研究线",
    costBig: "未记录",
    costNote: "接上账单后显示余额",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无",
  },
  {
    name: "OpenCode",
    tier: "中端/有限（DeepSeek 中端，免费小模型有限）",
    model: "Go 订阅 + 免费模型（DeepSeek V4.1 Flash / SubQ Savant 1.4 Free / Muse Ember 1.1 Free 等）",
    effort: "思考未记录",
    who: "免费模型小弟（名单里对上的人列在下面）",
    status: "在用 · 免费共用每日额度，Go 共用池按 5 小时 / 周 / 月窗口",
    costBig: "未公布",
    costNote: "免费共用每日额度数量官方未公布；Go 共用池 5 小时 / 周 / 月窗口",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "DeepSeek",
    tier: "中端",
    model: "DeepSeek V4.1 Flash（经 OpenCode）",
    effort: "思考未记录",
    who: "暂无固定执行者 · 控制台聊天改造按需调用",
    status: "在用 · 经 OpenCode 免费额度",
    costBig: "未记录",
    costNote: "跟 OpenCode 免费共用每日额度，单独剩多少未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Qoder 国际版",
    tier: "中端（常规模型；Flash 轻量档有限）",
    model: "Qwen / DeepSeek / GLM / Kimi 等常规模型，扣 Credits",
    effort: "思考未记录",
    who: "暂无固定执行者 · 杂活按需调用（免费额度）",
    status: "在用 · 免费额度自己看着用",
    costBig: "未记录",
    costNote: "Credits 剩余未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Qoder CN",
    tier: "中端（常规模型；Flash 轻量档有限）",
    model: "Qwen / DeepSeek / GLM / Kimi 等常规模型，扣 Credits",
    effort: "思考未记录",
    who: "暂无固定执行者 · 杂活按需调用（CN 账号）",
    status: "在用 · 升级价 Pro 59 元/月、Pro+ 169 元/月、Ultra 559 元/月，都没买",
    costBig: "未记录",
    costNote: "Credits 剩余未记录；升级价 Pro 59 / Pro+ 169 / Ultra 559 元每月，未买",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "ZCode",
    tier: "中端",
    model: "GLM",
    effort: "思考未记录",
    who: "暂无固定执行者 · 7 天体验中，按需调用",
    status: "CLI 通道故障待修 · 体验期内",
    costBig: "未记录",
    costNote: "7 天体验，剩余额度未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "MiniMax Code",
    tier: "中端",
    model: "MiniMax-M4（mcode，国内站订阅）",
    effort: "思考未记录",
    who: "暂无固定执行者 · 复核与杂活按需调用",
    status: "在用 · 国内站订阅已登录",
    costBig: "未记录",
    costNote: "订阅内具体剩余额度未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "GLM API",
    tier: "中端",
    model: "glm-5.3 直连",
    effort: "思考未记录",
    who: "按需直连调用（名单里对上的人列在下面）",
    status: "已连接",
    costBig: "未记录",
    costNote: "订阅内具体剩余额度未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Gemini CLI",
    tier: "中端",
    model: "Gemini（API Key）",
    effort: "思考 high，不用 ultra",
    who: "暂无固定执行者 · 搜索与杂活按需调用",
    status: "在用 · 额度还满，直接用到完",
    costBig: "未记录",
    costNote: "API Key 剩余额度未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Today",
    tier: "高端",
    model: "Kimi K3.1 Pro（网页已登录）",
    effort: "思考未记录",
    who: "暂无固定执行者 · 遇到难题时按需调用",
    status: "在用 · 网页会话已登录，遇到难题直接用",
    costBig: "未记录",
    costNote: "免费额度剩多少未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Orca",
    tier: "不适用（编排层）",
    model: "编排层本身免费，成本在 Agent 额度",
    effort: "不适用（编排层）",
    who: "六条线路的执行层",
    status: "按需启停 · 闲时不开，不常驻吃内存",
    costBig: "免费",
    costNote: "编排层本身不花钱，花的钱算在各 Agent 平台额度里",
    costUsed: "本身零消耗",
    costUpdated: "不用刷新",
    costBarPct: 0,
    costBarLabel: "本身不占额度",
  },
];

function PlatformsPanelInner({ bots, snap }: { bots: Bot[]; snap: Snapshot }) {
  const {DetailLine, HomeSubpage, ApprovedTabs, platformOf, usePrefsCtx}=useDeps();
  const { displayName } = usePrefsCtx();
  const [open, setOpen] = useState<string>(""); const [detailTab,setDetailTab]=useState("model");
  // 平台图标（data URI 大表）只在本面板用：动态导入不进主包。下载中
  // plat-logo 固定 38px 盒内先显首字等高占位，到了换真图标不跳版；
  // 失败在面板顶部给重试行（行本身是 button，图标内不能再嵌重试钮）。
  const [logos,setLogos]=useState<Record<string,string>|null>(null);
  const [logoErr,setLogoErr]=useState(false);
  useEffect(()=>{let alive=true;import("../platformLogos").then(m=>{if(alive)setLogos(m.PLATFORM_LOGO)}).catch(()=>{if(alive)setLogoErr(true)});return()=>{alive=false}},[]);
  const inUse = PLATFORMS.filter((p) => p.status.startsWith("在用")).length;
  return (
    <div>
      <p className="page-lede">
        {PLATFORMS.length} 个平台，{inUse} 个在用。点一行看模型、额度和谁在用。
      </p>
      {logoErr&&<p className="grp mt-3 flex flex-wrap items-center px-5 py-4 text-[14px]">平台图标没下载下来，<button type="button" className="min-h-[48px] px-4" onClick={()=>location.reload()}>重试</button></p>}
      <div className="grp grp-divide mt-3">
        {PLATFORMS.map((p) => {
          const users = bots.filter((b) => platformOf(b.model, b.name, b.fn) === p.name);
          const running = users.filter((b) => b.running).length;
          const [state = "", ...restParts] = p.status.split(" · ");
          const rest = restParts.join(" · ");
          const live = state.startsWith("在用");
          const { provider, pending } = quotaForPlatform(snap, p.name);
          const lane = provider?.lanes[0];
          const remain = lane?.remain5hPct ?? null;
          const quotaText = provider
            ? quotaSummaryLine(snap, p.name).replace(/^额度：/, "")
            : pending
              ? "未连接"
              : "没记录";
          const isOpen = open === p.name;
          const logo = logos?.[p.name];
          return (
            <section key={p.name} aria-label={`平台 ${p.name}`}>
              <button
                type="button"
                aria-haspopup="dialog"
                onClick={() => {setOpen(p.name);setDetailTab("model");}}
                className="row-btn plat-row"
              >
                <span aria-hidden="true" className="plat-logo">
                  {logo ? <img src={logo} alt="" width={26} height={26} /> : <b>{p.name.slice(0, 1)}</b>}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <span className="one-line text-[16px] font-semibold leading-6 text-[var(--text)]">{p.name}</span>
                    <span className="plat-tier">{p.tier.slice(0, 2)}</span>
                  </span>
                  <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
                    <span className={`plat-dot ${live ? "on" : ""}`} />
                    {state}
                    {users.length > 0 ? ` · ${users.length} 人${running ? `，${running} 人在干活` : ""}` : ""}
                  </span>
                </span>
                {remain !== null && (
                  <span className="shrink-0 text-[13px] tabular-nums text-[var(--dim)]">剩 {remain}%</span>
                )}
                <span aria-hidden="true" className={`chevron shrink-0 text-[var(--faint)] ${isOpen ? "open" : ""}`}>›</span>
              </button>
              {isOpen && (
                <HomeSubpage title={p.name} onClose={()=>setOpen("")}><section className="grp vp-plat-detail px-4 py-3 space-y-2"><p className="text-base font-semibold">{p.name} · {state}</p><ApprovedTabs label="平台详情分类" value={detailTab} onChange={setDetailTab} items={[{id:"model",label:"平台"},{id:"quota",label:"额度"},{id:"people",label:"成员"}]}/>{detailTab==="model"&&<>{rest&&<p>{rest}</p>}<DetailLine label="模型" value={p.model}/><DetailLine label="思考" value={p.effort}/></>}{detailTab==="quota"&&<>{remain!==null&&<div role="img" aria-label={`额度剩余 ${remain}%`} style={{height:12,background:"var(--surface-alt)",borderRadius:6,overflow:"hidden"}}><div className="quota-bar-fill" style={{height:"100%",width:`${Math.max(0,Math.min(100,remain))}%`,background:"var(--accent)"}}/></div>}<DetailLine label="额度" value={quotaText}/>{pending&&<p className="wx3-meta">{pending.note}</p>}</>}{detailTab==="people"&&<>{users.length?users.map(b=><DetailLine key={b.name} label={displayName(b.name)} value={b.running?"运行中":"未运行"}/>):<DetailLine label="登记用途" value={p.who}/>}</>}</section></HomeSubpage>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}

// ---------- real quota (quota-live.json; agent-hud-open port) ----------
// MiniMax/GLM numbers come from snap.quota (direct file read or host
// write-back via saveSnapshot). Pending providers are labelled 待接入
// with the reason; no number is ever invented for them.

function quotaForPlatform(snap: Snapshot, platformName: string) {
  const q = snap.quota;
  if (platformName === "MiniMax Code")
    return { provider: q.providers.find((p) => p.provider === "minimax"), pending: undefined };
  if (platformName === "GLM API" || platformName === "ZCode")
    return {
      provider: platformName === "GLM API" ? q.providers.find((p) => p.provider === "glm") : undefined,
      pending: platformName === "ZCode" ? q.pending.find((p) => p.provider === "zcode") : undefined,
    };
  if (platformName === "OpenCode")
    return { provider: undefined, pending: q.pending.find((p) => p.provider === "opencode-go") };
  if (platformName.startsWith("Qoder"))
    return { provider: undefined, pending: q.pending.find((p) => p.provider === "qoder") };
  if (platformName === "Today")
    return { provider: undefined, pending: q.pending.find((p) => p.provider === "kimi") };
  return { provider: undefined, pending: undefined };
}
function quotaSummaryLine(snap: Snapshot, platformName: string): string {
  const { provider, pending } = quotaForPlatform(snap, platformName);
  if (provider) {
    const lane = provider.lanes[0];
    if (lane)
      return `额度：5小时剩余 ${lane.remain5hPct ?? "未记录"}% · 本周剩余 ${lane.remainWeekPct ?? "未记录"}%`;
    const week = provider.windows.find((w) => w.label === "周窗") ?? provider.windows[0];
    if (week)
      return `额度：${week.label}剩余 ${week.remaining ?? "未记录"}/${week.total ?? "未记录"}（已用 ${week.usedPct ?? "未记录"}%）`;
  }
  if (pending) return `额度未连接：${pending.note}`;
  return "";
}
// Agent HUD（jazzenchen/agent-hud-open，Apache-2.0）额度看板移植：
// 额度圆环（环心剩余百分比、70% 黄 / 90% 红）+ 卡片光晕随最高已用
// 比例变色 + 按天活动热力图。数字只来自 snap.quota 真数据与控制台
// 真实记录；待接入平台灰色虚线圆环占位，不编数字。

function quotaTone(usedPct: number | null): { ring: string; glow: string; word: string } {
  if (usedPct !== null && usedPct >= 90)
    return { ring: "var(--red)", glow: "rgba(217,45,32,0.16)", word: "快用完了" };
  if (usedPct !== null && usedPct >= 70)
    return { ring: "#d97706", glow: "rgba(217,119,6,0.16)", word: "有点紧" };
  return { ring: "var(--green)", glow: "rgba(14,159,110,0.13)", word: "还宽裕" };
}
function QuotaRing({
  remainPct,
  usedPct,
  label,
  pending = false,
  source, detail, updated, reset,
}: {
  remainPct: number | null;
  usedPct: number | null;
  label: string;
  pending?: boolean;
  source?:string; detail?:string; updated?:string; reset?:string;
}) {
  const {DetailLine, HomeSubpage}=useDeps();
  const [open,setOpen]=useState(false);
  const unknown=pending||remainPct===null||!Number.isFinite(remainPct);
  const r = 44;
  const c = 2 * Math.PI * r;
  const filled = unknown ? 0 : Math.max(0, Math.min(100, remainPct ?? 0));
  const [shown, setShown] = useState(0);
  useEffect(() => {
    const t = requestAnimationFrame(() => setShown(filled));
    return () => cancelAnimationFrame(t);
  }, [filled]);
  const tone = quotaTone(usedPct);
  return (
    <><button type="button" onClick={()=>setOpen(true)}
      className="relative grid h-[108px] w-[108px] shrink-0 place-items-center"
      aria-haspopup="dialog"
      aria-label={label}
    >
      <span
        aria-hidden="true"
        className="absolute inset-1 rounded-full"
        style={{
          background: unknown
            ? "transparent"
            : `radial-gradient(circle, ${tone.glow} 0%, transparent 70%)`,
        }}
      />
      <svg viewBox="0 0 108 108" className="h-[108px] w-[108px] -rotate-90" aria-hidden="true">
        <circle
          cx="54"
          cy="54"
          r={r}
          fill="none"
          stroke="var(--surface-alt)"
          strokeWidth="10"
          strokeDasharray={unknown ? "4 7" : undefined}
          strokeLinecap="round"
        />
        {!unknown && (
          <circle
            cx="54"
            cy="54"
            r={r}
            fill="none"
            stroke={tone.ring}
            strokeWidth="10"
            strokeLinecap="round"
            strokeDasharray={`${(shown / 100) * c} ${c}`}
            style={{ transition: "stroke-dasharray 900ms cubic-bezier(0.4,0,0.2,1)" }}
          />
        )}
      </svg>
      <span className="absolute text-center">
        <span
          className={`block text-[26px] font-bold leading-7 tabular-nums ${pending ? "text-[var(--faint)]" : "text-[var(--text)]"}`}
        >
          {unknown ? "—" : `${remainPct}%`}
        </span>
        <span className="block text-[11px] leading-4 text-[var(--dim)]">
          {pending ? "未连接" : unknown?"未获取":"剩余"}
        </span>
      </span>
    </button>{open&&<HomeSubpage title="额度详情" nested onClose={()=>setOpen(false)}><section className="grp p-4 space-y-3"><p className="font-semibold">{label}</p><DetailLine label="数据状态" value={pending?"未连接":unknown?"未取得剩余额度":"已有额度记录"}/><DetailLine label="来源" value={source||"未登记"}/><DetailLine label="更新时间" value={updated||"未知"}/><DetailLine label="重置" value={reset||"未知"}/><p className="wx3-meta">{detail||"未提供进一步说明"}</p></section></HomeSubpage>}</>
  );
}

// 按天活动热力图（Agent HUD Token 统计热力图移植）：只聚合控制台
// 真实记录（互发消息 + 事件），没有记录的日子是空格，不编历史用量。
function ActivityHeatmap({ snap, history }: { snap: Snapshot; history: HistoryPoint[] }) {
  const {parseTime}=useDeps();
  const days = useMemo(() => {
    const counts = new Map<string, { msgs: number; events: number; snaps: number }>();
    const bump = (time: string, kind: "msgs" | "events" | "snaps") => {
      const ms = parseTime(time);
      if (ms === null) return;
      const d = new Date(ms);
      const key = `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
      const row = counts.get(key) ?? { msgs: 0, events: 0, snaps: 0 };
      row[kind] += 1;
      counts.set(key, row);
    };
    for (const m of snap.messages) bump(m.time, "msgs");
    for (const e of snap.events) bump(e.time, "events");
    for (const h of history) bump(h.at, "snaps");
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    // 15 周 × 7 天，最后一列是本周（周一起）
    const monday = new Date(today);
    monday.setDate(today.getDate() - ((today.getDay() + 6) % 7));
    const start = new Date(monday);
    start.setDate(monday.getDate() - 14 * 7);
    const cells: {
      key: string;
      date: Date;
      msgs: number;
      events: number;
      snaps: number;
      total: number;
      future: boolean;
    }[] = [];
    for (let i = 0; i < 15 * 7; i++) {
      const d = new Date(start);
      d.setDate(start.getDate() + i);
      const key = `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
      const row = counts.get(key) ?? { msgs: 0, events: 0, snaps: 0 };
      cells.push({
        key,
        date: d,
        msgs: row.msgs,
        events: row.events,
        snaps: row.snaps,
        total: row.msgs + row.events + row.snaps,
        future: d.getTime() > today.getTime(),
      });
    }
    return cells;
  }, [snap.messages, snap.events, history]);
  const [picked, setPicked] = useState<string>("");
  const max = Math.max(1, ...days.map((d) => d.total));
  const activeDays = days.filter((d) => d.total > 0).length;
  const totalRecords = days.reduce((s, d) => s + d.total, 0);
  const pickedCell = days.find((d) => d.key === picked);
  const shade = (total: number) =>
    total === 0
      ? "var(--surface-alt)"
      : `color-mix(in srgb, var(--green) ${Math.round(22 + (total / max) * 78)}%, var(--surface))`;
  const monthLabels: { col: number; label: string }[] = [];
  for (let col = 0; col < 15; col++) {
    const first = days[col * 7];
    const prev = col > 0 ? days[(col - 1) * 7] : undefined;
    if (first && (!prev || prev.date.getMonth() !== first.date.getMonth()))
      monthLabels.push({ col, label: `${first.date.getMonth() + 1}月` });
  }
  return (
    <section aria-label="活动热力图" className="grp px-5 py-5">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="text-[17px] font-semibold text-[var(--text)]">活动热力图</h3>
        <span className="text-[13px] text-[var(--dim)]">
          近 15 周 · {activeDays} 天有记录 · 共 {totalRecords} 条
        </span>
        {activeDays < 14 && (
          <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--dim)]">
            数据积累中
          </span>
        )}
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        点格子看当天。
      </p>
      <div className="relative mt-4">
        <div className="grid grid-cols-[repeat(15,minmax(0,1fr))] gap-[3px]" aria-hidden="true">
          {Array.from({ length: 15 }, (_, col) => (
            <span key={col} className="text-[11px] leading-4 text-[var(--faint)]">
              {monthLabels.find((m) => m.col === col)?.label ?? ""}
            </span>
          ))}
        </div>
        <div className="mt-1 grid grid-flow-col grid-cols-[repeat(15,minmax(0,1fr))] grid-rows-7 gap-[3px]">
          {days.map((d) => (
            <button
              key={d.key}
              type="button"
              disabled={d.future}
              aria-pressed={picked === d.key}
              aria-label={`${d.date.getMonth() + 1}月${d.date.getDate()}日，${d.total} 条记录`}
              onClick={() => setPicked(d.key)}
              className="heat-cell aspect-square w-full rounded-[4px] p-0"
              style={{
                background: d.future ? "transparent" : shade(d.total),
                outline: picked === d.key ? "2px solid var(--text)" : "none",
                outlineOffset: 1,
              }}
            />
          ))}
        </div>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-[var(--dim)]">
        <span aria-live="polite" className="font-medium text-[var(--text)]">
          {pickedCell
            ? `${pickedCell.date.getMonth() + 1}月${pickedCell.date.getDate()}日：${pickedCell.total} 条（记录 ${pickedCell.snaps} · 消息 ${pickedCell.msgs} · 事件 ${pickedCell.events}）`
            : "点一个格子看当天条数"}
        </span>
        <span className="ml-auto flex items-center gap-1" aria-hidden="true">
          少
          {[0, 0.25, 0.5, 0.75, 1].map((f) => (
            <span
              key={f}
              className="inline-block h-3 w-3 rounded-[3px]"
              style={{ background: shade(Math.round(f * max)) }}
            />
          ))}
          多
        </span>
      </div>
    </section>
  );
}

function resetCountdown(resetAt: string, now: number, parseTime: (v: string) => number | null): string {
  const ms = parseTime(resetAt);
  if (ms === null) return "";
  const diff = ms - now;
  if (diff <= 0) return "已到重置时间，等下次抓取";
  const days = Math.floor(diff / 86400000);
  const hrs = Math.floor((diff % 86400000) / 3600000);
  const mins = Math.floor((diff % 3600000) / 60000);
  return days > 0 ? `还有 ${days} 天 ${hrs} 小时重置` : `还有 ${hrs} 小时 ${mins} 分重置`;
}

// ---------- 通道类型台账（bot-quota-live.json v2 channels 节） ----------
// 数据源 backend/hud/bot_quota.py：每条通道标类型（API密钥壳=填key即用/账号订阅=
// 需登录账号）、当前真测状态、操作入口（去哪登录/填key/换钥匙）。只上真读到的行；
// 读不到明标未接通，不编通道状态。席位换绑告警仍看上方额度圆环与 quota 节原样。
const LEDGER_STATUS_TONE: Record<string, string> = {
  可用: "var(--green)",
  真测可用: "var(--green)",
  没登录: "var(--red)",
  密钥失效: "var(--red)",
  无额度: "var(--red)",
  待注册: "var(--amber)",
  未核验: "var(--amber)",
};
function ChannelLedgerCard() {
  const {FreshLine, LiveFreshLine}=useDeps();
  const q = useQuery({
    queryKey: ["channel-ledger"],
    queryFn: () => api.getChannelLedger(),
    refetchInterval: 60000,
  });
  const led = q.data;
  const [openRow, setOpenRow] = useState<string>("");
  const tone = (s: string) => LEDGER_STATUS_TONE[s] ?? "var(--dim)";
  return (
    <section aria-label="通道类型台账" className="grp px-5 py-5">
      <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className="text-[17px] font-semibold text-[var(--text)]">通道类型台账</span>
        <span className="text-[13px] text-[var(--dim)]">
          API密钥壳填key即用 · 账号订阅需登录
        </span>
      </p>
      {q.isPending && !led && (
        <p className="mt-2 text-[13px] text-[var(--dim)]">正在读取…</p>
      )}
      {q.isError && !led && (
        <p role="alert" className="mt-2 flex flex-wrap items-center gap-2 text-[13px] leading-5 text-[var(--dim)]">
          通道台账没读到，不是没有通道。
          <button type="button" onClick={() => q.refetch()} className="min-h-[44px] px-3 font-medium text-[var(--accent)]">重试</button>
        </p>
      )}
      {q.isError && led && (
        <p role="alert" className="mt-2 flex flex-wrap items-center gap-2 text-[13px] leading-5 text-[var(--red)]">
          通道台账刷新失败，下面是上次读到的。
          <button type="button" onClick={() => q.refetch()} className="min-h-[44px] px-3 font-medium text-[var(--accent)]">重试</button>
        </p>
      )}
      {led && !led.wired && (
        <p role="alert" className="mt-2 text-[13px] leading-5 text-[var(--dim)]">
          暂无通道数据。
        </p>
      )}
      {led?.wired && led.stale && (
        <p className="mt-2 text-[13px] leading-5 text-[var(--amber)]">
          数据已过期。
        </p>
      )}
      {led?.wired && led.channels.length === 0 && (
        <p className="mt-2 text-[13px] text-[var(--dim)]">暂无通道。</p>
      )}
      {led?.wired && led.channels.length > 0 && (
        <ul className="grp-divide mt-2">
          {led.channels.map((c) => (
            <li key={c.provider} className="py-1">
              <button
                type="button"
                className="ledger-row-head"
                aria-expanded={openRow === c.provider}
                aria-controls={`ledger-detail-${c.provider}`}
                aria-label={`${c.label} 通道详情${openRow === c.provider ? "收起" : "展开"}`}
                onClick={() => setOpenRow(openRow === c.provider ? "" : c.provider)}
              >
              <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                <span className="text-[15px] font-semibold text-[var(--text)]">{c.label}</span>
                <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs text-[var(--dim)]">
                  {c.channelTypeLabel}
                </span>
                <span
                  className="rounded-full px-2 py-0.5 text-xs font-semibold"
                  style={{ color: tone(c.statusLabel), border: `1px solid ${tone(c.statusLabel)}` }}
                >
                  {c.statusLabel}
                </span>
                {c.weekRemainPct !== null && (
                  <span className="text-[13px] tabular-nums text-[var(--dim)]">
                    周剩 {c.weekRemainPct}%
                  </span>
                )}
                <span aria-hidden="true" className={`ledger-chev${openRow === c.provider ? " open" : ""}`}>›</span>
              </p>
              {c.weekRemainPct !== null && (
                <span className="quota-bar-track" aria-hidden="true">
                  <span
                    className="quota-bar-fill"
                    style={{
                      width: `${Math.max(0, Math.min(100, c.weekRemainPct))}%`,
                      background: tone(c.statusLabel),
                    }}
                  />
                </span>
              )}
              </button>
              <div id={`ledger-detail-${c.provider}`} className={`ledger-detail${openRow === c.provider ? " open" : ""}`}>
                <div className="ledger-detail-inner">
              <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
                登录：{c.action.login || "未记录"} · 填key：{c.action.fillKey || "未记录"} ·
                换钥匙：{c.action.rotateKey || "未记录"}
              </p>
              {(c.statusBasis || c.note || c.quotaRead !== "not_tracked") && (
                <p className="text-[13px] leading-5 text-[var(--faint)]">
                  依据 {c.statusBasis || "未标"}
                  {c.quotaRead !== "not_tracked" ? ` · 额度接口 ${c.quotaRead}` : ""}
                  {c.note ? ` · ${c.note}` : ""}
                </p>
              )}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
      {led?.wired && led.checkedAt && <LiveFreshLine iso={led.checkedAt} label="台账判定时间" />}
    </section>
  );
}

function QuotaBoard({
  snap,
  onRefreshCosts,
  refreshing,
}: {
  snap: Snapshot;
  onRefreshCosts: () => void;
  refreshing: boolean;
}) {
  const {FreshLine, Icon, ICON, clockText, useNow, quotaWindows, parseTime}=useDeps();
  const q: QuotaData = snap.quota;
  const windows = quotaWindows(q);
  const fetched = q.fetchedAt ? clockText(q.fetchedAt) : "";
  const now = useNow(60000);
  const byProvider: { provider: QuotaData["providers"][number]; wins: QuotaWindow[] }[] =
    q.providers.map((p) => ({
      provider: p,
      wins: windows.filter((w) => w.providerLabel === p.label),
    }));
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3 px-1">
        <h3 className="sec-title flex-1">额度圆环</h3>
        <button
          type="button"
          aria-label="刷新额度"
          disabled={refreshing}
          onClick={onRefreshCosts}
          className="flex min-h-[48px] items-center gap-2 rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-50"
        >
          <Icon d={ICON.refresh} size={16} />
          {refreshing ? "正在刷新…" : "刷新额度"}
        </button>
      </div>
      <FreshLine iso={q.fetchedAt} label="额度抓取时间" />
      {byProvider.length === 0 && (
        <section aria-label="额度总览" className="grp px-5 py-5">
          <p className="text-[15px] leading-6 text-[var(--text)]">
            暂无额度数据（还没抓到，不等于额度为零）。
          </p>
          <button type="button" disabled={refreshing} onClick={onRefreshCosts} className="mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-50">{refreshing ? "正在刷新…" : "刷新重试"}</button>
        </section>
      )}
      {/* 每家一张卡：每条额度窗一个圆环，两列排 */}
      {byProvider.map(({ provider: p, wins }) => {
        const pTone = quotaTone(
          wins.reduce<number | null>(
            (m, w) => (w.usedPct === null ? m : Math.max(m ?? 0, w.usedPct)),
            null,
          ),
        );
        return (
          <section
            key={p.provider}
            aria-label={`${p.label} 额度`}
            className="grp px-5 py-5"
            style={{
              background: `radial-gradient(110% 150% at 90% -30%, ${pTone.glow} 0%, transparent 55%), var(--surface)`,
            }}
          >
            <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
              <span className="text-[19px] font-semibold text-[var(--text)]">{p.label}</span>
              <span className="rounded-full bg-[var(--accent)] px-2 py-0.5 text-xs font-semibold text-[var(--on-accent)]">
                已连接
              </span>
              <span className="text-[13px] text-[var(--dim)]">
                {p.lanes[0]?.model
                  ? `模型 ${p.lanes[0].model}`
                  : p.level
                    ? `档位 ${p.level}`
                    : ""}
                {fetched ? ` · ${fetched} 抓取` : ""}
              </span>
            </p>
            <div className="mt-4 grid grid-cols-2 gap-x-3 gap-y-5">
              {wins.map((w) => (
                <div key={w.key} className="flex flex-col items-center text-center">
                  <QuotaRing
                    remainPct={w.remainPct}
                    usedPct={w.usedPct}
                    source={q.source||"未记录"} detail={w.detail} updated={fetched} reset={w.resetText}
                    label={`${p.label} ${w.windowLabel}剩余 ${w.remainPct==null?"未记录":w.remainPct+"%"}`}
                  />
                  <p className="mt-2 text-[15px] font-semibold text-[var(--text)]">
                    {w.windowLabel}
                  </p>
                  <p className="text-[13px] leading-5 tabular-nums text-[var(--dim)]">
                    {w.detail}
                  </p>
                  <p className="text-[13px] leading-5 tabular-nums text-[var(--dim)]">
                    {w.resetText}
                    {w.resetAt ? ` · ${resetCountdown(w.resetAt, now, parseTime)}` : ""}
                  </p>
                </div>
              ))}
            </div>
          </section>
        );
      })}

      {/* 待接入：灰色虚线圆环占位 */}
      {q.pending.length > 0 && (
        <section aria-label="暂无额度的平台" className="grp px-5 py-5">
          <p className="text-[17px] font-semibold text-[var(--text)]">未连接</p>
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
            暂无额度。
          </p>
          <div className="mt-4 grid grid-cols-2 gap-x-3 gap-y-5">
            {q.pending.map((p) => (
              <div key={p.provider} className="flex flex-col items-center text-center">
                <QuotaRing
                  remainPct={null}
                  usedPct={null}
                  pending
                  detail={p.note} source={q.source||"未记录"} updated={fetched}
                  label={`${p.label} 额度未连接`}
                />
                <p className="mt-2 text-[15px] font-semibold text-[var(--text)]">{p.label}</p>
                <p className="text-[13px] leading-5 text-[var(--dim)]">{p.note}</p>
              </div>
            ))}
          </div>
        </section>
      )}
      {/* 通道类型台账：类型/真测状态/操作入口（bot_quota.py v2 产出） */}
      <ChannelLedgerCard />
      <p className="px-1 text-[13px] leading-5 text-[var(--faint)]">
        额度来源：{q.source || "未记录"}
        {fetched ? ` · 抓取于 ${fetched}` : " · 暂无数据"}
        。用量三维统计（时间 × 成员 × 模型）移植自 DS-Bot（Fei-Craft/DS-Bot，Apache-2.0），
        它只有 Token 无金额，费用层是我们补的；额度圆环与热力图移植自 Agent HUD
        （jazzenchen/agent-hud-open，Apache-2.0）。
      </p>
    </div>
  );
}

// ---------- 费用层（DS-Bot 三维统计 + 我们补的金额） ----------
// DS-Bot 设置→用量按时间/Bot/模型统计 Token，无费用金额；这里同口径
// 三维（时间窗切换 × 成员记录 × 模型）再补每模型单价/实际花费/订阅。
// 金额只来自 snap.costs 真实查账读数，查不到明标待核对。
type CostData = Snapshot["costs"];
// 费用告警线（默认值，不是任何真实预算）：接真账的人按自己的预算改这里，公开仓不写私人财政细则。
const DAILY_SPEND_ALERT_USD = 100;  // 全站单日总花费超此线 → 红字告警
const MODEL_DAILY_ALERT_USD = 50;   // 单通道当日消耗超此线 → 红字告警
type CostWindow = "today" | "week" | "month";
function costWindowStart(w: CostWindow): number {
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  if (w === "week") d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  if (w === "month") d.setDate(1);
  return d.getTime();
}
function usdText(v: number | null): string {
  return typeof v !== "number" || !Number.isFinite(v) ? "待核对" : `$${v.toFixed(v < 1 ? 3 : 2)}`;
}

function CostOverview({ snap }: { snap: Snapshot }) {
  const {FreshLine, clockText}=useDeps();
  const c: CostData = snap.costs;
  const bought = c.subscriptions.filter((s) => s.state === "已购");
  const notBought = c.subscriptions.filter((s) => s.state === "未买");
  return (
    <section aria-label="费用总览" className="grp px-5 py-5">
      <div className="wx3-bill-hero"><span>今日实际花费</span><strong>{usdText(c.todaySpentUsd)}</strong></div>
      <div className="wx3-bill-pair"><div><span>本月实际花费</span><b>{usdText(c.monthSpentUsd)}</b></div><div><span>中转余额</span><b>{usdText(c.balanceUsd)}</b></div></div>
      <div className="wx3-bill-fresh"><FreshLine iso={c.checkedAt} label="费用查账时间" /></div>
      <details className="wx3-inline-details"><summary>预算、订阅与统计说明 <span aria-hidden="true">›</span></summary><p className="text-[13px] text-[var(--dim)]">{c.todayNote}。{c.monthNote}。{c.balanceNote}。</p>
      <div className="mt-4">
        <p className="flex flex-wrap justify-between gap-2 text-[14px] text-[var(--text)]">
          <span className="font-medium">{c.budgetText || "预算待核对"}</span>
          <span className="tabular-nums text-[var(--dim)]">
            今日 {usdText(c.todaySpentUsd)} / 预算 6 块（币种待核对，不混算百分比）
          </span>
        </p>
        <div
          className="mt-2 h-2.5 overflow-hidden rounded-full bg-[var(--surface-alt)]"
          role="img"
          aria-label={`预算 6 块，今日已花 ${usdText(c.todaySpentUsd)}`}
        >
          <div
            className="h-full w-full opacity-60"
            style={{
              background:
                "repeating-linear-gradient(45deg, var(--border) 0 6px, transparent 6px 12px)",
            }}
          />
        </div>
      </div>
      <div className="mt-4 border-t border-[var(--border)] pt-3">
        <p className="text-[14px] font-medium text-[var(--text)]">
          订阅月费合计（已知项）：已购的月费都待核对，合计待核对
        </p>
        <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
          已购：{bought.map((s) => `${s.name}（${s.monthlyText}）`).join("、") || "无记录"}。
          已知价未买：{notBought.map((s) => `${s.name} ${s.monthlyText}`).join("、") || "无"}。
        </p>
        <p className="mt-1 text-[13px] leading-5 text-[var(--faint)]">
          {c.source}
          {c.checkedAt ? ` · 查账于 ${clockText(c.checkedAt)}` : ""}
        </p>
      </div>
    </details></section>
  );
}

function CostAlerts({ snap }: { snap: Snapshot }) {
  const {quotaWindows}=useDeps();
  const c: CostData = snap.costs;
  const alerts: { level: "red" | "yellow" | "green"; text: string }[] = [];
  // 告警线是默认口径：私人财政细则（具体上限、账号档位）不进公开仓，
  // 接真账者按自己的预算改这两个常量（运行制度 §六：单日超线告警）。
  for (const d of c.daily) {
    if (d.spentUsd !== null && d.spentUsd > DAILY_SPEND_ALERT_USD)
      alerts.push({ level: "red", text: `${d.date} 一天花了 $${d.spentUsd.toFixed(2)}，超单日花费告警线 $${DAILY_SPEND_ALERT_USD}。${d.note}` });
  }
  for (const m of c.models) {
    if (m.spentUsd !== null && m.spentUsd > MODEL_DAILY_ALERT_USD)
      alerts.push({ level: "red", text: `${m.name} ${m.window}花了 $${m.spentUsd.toFixed(2)}，超单日花费告警线 $${MODEL_DAILY_ALERT_USD}。` });
  }
  for (const w of quotaWindows(snap.quota)) {
    if (w.usedPct !== null && w.usedPct >= 90)
      alerts.push({ level: "red", text: `${w.providerLabel} ${w.windowLabel}已用 ${w.usedPct}%，快用完了。` });
    else if (w.usedPct !== null && w.usedPct >= 70)
      alerts.push({ level: "yellow", text: `${w.providerLabel} ${w.windowLabel}已用 ${w.usedPct}%，有点紧。` });
  }
  if (alerts.length === 0) return null;
  const dot = { red: "var(--red)", yellow: "#d97706", green: "var(--green)" };
  return (
    <section aria-label="费用告警" className="grp grp-divide px-5">
      {alerts.map((a, i) => (
        <p key={i} className="flex items-start gap-2.5 py-3 text-[14px] leading-6 text-[var(--text)]">
          <span
            aria-hidden="true"
            className="mt-[7px] h-2.5 w-2.5 shrink-0 rounded-full"
            style={{ background: dot[a.level] }}
          />
          <span>{a.text}</span>
        </p>
      ))}
    </section>
  );
}

function DailyTrend({ snap, win }: { snap: Snapshot; win: CostWindow }) {
  const {HomeSubpage}=useDeps();
  const [day,setDay]=useState("");
  const start = costWindowStart(win);
  const rows = snap.costs.daily.filter((d) => {
    const ms = Date.parse(`${d.date}T00:00:00`);
    return !Number.isNaN(ms) && ms >= start;
  });
  const max = Math.max(0.01, ...rows.map((d) => typeof d.spentUsd==="number"&&Number.isFinite(d.spentUsd)?d.spentUsd:0));
  return (
    <section aria-label="按天花费趋势" className="grp px-5 py-5">
      <h3 className="text-[17px] font-semibold text-[var(--text)]">按天花费</h3>
      {rows.length === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          这段时间暂无账单记录。
        </p>
      ) : (
        <div className="mt-3 space-y-3">
          {rows.map((d) => (
            <div key={d.date}><button type="button" className="w-full text-left min-h-[44px]" aria-label={`查看 ${d.date} 费用流水`} onClick={()=>setDay(d.date)}>
              <p className="flex flex-wrap justify-between gap-2 text-[14px] tabular-nums text-[var(--text)]">
                <span className="font-medium">{d.date}</span>
                <span className={(d.spentUsd ?? 0) > 5 ? "font-semibold text-[var(--red)]" : ""}>
                  {usdText(d.spentUsd)}
                </span>
              </p>
              <div role="img" aria-label={(d.spentUsd==null||!Number.isFinite(d.spentUsd))?`${d.date} 花费未知`:`${d.date} 花费 ${usdText(d.spentUsd)}`} className="mt-1 h-2.5 overflow-hidden rounded-full bg-[var(--surface-alt)]" style={(d.spentUsd==null||!Number.isFinite(d.spentUsd))?{border:"1px dashed var(--faint)"}:undefined}>
                <div
                  className="bar-fill h-full rounded-full"
                  style={{
                    width: `${Math.max(0, ((typeof d.spentUsd==="number"&&Number.isFinite(d.spentUsd)?d.spentUsd:0) / max) * 100)}%`,
                    background: (d.spentUsd ?? 0) > 5 ? "var(--red)" : "var(--primary)",
                  }}
                />
              </div>
              <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">{(d.spentUsd==null||!Number.isFinite(d.spentUsd))?"未知 · ":d.spentUsd===0?"已记录零费用 · ":""}{d.note}</p></button>
            </div>
          ))}
        </div>
      )}
      {day&&<HomeSubpage title={`${day} 费用流水`} nested onClose={()=>setDay("")}><CostLedgerSection snap={snap} initialDay={day}/></HomeSubpage>}
    </section>
  );
}

function ModelCostList({ snap, win }: { snap: Snapshot; win: CostWindow }) {
  const {DetailLine, parseTime}=useDeps();
  const [sort, setSort] = useState<"spent" | "price" | "name">("spent");
  const [open, setOpen] = useState<string>("");
  const start = costWindowStart(win);
  const recordCount = (name: string) => {
    const key = name.toLowerCase().includes("sonnet")
      ? "sonnet"
      : name.toLowerCase().includes("minimax")
        ? "minimax"
        : name.toLowerCase().includes("glm")
          ? "glm"
          : name.toLowerCase().includes("deepseek") || name.includes("免费模型")
            ? "deepseek"
            : name.toLowerCase().includes("kimi")
              ? "kimi"
              : name.toLowerCase().includes("gemini")
                ? "gemini"
                : "";
    if (!key) return null;
    return snap.messages.filter(
      (m) =>
        m.model.toLowerCase().includes(key) &&
        (parseTime(m.time) ?? 0) >= start,
    ).length;
  };
  const models = [...snap.costs.models].sort((a, b) =>
    sort === "spent"
      ? (b.spentUsd ?? -1) - (a.spentUsd ?? -1)
      : sort === "price"
        ? (b.priceOutUsdPerM ?? -1) - (a.priceOutUsdPerM ?? -1)
        : a.name.localeCompare(b.name, "zh-CN"),
  );
  const chip = (key: typeof sort, label: string) => (
    <button
      key={key}
      type="button"
      aria-label={`按${label}排序模型费用`}
      aria-pressed={sort === key}
      onClick={() => setSort(key)}
      className={`min-h-[48px] shrink-0 rounded-full px-4 py-2 text-[15px] font-medium ${sort === key ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"}`}
    >
      {label}
    </button>
  );
  return (
    <div>
      <div className="flex items-center gap-2 px-1">
        <h3 className="sec-title flex-1">每模型费用</h3>
        {chip("spent", "花费")}
        {chip("price", "单价")}
        {chip("name", "名字")}
      </div>
      <div className="grp grp-divide mt-3 px-5">
        {models.map((m) => {
          const isOpen = open === m.name;
          const recs = recordCount(m.name);
          const inWindow =
            m.spentUsd === 0 ||
            (m.spentDate !== "" &&
              Date.parse(`${m.spentDate}T00:00:00`) >= start);
          const winLabel = win === "today" ? "今日" : win === "week" ? "本周" : "本月";
          return (
            <section key={m.name} aria-label={`${m.name} 费用明细`} className="py-3">
              <button
                type="button"
                aria-label={`${isOpen ? "收起" : "展开"} ${m.name} 费用明细`}
                aria-expanded={isOpen}
                onClick={() => setOpen(isOpen ? "" : m.name)}
                className="flex min-h-[56px] w-full items-center gap-3 text-left"
              >
                <span className="min-w-0 flex-1">
                  <span className="block break-words text-[16px] font-semibold leading-6 text-[var(--text)]">
                    {m.name}
                  </span>
                  <span className="block text-[13px] leading-5 text-[var(--dim)]">
                    {m.channel} · {m.status} · {m.window}
                  </span>
                </span>
                <span className="w-[46%] shrink-0 text-right">
                  <span className="block text-[18px] font-bold leading-6 tabular-nums text-[var(--text)]">
                    {m.spentUsd === null
                      ? "待核对"
                      : inWindow
                        ? usdText(m.spentUsd)
                        : "该窗无查账"}
                  </span>
                  <span className="block text-[12px] leading-4 text-[var(--faint)]">
                    {m.spentUsd !== null && !inWindow
                      ? `${winLabel}无查账记录 · 已知 ${usdText(m.spentUsd)}（${m.window}）`
                      : m.spentNote || "实际花费待核对"}
                  </span>
                </span>
                <span aria-hidden="true" className={`chevron text-[var(--faint)] ${isOpen ? "open" : ""}`}>
                  ▾
                </span>
              </button>
              {isOpen && (
                <div className="obs-panel pb-2 pt-1">
                  <DetailLine
                    label="单价"
                    value={
                      m.priceInUsdPerM === null && m.priceOutUsdPerM === null
                        ? m.priceNote || "待核对"
                        : `输入 $${m.priceInUsdPerM ?? "待核对"} / 输出 $${m.priceOutUsdPerM ?? "待核对"} 每百万 token${m.priceNote ? ` · ${m.priceNote}` : ""}`
                    }
                  />
                  <DetailLine label="用量" value={m.usageText || "待核对"} />
                  {m.calls !== null && <DetailLine label="次数" value={`${m.calls} 次`} />}
                  {m.tokensText && <DetailLine label="Token" value={m.tokensText} />}
                  <DetailLine label="时间窗" value={m.window || "待核对"} />
                  <DetailLine
                    label="实际花费"
                    value={`${usdText(m.spentUsd)}${m.spentNote ? ` · ${m.spentNote}` : ""}`}
                  />
                  <DetailLine label="剩余" value={m.remainText || "待核对"} />
                  {m.resetText && <DetailLine label="重置" value={m.resetText} />}
                  {recs !== null && (
                    <DetailLine
                      label="窗口内记录"
                      value={`${recs} 条`}
                    />
                  )}
                  {m.detail && <DetailLine label="说明" value={m.detail} />}
                </div>
              )}
            </section>
          );
        })}
      </div>
      <p className="mt-2 px-1 text-[13px] leading-5 text-[var(--faint)]">
        金额按查账日期落到所选时间窗；累计口径或窗外日期标「该窗无查账」，已知数在行内注明口径。点一行看单价、用量、剩余与重置；订阅摊销与查不到的都标待核对。
      </p>
    </div>
  );
}

function MemberCostList({ snap, win }: { snap: Snapshot; win: CostWindow }) {
  const {fnLabel, parseTime, usePrefsCtx}=useDeps();
  const { displayName } = usePrefsCtx();
  const [showAll, setShowAll] = useState(false);
  const start = costWindowStart(win);
  const rows = snap.routes
    .map((r) => ({
      name: r.name,
      model: r.model,
      fn: r.fn,
      count: r.nodes.filter((n) => (parseTime(n.time) ?? 0) >= start).length,
      total: r.nodes.length,
    }))
    .filter((r) => r.count > 0)
    .sort((a, b) => b.count - a.count);
  const shown = showAll ? rows : rows.slice(0, 12);
  const max = Math.max(1, ...rows.map((r) => r.count));
  return (
    <section aria-label="按成员统计" className="grp px-5 py-5">
      <h3 className="text-[17px] font-semibold text-[var(--text)]">按成员（谁在用、用什么模型）</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        条数是活动量，不是费用。
      </p>
      {rows.length === 0 ? (
        <p className="mt-3 text-[14px] leading-6 text-[var(--dim)]">这个时间窗里还没有记录。</p>
      ) : (
        <div className="mt-3 space-y-3">
          {shown.map((r) => (
            <div key={r.name}>
              <p className="flex flex-wrap items-baseline gap-x-2 text-[15px] text-[var(--text)]">
                <span className="font-semibold">{displayName(r.name)}</span>
                <span className="text-[13px] text-[var(--dim)]">
                  {fnLabel(r.fn)} · {r.model}
                </span>
                <span className="ml-auto tabular-nums text-[var(--dim)]">
                  {r.count} 条 · 共 {r.total} 条
                </span>
              </p>
              <div role="img" aria-label={`${displayName(r.name)} ${r.count} 条，占最多者 ${Math.round((r.count / max) * 100)}%`} className="mt-1 h-2 overflow-hidden rounded-full bg-[var(--surface-alt)]">
                <div
                  className="bar-fill h-full rounded-full bg-[var(--accent)]"
                  style={{ width: `${Math.max(2, (r.count / max) * 100)}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      )}
      {rows.length > 12 && (
        <button
          type="button"
          aria-expanded={showAll}
          aria-label={showAll ? "收起成员统计" : "展开全部成员统计"}
          onClick={() => setShowAll(!showAll)}
          className="mt-4 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
        >
          {showAll ? "收起" : `看全部 ${rows.length} 人`}
        </button>
      )}
    </section>
  );
}

function CostsPanel({
  snap,
  history,
  onRefreshCosts,
  refreshing,
}: {
  snap: Snapshot;
  history: HistoryPoint[];
  onRefreshCosts: () => void;
  refreshing: boolean;
}) {
  const {FreshLine, ApprovedDetail, ApprovedTabs, CostLiveCard, quotaWindows}=useDeps();
  const { spendCapPct, priceCapOutputUsdPerM } = snap.budget;
  const windows = quotaWindows(snap.quota);
  const [win, setWin] = useState<CostWindow>("week");
  const [costTab,setCostTab]=useState("bill");
  const winChip = (key: CostWindow, label: string) => (
    <button
      key={key}
      type="button"
      aria-label={`费用时间窗 ${label}`}
      aria-pressed={win === key}
      onClick={() => setWin(key)}
      className={`min-h-[48px] flex-1 rounded-full px-4 py-2 text-[15px] font-medium ${win === key ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"}`}
    >
      {label}
    </button>
  );
  return (
    <div className="wx3-costs space-y-3">
      <CostOverview snap={snap} />
      <div className="flex compact-tabs" role="group" aria-label="费用时间窗切换">{winChip("today", "今日")}{winChip("week", "本周")}{winChip("month", "本月")}</div>
      <div className="cost-hero" aria-label="费用总览">
        <div><b>{typeof snap.costs.balanceUsd === "number" && Number.isFinite(snap.costs.balanceUsd) ? `$${snap.costs.balanceUsd.toFixed(2)}` : "暂无"}</b><span>剩余额度（中转余额）</span></div>
        <div><b>{snap.quota.providers.length} 家</b><span>已连接</span></div>
        <div><b>{snap.quota.pending.length} 家</b><span>未连接</span></div>
      </div>
      <CostAlerts snap={snap} />
      <ApprovedTabs label="费用分类" value={costTab} onChange={setCostTab} items={[{id:"bill",label:"账单"},{id:"quota",label:"额度"},{id:"model",label:"模型"},{id:"member",label:"成员"}]}/>
      {costTab==="bill"&&<><DailyTrend snap={snap} win={win}/><ApprovedDetail title="实时会话费用"><CostLiveCard snap={snap}/></ApprovedDetail><LedgerCard live={snap.ledgerLive}/></>}
      {costTab==="model"&&<ModelCostList snap={snap} win={win}/>}
      {costTab==="member"&&<><MemberCostList snap={snap} win={win}/><ActivityHeatmap snap={snap} history={history}/></>}
      {costTab==="quota"&&<><QuotaBoard snap={snap} onRefreshCosts={onRefreshCosts} refreshing={refreshing}/>
      <p className="px-1 text-[14px] leading-6 text-[var(--dim)]">
        预算红线：所有钱最多用 {spendCapPct}% · 输出价超过 ${priceCapOutputUsdPerM}
        /百万 token 的模型禁用。
      </p>
      <h3 className="px-1 pt-2 sec-title">平台明细</h3>
      <div className="grp grp-divide px-5">
        {PLATFORMS.map((p) => {
          const quotaLine = quotaSummaryLine(snap, p.name);
          const big =
            p.name === "Claude Code" && typeof snap.costs.balanceUsd === "number" && Number.isFinite(snap.costs.balanceUsd)
              ? `$${snap.costs.balanceUsd.toFixed(2)}`
              : p.costBig;
          const { provider } = quotaForPlatform(snap, p.name);
          const wins = provider
            ? windows.filter((w) => w.providerLabel === provider.label && w.usedPct !== null)
            : [];
          const worst = wins.reduce<QuotaWindow | null>(
            (best, w) => (best === null || (w.usedPct ?? 0) > (best.usedPct ?? 0) ? w : best),
            null,
          );
          const barPct = worst ? worst.usedPct : p.costBarPct;
          return (
            <details key={p.name} aria-label={`${p.name} 费用额度`} className="wx3-platform-cost"><summary className="wx3-platform-summary">
                <span
                  aria-hidden="true"
                  className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-[var(--surface-alt)] text-[16px] font-bold text-[var(--text)]"
                >
                  {p.name.slice(0, 1)}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <span className="text-[16px] font-semibold text-[var(--text)]">{p.name}</span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-xs font-semibold ${p.tier.startsWith("高端") ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"}`}
                    >
                      {p.tier}
                    </span>
                  </p>
                  <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">{provider ? "已接入" : "待核对"}</p>
                </div>
                <div className="shrink-0 text-right">
                  <p className="text-[20px] font-bold leading-6 tabular-nums text-[var(--text)]">
                    {big}
                  </p>
                  <p className="text-[12px] leading-4 tabular-nums text-[var(--faint)]">
                    {p.costUpdated}
                  </p>
                </div>
              <span className="wx3-arrow" aria-hidden="true">›</span></summary><div className="wx3-detail-body"><p className="text-[13px] text-[var(--dim)]">{p.model} · {p.effort} · 谁在用：{p.who}</p>
              <p className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
                {quotaLine || p.costNote}
              </p>
              <div
                className="mt-2 h-2.5 overflow-hidden rounded-full bg-[var(--surface-alt)]"
                role="img"
                aria-label={
                  worst
                    ? `${p.name} ${worst.windowLabel}已用 ${worst.usedPct}%`
                    : p.costBarLabel
                }
              >
                {barPct !== null && barPct !== undefined ? (
                  <div
                    className="bar-fill h-full rounded-full"
                    style={{
                      width: `${Math.max(0, Math.min(100, barPct))}%`,
                      background: worst ? quotaTone(worst.usedPct).ring : "var(--accent)",
                    }}
                  />
                ) : (
                  <div
                    className="h-full w-full opacity-60"
                    style={{
                      background:
                        "repeating-linear-gradient(45deg, var(--border) 0 6px, transparent 6px 12px)",
                    }}
                  />
                )}
              </div>
              <p className="mt-1.5 flex flex-wrap gap-x-3 text-[13px] leading-5 text-[var(--dim)]">
                <span>
                  {worst ? `${worst.windowLabel}已用 ${worst.usedPct}%` : p.costBarLabel}
                </span>
                <span>{p.costUsed}</span>
              </p>
              {p.costBarPct === null && !provider && (
                <button
                  type="button"
                  aria-label={`刷新 ${p.name} 的额度`}
                  disabled={refreshing}
                  onClick={onRefreshCosts}
                  className="mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)] disabled:opacity-50"
                >
                  未连接 · 点这里请小总核对
                </button>
              )}
            </div></details>
          );
        })}
      </div>
      </>}
      {costTab==="bill"&&<section className="grp"><ApprovedDetail title="账单明细"><CostLedgerSection snap={snap}/></ApprovedDetail></section>}
            <details className="grp px-5 py-2">
        <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--accent)]">数据来源与抓取时间</summary>
      <section aria-label="额度抓取时间与来源" className="pb-3">
        <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">
          额度抓取时间与来源
        </h3>
        <div className="mt-1">
          <FreshLine iso={snap.quota.fetchedAt} label="额度抓取时间" />
        </div>
        <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
          来源：{snap.quota.source || "未记录"} · 已连接：
          {snap.quota.providers.map((p) => p.label || p.provider).join("、") ||
            "未连接"}
        </p>
        <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
          {snap.quota.pending.length > 0
            ? `未连接 ${snap.quota.pending.length} 家：${snap.quota.pending
                .map((p) => p.label || p.provider)
                .join("、")}`
            : "全部已连接。"}
        </p>
        <div className="mt-2 border-t border-[var(--border)] pt-2">
          <FreshLine iso={snap.costs.checkedAt} label="费用查账时间" />
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
            费用来源：{snap.costs.source || "未记录"}
          </p>
        </div>
      </section>
      </details>

    </div>
  );
}

function BudgetPanelInner({
  snap,
  history,
  onRefreshCosts,
  refreshing,
}: {
  snap: Snapshot;
  history: HistoryPoint[];
  onRefreshCosts: () => void;
  refreshing: boolean;
}) {
  const {DetailLine, ApprovedTabs, Plaque}=useDeps();
  const [section,setSection]=useState("cost");
  const { priceCapOutputUsdPerM, spendCapPct, compliant, banned } = snap.budget;
  const rawBalance = snap.costs.balanceUsd ?? snap.budget.relayUsd;
  const relayUsd = typeof rawBalance === "number" && Number.isFinite(rawBalance) ? rawBalance : null;
  const capUsd = relayUsd !== null ? (relayUsd * spendCapPct) / 100 : null;
  const [estimatePct,setEstimatePct]=useState<number|null>(null); const trialPct=estimatePct??spendCapPct;
  return (
    <div>
      <ApprovedTabs label="预算与资源" items={[{"id": "cost", "label": "费用"}, {"id": "budget", "label": "预算"}, {"id": "models", "label": "模型"}, {"id": "rules", "label": "规则"}]} value={section} onChange={setSection}/><div hidden={section!=="cost"}><CostsPanel snap={snap} history={history} onRefreshCosts={onRefreshCosts} refreshing={refreshing} /></div><div hidden={section!=="budget"}>
      <h3 className="mt-7 px-1 sec-title">预算</h3>
      <div className="mt-2 grid grid-cols-2 gap-2.5 sm:grid-cols-3">
        <Plaque value={relayUsd !== null ? `$${relayUsd.toFixed(2)}` : "—"} label="中转余额" />
        <Plaque
          value={`${spendCapPct}%`}
          label={capUsd !== null ? `可用上限 · $${capUsd.toFixed(2)}` : "可用上限"}
        />
        <div className="col-span-2 sm:col-span-1">
          <Plaque value={`≤$${priceCapOutputUsdPerM}`} label="价格红线 / 百万输出" />
        </div>
      </div>
      <div
        className="mt-4 h-2 overflow-hidden rounded-full bg-[var(--surface-alt)]"
        role="img"
        aria-label={`余额最多可用 ${spendCapPct}%，其余 ${100 - spendCapPct}% 不动`}
      >
        <div className="bar-fill h-full bg-[var(--accent)]" style={{ width: `${spendCapPct}%` }} />
      </div>
      <p className="mt-1.5 text-[13px] text-[var(--dim)]">
        深色段可用上限 <span className="font-semibold tabular-nums text-[var(--text)]">{spendCapPct}%</span>
        {" · "}浅色段不动{" "}
        <span className="font-semibold tabular-nums text-[var(--text)]">{100 - spendCapPct}%</span>
      </p>

      <div className="grp mt-3 space-y-3 p-4"><div className="flex justify-between items-center gap-2"><b>预算比例预估</b><span className="tabular-nums">{trialPct}%</span></div><input aria-label="预算比例预估" type="range" min={0} max={100} value={trialPct} onChange={e=>setEstimatePct(Number(e.target.value))} className="min-h-[44px] w-full accent-[var(--accent)]"/><div aria-hidden="true" className="h-3 rounded-full bg-[var(--surface-alt)] overflow-hidden"><div className="h-full bg-[var(--accent)]" style={{width:`${trialPct}%`,transition:"width 180ms"}}/></div><div className="grid grid-cols-2 gap-2 text-sm"><DetailLine label="预估可用" value={relayUsd===null?"未知":`$${(relayUsd*trialPct/100).toFixed(2)}`}/><DetailLine label="预估保留" value={relayUsd===null?"未知":`$${(relayUsd*(100-trialPct)/100).toFixed(2)}`}/></div><p className="text-xs text-[var(--dim)]">试算，不改变预算。</p><button type="button" className="min-h-[44px] px-2 text-[var(--accent)]" onClick={()=>setEstimatePct(null)}>恢复现行比例</button></div>
      {snap.ledger.length > 0 && (
        <>
          <h3 className="mt-7 px-1 sec-title">流水</h3>
          <div className="grp grp-divide mt-3 px-5">
            {snap.ledger.map((row) => (
              <div key={row.item} className="py-2.5 text-sm sm:flex sm:flex-wrap sm:items-baseline sm:gap-x-3">
                <span className="block font-medium text-[var(--text)] sm:w-28 sm:shrink-0">{row.item}</span>
                <span className="mt-0.5 flex flex-wrap gap-x-3 sm:mt-0 sm:contents">
                  <span className="text-[var(--dim)]">{row.budget}</span>
                  <span className="font-medium text-[var(--text)]">{row.used}</span>
                  <span className="text-[var(--dim)] sm:ml-auto">{row.alert}</span>
                </span>
              </div>
            ))}
          </div>
        </>
      )}

      </div><div hidden={section!=="models"}><div className="mt-3 grid gap-6 sm:grid-cols-2">
        <div>
          <h3 className="text-sm font-semibold text-[var(--text)]">
            合规可用 <span className="font-normal tabular-nums text-[var(--faint)]">{compliant.length}</span>
          </h3>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {compliant.map((m) => (
              <span key={m} className="rounded-full border border-[var(--border)] px-2.5 py-1 text-[13px] text-[var(--text)]">
                {m}
              </span>
            ))}
            {compliant.length === 0 && <span className="text-sm text-[var(--dim)]">无记录</span>}
          </div>
        </div>
        <div>
          <h3 className="text-sm font-semibold text-[var(--text)]">
            已停用 <span className="font-normal tabular-nums text-[var(--faint)]">{banned.length}</span>
          </h3>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {banned.map((m) => (
              <span key={m} className="rounded-full bg-[var(--surface-alt)] px-2.5 py-1 text-[13px] text-[var(--dim)] line-through">
                {m}
              </span>
            ))}
            {banned.length === 0 && <span className="text-sm text-[var(--dim)]">无记录</span>}
          </div>
        </div>
      </div>

      </div><div hidden={section!=="rules"}>{snap.roles.length > 0 && (
        <>
          <h3 className="mt-7 text-sm font-semibold text-[var(--text)]">职务</h3>
          <div className="mt-1 divide-y divide-[var(--border)]">
            {snap.roles.map((r) => (
              <div key={r.role} className="py-2.5 text-sm sm:flex sm:flex-wrap sm:items-baseline sm:gap-x-3">
                <span className="block font-medium text-[var(--text)] sm:w-32 sm:shrink-0">{r.role}</span>
                <span className="mt-0.5 block min-w-0 break-words text-[var(--dim)] sm:mt-0 sm:flex-1">{r.assignee}</span>
              </div>
            ))}
          </div>
        </>
      )}
      {snap.notes.length > 0 && (
        <>
          <h3 className="mt-7 text-sm font-semibold text-[var(--text)]">备注</h3>
          <ul className="mt-1 space-y-1.5 text-sm leading-6 text-[var(--dim)]">
            {snap.notes.map((n, i) => (
              <li key={i} className="break-words">{n}</li>
            ))}
          </ul>
        </>
      )}
      {snap.opportunities.length > 0 && (
        <>
          <h3 className="mt-7 text-sm font-semibold text-[var(--text)]">机会</h3>
          <ul className="mt-1 space-y-1.5 text-sm leading-6 text-[var(--dim)]">
            {snap.opportunities.map((n, i) => (
              <li key={i} className="break-words">{n}</li>
            ))}
          </ul>
        </>
      )}
    </div></div>
  );
}

function EvalPanelInner({ snap, bots }: { snap: Snapshot; bots: Bot[] }) {
  const {DetailLine, FreshLine, ApprovedTabs, shortModel}=useDeps();
  const [metric,setMetric]=useState("done"); const [selected,setSelected]=useState("");
  const byModel = new Map<
    string,
    { total: number; done: number; report: number; people: Set<string> }
  >();
  for (const m of snap.messages) {
    const model = shortModel(m.model);
    if (!model || model === "模型未记录") continue;
    const row = byModel.get(model) ?? {
      total: 0,
      done: 0,
      report: 0,
      people: new Set<string>(),
    };
    row.total += 1;
    if (m.kind === "done") row.done += 1;
    if (m.kind === "report") row.report += 1;
    row.people.add(m.from);
    byModel.set(model, row);
  }
  const rows = [...byModel.entries()]
    .map(([model, r]) => ({
      model,
      ...r,
      people: r.people.size,
      roster: bots.filter((b) => shortModel(b.model) === model).length,
    }))
    .sort((a, b) => b.done + b.report - (a.done + a.report) || b.total - a.total);
  const value=(r:typeof rows[number])=>metric==="done"?r.done:metric==="report"?r.report:r.total;
  const ranked=[...rows].sort((a,b)=>value(b)-value(a)); const peak=Math.max(1,...ranked.map(value)); const chosen=ranked.find(r=>r.model===selected)||ranked[0];
  return <div className="space-y-3"><section aria-label="模型评测榜" className="grp px-4 py-3"><h3 className="text-[17px] font-semibold">评测榜</h3><p className="wx3-meta">按 {snap.messages.length} 条记录统计</p><ApprovedTabs label="模型活动指标" value={metric} onChange={setMetric} items={[{id:"done",label:"交活"},{id:"report",label:"汇报"},{id:"total",label:"记录量"}]}/>{ranked.length?ranked.map(r=><button type="button" key={r.model} aria-pressed={chosen?.model===r.model} onClick={()=>setSelected(r.model)} style={{width:"100%",minHeight:48,padding:"10px 0",textAlign:"left"}}><span style={{display:"flex",justifyContent:"space-between",gap:8}}><span className="min-w-0 break-words">{r.model}</span><b className="shrink-0 tabular-nums">{value(r)}</b></span><span aria-hidden="true" style={{display:"block",height:9,background:"var(--surface-alt)",borderRadius:4,overflow:"hidden",marginTop:5}}><span style={{display:"block",height:"100%",width:`${value(r)/peak*100}%`,background:chosen?.model===r.model?"var(--accent)":"var(--dim)",transition:"width .18s ease"}}/></span></button>):<p className="wx3-meta">没有带模型名的记录。</p>}{chosen&&<div className="border-t border-[var(--border)] pt-3"><b>{chosen.model}</b><DetailLine label="交活 / 汇报 / 记录" value={`${chosen.done} / ${chosen.report} / ${chosen.total}`}/><DetailLine label="记录中使用人数 / 名单人数" value={`${chosen.people} / ${chosen.roster}`}/><DetailLine label="质量评分" value="暂无"/>{chosen.total<5&&<p className="wx3-meta">样本较少</p>}</div>}</section><FreshLine iso={snap.updated} label="记录数据时间"/></div>;

}

function CostLedgerSection({ snap, initialDay="" }: { snap: Snapshot; initialDay?:string }) {
  const {DetailLine, ApprovedTabs, BottomSheet, fmtTokens, listTimeLabel}=useDeps();
  const queryClient = useQueryClient();
  const [section,setSection]=useState("rows"); const [channel,setChannel]=useState("all"); const [whoFilter,setWhoFilter]=useState("all"); const [selectedRow,setSelectedRow]=useState<Snapshot["costLive"]["rows"][number]|null>(null); const [recordOpen,setRecordOpen]=useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [form, setForm] = useState({ who: "", model: "", channel: "metered" as "subscription" | "free" | "metered" | "preset", costUsd: "", taskId: "", note: "" });
  const live = snap.costLive;
  const record = useMutation({
    mutationFn: (args: Parameters<typeof api.recordCost>[0]) => api.recordCost(args),
    onSuccess: () => {
      setError("");
      setNotice("记上了。");
      queryClient.invalidateQueries({ queryKey: ["live"] });
    },
    onError: (e) => {
      setNotice("");
      setError(`没记上：${e instanceof Error ? e.message : "服务异常"}。`);
    },
  });
  const inputCls =
    "mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]";
  const [dayFilter,setDayFilter]=useState(initialDay);
  const rowDay=(ts:string)=>{const d=new Date(ts);return ts&&Number.isFinite(d.getTime())?`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`:"未知日期"};
  const baseRows=live.rows.map((r,i)=>({r,i})).filter(({r})=>(channel==="all"||r.channel===channel)&&(whoFilter==="all"||(r.who||"unknown")===whoFilter));
  const days=Array.from(new Set<string>(baseRows.map(({r})=>rowDay(r.ts)))).sort().map(day=>({day,sum:baseRows.filter(({r})=>rowDay(r.ts)===day).reduce((v,{r})=>v+r.usd,0)}));
  const filteredRows=baseRows.filter(({r})=>!dayFilter||rowDay(r.ts)===dayFilter);
  const aa = live.amountAccount;
  return (
    <div className="mt-3 border-t border-[var(--border)] pt-3">
      <ApprovedTabs label="费用流水" items={[{"id": "rows", "label": "流水"}, {"id": "est", "label": "摊销估算"}]} value={section} onChange={setSection}/><div hidden={section!=="est"}>{aa && aa.channels.length > 0 && (
        <div className="mb-3">
          <p className="text-[15px] font-semibold text-[var(--text)]">金额口径（摊销估算）</p>
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
            {aa.estimateNote || "订阅按月费摊销、按量按实价、免费记 0；估算不是实付。"}
          </p>
          <ul className="grp-divide mt-1">
            {aa.channels.map((c) => (
              <li key={c.label} className="flex flex-wrap items-baseline gap-x-2 py-2 text-[14px] leading-6">
                <span className="min-w-0 flex-1 text-[var(--text)]">{c.label}</span>
                <span className="tabular-nums font-medium text-[var(--text)]">
                  {(typeof c.amount !== "number" || !Number.isFinite(c.amount))
                    ? c.amountStatus || "待填"
                    : `${c.currency} ${c.amount.toFixed(2)}`}
                </span>
                <span className="w-full text-[13px] tabular-nums text-[var(--dim)]">
                  {c.rows} 行 · {fmtTokens(c.tokensTotal)} token
                  {c.creditsUsed !== null ? ` · ${c.creditsUsed} credits` : ""}
                  {c.missingConfig.length > 0 ? ` · 待填 ${c.missingConfig.join("/")}` : ""}
                </span>
              </li>
            ))}
          </ul>
          {Object.entries(aa.totalsByCurrency as Record<string, number>).length > 0 && (
            <p className="mt-1 text-[13px] tabular-nums text-[var(--dim)]">
              已算渠道合计（不同币种不相加）：
              {Object.entries(aa.totalsByCurrency as Record<string, number>)
                .map(([cur, v]) => `${cur} ${v.toFixed(2)}`)
                .join(" · ")}
            </p>
          )}
        </div>
      )}
      </div><div hidden={section!=="rows"}>
      <div className="flex items-center justify-between gap-2"><p className="text-[15px] font-semibold text-[var(--text)]">账单明细</p><button type="button" aria-haspopup="dialog" className="min-h-[44px] px-2 text-[var(--accent)]" onClick={()=>setRecordOpen(true)}>+ 记账</button></div>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        订阅和免费只记用量。记错了用负数冲正。
      </p>
      <div className="mt-3 flex flex-wrap gap-2"><select aria-label="流水渠道" value={channel} onChange={e=>{setChannel(e.target.value)}} className={inputCls}><option value="all">所有渠道</option>{[...new Set<string>(live.rows.map(r=>r.channel))].map(c=><option key={c} value={c}>{c||"未记录"}</option>)}</select><select aria-label="流水成员" value={whoFilter} onChange={e=>{setWhoFilter(e.target.value)}} className={inputCls}><option value="all">所有成员</option>{[...new Set<string>(live.rows.map(r=>r.who||"unknown"))].map(w=><option key={w} value={w}>{w==="unknown"?"归属不明":w}</option>)}</select></div>
      {days.length>0&&<div className="mt-3 space-y-2"><div className="flex justify-between gap-2 text-sm"><b>按日净额</b><button type="button" onClick={()=>setDayFilter("")} className="min-h-[44px] px-2 text-[var(--accent)]">{dayFilter?"清除日期筛选":"全部日期"}</button></div><div className="flex overflow-x-auto gap-2 pb-2">{days.map(d=><button type="button" key={d.day} aria-pressed={dayFilter===d.day} aria-label={`${d.day} 净额 $${d.sum.toFixed(2)}${dayFilter===d.day?"，已选中，再点清除筛选":"，点看当天流水"}`} onClick={()=>setDayFilter(dayFilter===d.day?"":d.day)} className="flex min-w-[66px] flex-col items-center justify-end gap-1 rounded-lg border p-1" style={{borderColor:dayFilter===d.day?"var(--accent)":"var(--border)"}}><span className="text-xs tabular-nums">${d.sum.toFixed(2)}</span><span className="flex h-16 w-5 items-end rounded-sm bg-[var(--surface-alt)]"><span className="block w-full rounded-sm" style={{height:`${Math.abs(d.sum)/Math.max(.01,...days.map(x=>Math.abs(x.sum)))*100}%`,background:d.sum<0?"var(--red)":"var(--accent)"}}/></span><span className="text-xs">{d.day==="未知日期"?d.day:d.day.slice(5)}</span></button>)}</div><p className="text-xs text-[var(--dim)]">仅显示有记录的日期，负数为净冲正，未记录日期不补零。</p></div>}
      {dayFilter&&<p className="wx3-meta">日期：{dayFilter} <button type="button" className="min-h-[44px] underline" onClick={()=>setDayFilter("")}>清除日期</button></p>}<p className="mt-3 text-sm text-[var(--dim)]">当前筛选金额</p><div className="text-2xl font-semibold tabular-nums">{filteredRows.length?`$${filteredRows.reduce((v,{r})=>v+r.usd,0).toFixed(2)}`:"暂无匹配记录"}</div>
      <div className="grp-divide mt-2">{[...filteredRows].reverse().map(({r,i})=><button type="button" key={i} aria-haspopup="dialog" aria-label={`查看账单详情：${r.who||"归属不明"} $${r.usd.toFixed(2)}`} onClick={()=>setSelectedRow(r)} className="flex min-h-[52px] w-full items-center gap-2 py-2 text-left"><span className="min-w-0 flex-1"><b className="block break-words">{r.who||"归属不明"}</b><span className="block break-words text-sm text-[var(--dim)]">{r.model||"未记录模型"} · {r.channel||"未记录渠道"} · {r.ts?listTimeLabel(r.ts):"未知时间"}</span></span><span className="tabular-nums">${r.usd.toFixed(2)} ›</span></button>)}</div>
      {filteredRows.length===0&&<p className="text-sm text-[var(--dim)]">暂无匹配流水。</p>}
      <BottomSheet open={selectedRow!==null} title="账单详情" onClose={()=>setSelectedRow(null)}>{selectedRow!==null&&(()=>{const r=selectedRow;return <div className="space-y-3 py-3"><div className="text-3xl tabular-nums">${r.usd.toFixed(2)}</div>{[["成员",r.who],["模型",r.model],["渠道",r.channel],["时间",r.ts],["任务",r.taskId],["备注",r.note]].map(([k,v])=><DetailLine key={k} label={k} value={v||"未记录"}/>)}{r.usd>0&&<button type="button" className="min-h-[48px] px-2 text-[var(--accent)]" onClick={()=>{setForm({who:r.who||"",model:r.model||"",channel:["metered","subscription","free","preset"].includes(r.channel)?r.channel as typeof form.channel:"metered",costUsd:String(-r.usd),taskId:r.taskId||"",note:"冲正依据："});setSelectedRow(null);setRecordOpen(true)}}>准备负数冲正</button>}</div>})()}</BottomSheet>
      <BottomSheet open={recordOpen} title="新增账目 / 冲正" onClose={()=>setRecordOpen(false)}>
      <div className="mt-3 space-y-2">
        <div className="flex flex-wrap gap-2">
          <label className="min-w-[130px] flex-1 text-sm text-[var(--dim)]">
            队员中文名（分不清留空）
            <input {...FIELDS.recordCost.who} type="text" aria-label="记账队员" value={form.who}
              onChange={(e) => setForm({ ...form, who: e.target.value })} className={inputCls} />
          </label>
          <label className="min-w-[130px] flex-1 text-sm text-[var(--dim)]">
            模型
            <input {...FIELDS.recordCost.model} type="text" aria-label="记账模型" value={form.model}
              onChange={(e) => setForm({ ...form, model: e.target.value })} className={inputCls} />
          </label>
        </div>
        <div className="flex flex-wrap gap-2">
          <label className="min-w-[130px] flex-1 text-sm text-[var(--dim)]">
            渠道
            <select aria-label="记账渠道" value={form.channel}
              onChange={(e) => setForm({ ...form, channel: e.target.value as typeof form.channel })}
              className={inputCls}>
              <option value="metered">按量付费</option>
              <option value="subscription">订阅（记额度消耗）</option>
              <option value="free">免费（记额度消耗）</option>
              <option value="preset">预置钥匙</option>
            </select>
          </label>
          <label className="min-w-[130px] flex-1 text-sm text-[var(--dim)]">
            金额（美元，订阅/免费填 0 并在备注写额度）
            <input {...FIELDS.recordCost.costUsd} type="number" step="0.01" aria-label="记账金额" value={form.costUsd}
              onChange={(e) => setForm({ ...form, costUsd: e.target.value })} className={inputCls} />
          </label>
        </div>
        <div className="flex flex-wrap gap-2">
          <label className="min-w-[130px] flex-1 text-sm text-[var(--dim)]">
            任务（可空）
            <input {...FIELDS.recordCost.taskId} type="text" aria-label="记账任务" value={form.taskId}
              onChange={(e) => setForm({ ...form, taskId: e.target.value })} className={inputCls} />
          </label>
          <label className="min-w-[160px] flex-1 text-sm text-[var(--dim)]">
            备注（来源/口径）
            <input {...FIELDS.recordCost.note} type="text" aria-label="记账备注" value={form.note}
              placeholder="比如：查账余额差" onChange={(e) => setForm({ ...form, note: e.target.value })}
              className={inputCls} />
          </label>
        </div>
        {notice && <p role="status" className="text-[14px] font-medium text-[var(--text)]">{notice}</p>}
        {error && <p role="alert" className="text-[14px] text-[var(--red)]">{error}</p>}
        <button type="button" aria-label="记一笔" disabled={record.isPending}
          onClick={() => {
            const usd = Number(form.costUsd);
            if (form.costUsd.trim() === "" || !Number.isFinite(usd)) {
              setError("金额得填数字；订阅/免费填 0，额度写备注。");
              return;
            }
            record.mutate({
              who: form.who.trim(), model: form.model.trim(), channel: form.channel,
              costUsd: usd, taskId: form.taskId.trim(), note: form.note.trim(),
            });
          }}
          className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50">
          记一笔
        </button>
      </div>
    </BottomSheet></div></div>
  );
}
export function PlatformsPanel({deps,...props}:any){return <DepsCtx.Provider value={deps}><PlatformsPanelInner {...props}/></DepsCtx.Provider>}
export function BudgetPanel({deps,...props}:any){return <DepsCtx.Provider value={deps}><BudgetPanelInner {...props}/></DepsCtx.Provider>}
export function EvalPanel({deps,...props}:any){return <DepsCtx.Provider value={deps}><EvalPanelInner {...props}/></DepsCtx.Provider>}
