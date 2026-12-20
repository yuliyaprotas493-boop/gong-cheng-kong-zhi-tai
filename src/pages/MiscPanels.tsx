// 按页懒拆（2026-12-18 工部大规模8）：架构日志/事件流/记忆审计/远程直连/记忆时间线
// 五个非首屏面板从 App.tsx 抽出，点开才下载本 chunk，首屏主包不背。
// 共享小件（页签/详情/子页壳/新鲜度行/复制路径行/图标/文本清洗）由
// App 注入 deps，避免为拆页先搬一整套共享层；面板内部逻辑与 UI 原样。
import { useEffect, useRef, useState, type ComponentType } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { api, FIELDS } from "../api";
import { returnFocusFromCollapse } from "../focusCollapse";
// Icon 的 d 传的是图标名（与 App 内 ICON 映射同值），本地只留本页用到的三名。
const ICON = { search: "search", x: "x", chevDown: "chevDown" };

export type MiscDeps = {
  ApprovedTabs: ComponentType<any>;
  ApprovedDetail: ComponentType<any>;
  HomeSubpage: ComponentType<any>;
  FreshLine: ComponentType<any>;
  CopyPathRow: ComponentType<any>;
  Icon: ComponentType<any>;
  DetailLine: ComponentType<any>;
  IndexReminderCard: ComponentType<any>;
  FileTransferSection: ComponentType<any>;
  BrowserExecutionReplay: ComponentType<any>;
  usePrefsCtx: () => any;
  BottomSheet: ComponentType<any>;
  ScreenshotAsk: ComponentType<any>;
  humanizeLog: (raw: string) => string;
  newRoomMsgId: () => string;
  listTimeLabel: (value: string) => string;
  clockText: (value: string) => string;
  cleanRecordText: (text: string) => string;
};

const ARCH_LOG_ENTRIES: {
  date: string;
  type: "版本更新" | "架构归档" | "制度变更" | "产物登记";
  title: string;
  replaces: string;
  owner: string;
}[] = [
  {
    date: "2026-12-14",
    type: "制度变更",
    title: "三区/产物/日志总索引 INDEX.md+index.json（519条，build-index.py重跑更新）",
    replaces: "各区自己翻目录找文件",
    owner: "总控",
  },
  {
    date: "2026-12-14",
    type: "制度变更",
    title: "版本同步知识+旧架构归档日志+三区划分（共同/单独/产物）",
    replaces: "目录文件各写一份、旧知识留在现行文件",
    owner: "总控",
  },
  {
    date: "2026-12-14",
    type: "架构归档",
    title: "BASIC-INFO 旧版与 qoder 旧部署规矩归档",
    replaces: "build-liquid-glass-c 旧目录、旧 Qoder 站、钥匙不吊销定案",
    owner: "总控",
  },
  {
    date: "2026-12-14",
    type: "版本更新",
    title: "测试站 v1.3.164 RC6+界面第一批，限额钥匙自动切回",
    replaces: "旧预置钥匙",
    owner: "总控",
  },
  {
    date: "2026-12-14",
    type: "版本更新",
    title: "控制台白底重做+额度看板+奖惩榜+群聊复刻",
    replaces: "米黄日志式界面、额度手动填数",
    owner: "总控",
  },
  {
    date: "2026-12-13",
    type: "架构归档",
    title: "固定组件取消",
    replaces: "[选]灰卡固定套路",
    owner: "我",
  },
];

const ARCH_LOG_TYPE_COLOR: Record<string, string> = {
  版本更新: "#0e9f6e",
  架构归档: "#b54708",
  制度变更: "#9a4b27",
  产物登记: "#7c5cd6",
};

const INDEX_ZONES = [
  { name: "单独工作区 · Codex", path: "work/agents/codex/", count: 447 },
  { name: "单独工作区 · Qoder", path: "work/agents/qoder/", count: 65 },
  { name: "共同工作区", path: "work/agents/shared/", count: 11 },
  { name: "三区入口", path: "work/agents/", count: 5 },
];
const INDEX_KINDS = [
  { name: "任务书", count: 319 },
  { name: "报告", count: 152 },
  { name: "日志", count: 39 },
  { name: "守则/现行", count: 11 },
  { name: "其他", count: 6 },
  { name: "产物", count: 1 },
];
// 索引里点名的入口与共同文件（搜索能对上的索引名；全量 528 条在 index.json）。
const INDEX_NAMED = [
  { name: "INDEX.md 总索引（人读）", path: "work/agents/INDEX.md", zone: "三区入口" },
  { name: "index.json 总索引（机器读，历史登记）", path: "work/agents/index.json", zone: "三区入口" },
  { name: "build-index.py 索引生成器（重跑更新）", path: "work/agents/build-index.py", zone: "三区入口" },
  { name: "README.md 三区说明", path: "work/agents/README.md", zone: "三区入口" },
  { name: "BASIC-INFO.md", path: "work/agents/BASIC-INFO.md", zone: "三区入口" },
  { name: "COMMON-RULES.md 共同守则", path: "work/agents/shared/COMMON-RULES.md", zone: "共同工作区" },
  { name: "CURRENT.md 入口", path: "work/agents/shared/CURRENT.md", zone: "共同工作区" },
  { name: "ARCH-LOG.md 架构日志（人读）", path: "work/agents/shared/ARCH-LOG.md", zone: "共同工作区" },
  { name: "arch-log.json 架构日志（机器读）", path: "work/agents/shared/arch-log.json", zone: "共同工作区" },
  { name: "产物区登记 INDEX.md", path: "work/agents/shared/artifacts/INDEX.md", zone: "共同工作区 · 产物" },
];

export function ArchLogPanel({deps}:{deps:MiscDeps}) {
  const {ApprovedDetail,FreshLine,CopyPathRow,Icon}=deps;
  const [filter, setFilter] = useState<string>("全部");
  const [query, setQuery] = useState("");
  const [openIdx, setOpenIdx] = useState<number | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const q = query.trim().toLowerCase();
  const filters = ["全部", "版本更新", "架构归档", "制度变更", "产物登记"];
  const shown = ARCH_LOG_ENTRIES.filter(
    (e) =>
      (filter === "全部" || e.type === filter) &&
      (!q ||
        `${e.date} ${e.type} ${e.title} ${e.replaces} ${e.owner}`
          .toLowerCase()
          .includes(q)),
  );
  const namedHits = q
    ? INDEX_NAMED.filter((n) =>
        `${n.name} ${n.path} ${n.zone}`.toLowerCase().includes(q),
      )
    : [];
  const zoneHits = q
    ? INDEX_ZONES.filter((z) =>
        `${z.name} ${z.path}`.toLowerCase().includes(q),
      )
    : [];
  const kindHits = q
    ? INDEX_KINDS.filter((k) => k.name.toLowerCase().includes(q))
    : [];
  const total = INDEX_ZONES.reduce((a,z)=>a+z.count,0);
  const currentQ=useQuery({queryKey:["work-file","agents/shared/CURRENT.md"],queryFn:()=>api.readWorkFile({path:"agents/shared/CURRENT.md"})});
  const indexQ=useQuery({queryKey:["work-file","agents/index.json"],queryFn:()=>api.readWorkFile({path:"agents/index.json"})});
  const indexCount=(()=>{try{if(indexQ.data?.truncated||indexQ.data?.error)return null;const x=JSON.parse(indexQ.data?.text||"");return Array.isArray(x)?x.length:Array.isArray(x.entries)?x.entries.length:null;}catch{return null;}})();
  return (
    <div className="space-y-7">
      {/* 现行版本卡 */}
      <section aria-label="现行版本" className="grp px-5 py-5">
        <p className="text-[13px] font-medium text-[var(--dim)]">
          当前工程情况
        </p>
        <p className="mt-1 text-[28px] font-bold leading-9 tracking-tight text-[var(--text)]">
          {currentQ.isPending?"读取中…":currentQ.isError||currentQ.data?.error?"读取失败":currentQ.data?.text?"已读取":"暂无内容"}
        </p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          历史登记不等于当前部署版本。
        </p>
        {(currentQ.isError||currentQ.data?.error)&&<p role="alert" className="mt-2 text-[14px] leading-6 text-[var(--red)]">当前情况读取失败：{currentQ.data?.error||"服务异常"}，这不是空内容。<button type="button" aria-busy={currentQ.isFetching||undefined} disabled={currentQ.isFetching} onClick={()=>void currentQ.refetch()} className="ml-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 font-medium text-[var(--accent)] disabled:opacity-50">重新读取</button></p>}
        {currentQ.data?.text&&!currentQ.data.error&&<ApprovedDetail title="查看原文"><pre className="whitespace-pre-wrap break-all text-sm">{currentQ.data.text}</pre>{currentQ.data.truncated&&<p>内容已截断</p>}</ApprovedDetail>}
        <details className="mt-2">
          <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--accent)]">派活前先读的三份文件（路径在里面）</summary>
        <ol className="mt-1 space-y-2.5">
          {[
            ["1", "共同守则", "work/agents/shared/COMMON-RULES.md"],
            ["2", "当前情况", "work/agents/shared/CURRENT.md"],
            ["3", "自己单独工作区 AGENTS.md → 任务书（在总索引按编号/关键词查）", ""],
          ].map(([n, label, path]) => (
            <li key={n} className="flex items-start gap-3">
              <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-[var(--accent)] text-[13px] font-semibold text-[var(--on-accent)]">
                {n}
              </span>
              <span className="min-w-0 flex-1 pt-0.5">
                <span className="block text-[15px] font-medium leading-6 text-[var(--text)]">
                  {label}
                </span>
                {path && (
                  <span className="block break-all font-mono text-[12px] leading-5 text-[var(--dim)]">
                    {path}
                  </span>
                )}
              </span>
            </li>
          ))}
        </ol>
        </details>
      </section>

      {/* 总索引卡：默认折叠，路径与口径说明在里面，日志时间线回首屏 */}
      <details aria-label="总索引" className="grp px-5 py-2">
        <summary className="flex min-h-[48px] cursor-pointer items-center text-[16px] font-semibold text-[var(--text)]">总索引 · {indexQ.isError||indexQ.data?.error?"读取失败":indexCount===null?"当前数量未知":`${indexCount} 条（本次读取）`}</summary>
        <div className="pb-4 pt-1">
        {(indexQ.isError||indexQ.data?.error)&&<p role="alert" className="pb-2 text-[14px] leading-6 text-[var(--red)]">总索引读取失败：{indexQ.data?.error||"服务异常"}，下面是历史登记汇总，不是本次读取结果。<button type="button" aria-busy={indexQ.isFetching||undefined} disabled={indexQ.isFetching} onClick={()=>void indexQ.refetch()} className="ml-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 font-medium text-[var(--accent)] disabled:opacity-50">重新读取</button></p>}
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h3 className="text-[20px] font-bold leading-7 text-[var(--text)]">
            总索引
          </h3>
          <p className="text-[15px] text-[var(--dim)]">
            历史登记 <span className="font-semibold text-[var(--text)]">{total}</span> 条 · 非实时统计
          </p>
        </div>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          取东西先查索引，不用各区翻目录。人读 INDEX.md，机器读
          历史归档。
        </p>
        <div className="mt-2">
          <FreshLine iso="2026-12-14T11:42:00+00:00" label="历史索引生成时间" />
        </div>
        <div className="mt-4 space-y-3">
          {INDEX_ZONES.map((z) => (
            <div key={z.path}>
              <div className="flex items-baseline justify-between gap-3">
                <span className="min-w-0 text-[15px] font-medium text-[var(--text)] [overflow-wrap:anywhere]">
                  {z.name}
                </span>
                <span className="shrink-0 text-[14px] tabular-nums text-[var(--dim)]">
                  {z.count} 件
                </span>
              </div>
              <div
                aria-hidden="true"
                className="mt-1.5 h-2 overflow-hidden rounded-full bg-[var(--surface-alt)]"
              >
                <div
                  className="bar-fill h-full rounded-full bg-[var(--accent)]"
                  style={{ width: `${Math.max(1.5, (z.count / total) * 100)}%` }}
                />
              </div>
              <p className="mt-1 break-all font-mono text-[12px] leading-5 text-[var(--faint)]">
                {z.path}
              </p>
            </div>
          ))}
        </div>
        <div className="mt-5 flex flex-wrap gap-2" aria-label="类型分布">
          {INDEX_KINDS.map((k) => (
            <span
              key={k.name}
              className="rounded-full bg-[var(--surface-alt)] px-3 py-1.5 text-[13px] font-medium text-[var(--text)]"
            >
              {k.name}{" "}
              <span className="tabular-nums text-[var(--dim)]">{k.count}</span>
            </span>
          ))}
        </div>
        <div className="mt-5 space-y-2">
          <CopyPathRow path="work/agents/INDEX.md" label="总索引 · 人读" />
          <CopyPathRow
            path="work/agents/index.json"
            label="总索引 · 机器读"
          />
          <CopyPathRow
            path="work/agents/build-index.py"
            label="索引生成器 · 重跑更新"
          />
        </div>
        <p className="mt-4 text-[13px] leading-5 text-[var(--dim)]">
          页面只显汇总。
          关键词。
        </p>
        </div>
      </details>

      {/* 搜索 + 筛选 */}
      <section aria-label="日志时间线">
        <h3 className="sec-title px-1">历史日志时间线</h3><p className="wx3-meta">历史登记</p>
        <p className="px-1 pt-1 text-[14px] leading-6 text-[var(--dim)]">
          版本更新、架构归档、制度变更倒序记在这里，旧东西替代了什么写清楚。
        </p>
        <div className="mt-4 flex min-h-[56px] items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--surface)] py-1.5 pl-5 pr-2 shadow-[0_4px_20px_rgba(0,0,0,0.05)]">
          <span className="shrink-0 text-[var(--text)]">
            <Icon d={ICON.search} size={20} />
          </span>
          <input
            ref={searchRef}
            type="text"
            inputMode="search"
            aria-label="搜索日志和索引条目名"
            placeholder="搜索日志 / 索引条目名"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Escape" && query) { e.preventDefault(); setQuery(""); } }}
            className="ph-center min-w-0 flex-1 bg-transparent text-[16px] text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
          {query && (
            <button
              type="button"
              aria-label="清空搜索"
              onClick={() => { setQuery(""); searchRef.current?.focus(); }}
              className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--surface-alt)]"
            >
              <Icon d={ICON.x} size={18} />
            </button>
          )}
        </div>
        <div
          className="chips-scroll -mx-1 mt-3 flex gap-2 overflow-x-auto px-1 pb-1"
          role="group"
          aria-label="按类型筛选日志"
        >
          {filters.map((f) => {
            const count =
              f === "全部"
                ? ARCH_LOG_ENTRIES.length
                : ARCH_LOG_ENTRIES.filter((e) => e.type === f).length;
            const active = filter === f;
            return (
              <button
                key={f}
                type="button"
                aria-pressed={active}
                aria-label={`只看${f}`}
                onClick={() => setFilter(f)}
                className={`min-h-[48px] shrink-0 rounded-full px-4 text-[15px] font-medium ${
                  active
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--text)] hover:bg-[var(--hover)]"
                }`}
              >
                {f} <span className="tabular-nums opacity-70">{count}</span>
              </button>
            );
          })}
        </div>

        {q && (namedHits.length > 0 || zoneHits.length > 0 || kindHits.length > 0) && (
          <div className="grp grp-divide mt-4" aria-label="索引里对上的条目">
            <p className="px-5 pb-1 pt-4 text-[13px] font-medium text-[var(--dim)]">
              索引里对上
            </p>
            {namedHits.map((n) => (
              <div key={n.path} className="px-3 py-2">
                <CopyPathRow path={n.path} label={`${n.name} · ${n.zone}`} />
              </div>
            ))}
            {zoneHits.map((z) => (
              <div
                key={z.path}
                className="flex min-h-[52px] items-center justify-between gap-3 px-5 py-2"
              >
                <span className="min-w-0 text-[15px] text-[var(--text)] [overflow-wrap:anywhere]">{z.name}</span>
                <span className="shrink-0 text-[14px] tabular-nums text-[var(--dim)]">
                  {z.count} 件
                </span>
              </div>
            ))}
            {kindHits.map((k) => (
              <div
                key={k.name}
                className="flex min-h-[52px] items-center justify-between gap-3 px-5 py-2"
              >
                <span className="min-w-0 text-[15px] text-[var(--text)] [overflow-wrap:anywhere]">
                  类型 · {k.name}
                </span>
                <span className="shrink-0 text-[14px] tabular-nums text-[var(--dim)]">
                  {k.count} 条
                </span>
              </div>
            ))}
          </div>
        )}

        {shown.length === 0 ? (
          <p className="py-14 text-center text-[15px] leading-6 text-[var(--dim)]">
            {filter === "产物登记" && !q
              ? "还没有产物登记的日志条目。产物区在总索引里登记了 1 件。"
              : "没有对上的日志，换个词或换个类型试试。"}
          </p>
        ) : (
          <div className="grp grp-divide mt-4">
            {shown.map((e) => {
              const idx = ARCH_LOG_ENTRIES.indexOf(e);
              const open = openIdx === idx;
              const color = ARCH_LOG_TYPE_COLOR[e.type] ?? "#111111";
              return (
                <div key={`${e.date}-${e.title}`}>
                  <button
                    type="button"
                    aria-expanded={open}
                    aria-label={`${e.date} ${e.type} ${e.title}`}
                    onClick={(e) => {
                      // 收起本条还焦触发钮；手风琴开新条关旧条时
                      // 焦点在旧条内还给旧条触发钮，不掉 body。
                      if (open) returnFocusFromCollapse(e.currentTarget);
                      else returnFocusFromCollapse();
                      setOpenIdx(open ? null : idx);
                    }}
                    className="flex w-full items-start gap-3 px-5 py-4 text-left hover:bg-[var(--surface-alt)]"
                  >
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-2">
                        <span className="text-[13px] tabular-nums text-[var(--dim)]">
                          {e.date}
                        </span>
                        <span
                          className="rounded-full px-2 py-0.5 text-[12px] font-semibold"
                          style={{
                            color,
                            background: `color-mix(in srgb, ${color} 12%, transparent)`,
                          }}
                        >
                          {e.type}
                        </span>
                      </span>
                      <span className="mt-1.5 block text-[16px] font-medium leading-6 text-[var(--text)] [overflow-wrap:anywhere]">
                        {e.title}
                      </span>
                      <span className="mt-0.5 block text-[14px] leading-6 text-[var(--dim)] [overflow-wrap:anywhere]">
                        替代：{e.replaces}
                      </span>
                    </span>
                    <span
                      aria-hidden="true"
                      className={`chevron mt-1 shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}
                    >
                      <Icon d={ICON.chevDown} size={18} />
                    </span>
                  </button>
                  <div className={`obs-collapse ${open ? "open" : ""}`} inert={!open} aria-hidden={!open}>
                    <div>
                      <div className="space-y-2 px-5 pb-5">
                        <p className="text-[14px] leading-6 text-[var(--dim)]">
                          负责人：{e.owner} · 替代了「{e.replaces}
                          」，旧的按这条归档，不再当现行用。
                        </p>
                        <CopyPathRow
                          path="work/agents/shared/arch-log.json"
                          label="日志本体 · 机器读"
                        />
                        <CopyPathRow
                          path="work/agents/shared/ARCH-LOG.md"
                          label="日志本体 · 人读"
                        />
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
        <p className="px-1 pt-4 text-[13px] leading-5 text-[var(--dim)]">
          日志更新到 2026-12-14。版本再更新时先改当前情况，旧内容移进这本日志。
        </p>
      </section>
    </div>
  );
}

export function EventsPanel({deps}:{deps:MiscDeps}) {
  const {ApprovedTabs,cleanRecordText,clockText}=deps;
  const [cursor, setCursor] = useState<number>(() => {
    try { return Number(localStorage.getItem("u05-event-cursor") ?? 0) || 0; } catch { return 0; }
  });
  const [seen, setSeen] = useState<{ seq: number; kind: string; summary: string; source: string; createdAt: string }[]>([]);
  const [showAllEvents, setShowAllEvents] = useState(false); const [kind,setKind]=useState("all"); const [hour,setHour]=useState("");
  const [gap, setGap] = useState(false);
  const [error, setError] = useState("");
  const [pulling, setPulling] = useState(false);
  const refreshRef = useRef<HTMLButtonElement>(null);
  const pull = async (after: number) => {
    setError("");
    setPulling(true);
    try {
      const out = await api.getEvents({ afterSeq: after });
      setGap(out.gap);
      setSeen((cur) => {
        const merged = out.gap ? out.events : [...cur, ...out.events.filter((e) => !cur.some((c) => c.seq === e.seq))];
        return merged.slice(-200);
      });
      setCursor(out.latestSeq);
      try { localStorage.setItem("u05-event-cursor", String(out.latestSeq)); } catch { /* 游标存不下就下次全量 */ }
    } catch (e) {
      setError(`事件流拉取失败：${e instanceof Error ? e.message : "服务异常"}。游标保留，恢复后补齐。`);
    } finally {
      setPulling(false);
    }
  };
  useEffect(() => { void pull(0); /* 新挂载无缓存，先读现有事件窗口 */ }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const types=[...new Set(seen.map(e=>e.kind))]; const scoped=seen.filter(e=>kind==="all"||e.kind===kind); const bucket=(e:typeof seen[number])=>{const d=new Date(e.createdAt);return Number.isFinite(d.getTime())?`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")} ${String(d.getHours()).padStart(2,"0")}:00`:"时间未知";}; const bins=[...new Set(scoped.map(bucket))].sort().slice(-12); const peak=Math.max(1,...bins.map(h=>scoped.filter(e=>bucket(e)===h).length)); const shown=scoped.filter(e=>!hour||bucket(e)===hour);
  return (
    <section aria-label="事件流" className="grp px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">事件流</h3>
      <div className="wx3-event-top"><span className="wx3-meta">已读 {seen.length} 条{gap ? " · 已全量重拉" : ""}</span><button ref={refreshRef} type="button" aria-busy={pulling||undefined} onClick={() => void pull(cursor)} disabled={pulling} className="wx3-text-button disabled:opacity-50">{pulling ? "刷新中…" : "刷新记录"}</button></div>
      <details className="wx3-inline-details"><summary>同步详情 <span aria-hidden="true">›</span></summary><p className="wx3-meta">当前游标 {cursor}。断线后自动补齐。</p></details>
      {error && <p role="alert" className="mt-2 text-sm leading-6 text-[var(--red)] [overflow-wrap:anywhere]">{error}<button type="button" aria-busy={pulling||undefined} disabled={pulling} onClick={() => void pull(seen.length ? cursor : 0)} className="ml-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 font-medium text-[var(--accent)] disabled:opacity-50">重试拉取</button></p>}
      <ApprovedTabs label="事件类型筛选" value={kind} onChange={v=>{setKind(v);setHour("");}} items={[{id:"all",label:"全部"},...types.map(k=>({id:k,label:k}))]}/>{bins.length>0&&<div><p className="wx3-meta">最近有记录的时段（本地时间）</p><div style={{display:"flex",alignItems:"end",gap:4,height:82,overflowX:"auto"}}>{bins.map(h=><button key={h} type="button" aria-label={`筛选 ${h}，${scoped.filter(e=>bucket(e)===h).length} 条`} aria-pressed={hour===h} onClick={()=>setHour(hour===h?"":h)} style={{flex:"1 0 44px",minWidth:44,height:"100%",display:"flex",flexDirection:"column",justifyContent:"end"}}><small>{scoped.filter(e=>bucket(e)===h).length}</small><span style={{display:"block",background:hour===h?"var(--accent)":"var(--dim)",height:`${Math.max(5,scoped.filter(e=>bucket(e)===h).length/peak*52)}px`,borderRadius:3}}/><small style={{fontSize:10}}>{h.slice(-5,-3)}</small></button>)}</div>{hour&&<button type="button" onClick={()=>{setHour("");refreshRef.current?.focus();}} className="wx3-text-button">{hour} × 清除时段</button>}</div>}
      <div className="grp-divide mt-2">
        {[...shown].reverse().slice(0, showAllEvents ? 200 : 30).map((e) => (
          <p key={e.seq} className="py-2 text-[14px] leading-5 text-[var(--text)] [overflow-wrap:anywhere]">
            {cleanRecordText(e.summary)}
            <span className="block text-[13px] text-[var(--dim)]">
              {clockText(e.createdAt)} · 数据源 {e.source || "未知"} · 序号 {e.seq}
            </span>
          </p>
        ))}
        {shown.length === 0 && (pulling && seen.length === 0 ? <p role="status" className="py-2 text-[14px] text-[var(--dim)]">事件记录读取中…</p> : error && seen.length === 0 ? <p className="py-2 text-[14px] text-[var(--dim)]">读取失败，暂无可显示的事件记录（见上方重试）。</p> : <p className="py-2 text-[14px] text-[var(--dim)]">{kind !== "all" || hour ? "此筛选下还没有事件记录。" : "还没有事件记录。"}</p>)}
      </div>
      {shown.length > 30 && (
        <button type="button" aria-expanded={showAllEvents} onClick={() => setShowAllEvents((v) => !v)}
          className="mt-2 flex min-h-[48px] w-full items-center justify-center text-[14px] font-medium text-[var(--accent)]">
          {showAllEvents ? "只看最近 30 条" : `展开全部 ${shown.length} 条（原始日志完整保留）`}
        </button>
      )}
    </section>
  );
}

export function MemoryAuditPanel({deps}:{deps:MiscDeps}) {
  const {ApprovedTabs,HomeSubpage,cleanRecordText,clockText}=deps;
  const queryClient = useQueryClient();
  const auditQ = useQuery({ queryKey: ["memory-audit"], queryFn: () => api.getMemoryAudit({}) });
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const counts = auditQ.data?.counts; const [filter,setFilter]=useState("all"); const [selected,setSelected]=useState(""); const [undoBusy,setUndoBusy]=useState(false);
  const undo = async (id: string) => {
    if(undoBusy)return; setUndoBusy(true);setError(""); setNotice("");
    try {
      const out = await api.undoMemoryChange({ id });
      setNotice(`已撤销， 回滚指令${out.queueStatus === "queued" ? "已入队给小总" : out.queueStatus}。`);
      await queryClient.invalidateQueries({ queryKey: ["memory-audit"] });
    } catch (e) {
      setError(`撤销没成：${e instanceof Error ? e.message : "服务异常"}`);
    } finally {setUndoBusy(false);}
  };
  return (
    <section aria-label="记忆审计" className="grp px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">记忆审计</h3>
      <ApprovedTabs label="记忆审计分类" value={filter} onChange={setFilter} items={[{id:"all",label:"全部"},{id:"saved",label:`新增 ${counts?.saved??"—"}`},{id:"updated",label:`修改 ${counts?.updated??"—"}`},{id:"forgotten",label:`遗忘 ${counts?.forgotten??"—"}`}]}/>{auditQ.isError&&<p role="alert" className="mt-2 text-sm leading-6 text-[var(--red)]">审计记录读取失败，这不是没有记录。<button type="button" aria-busy={auditQ.isFetching||undefined} disabled={auditQ.isFetching} onClick={()=>void auditQ.refetch()} className="ml-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 font-medium text-[var(--accent)] disabled:opacity-50">重新读取</button></p>}{auditQ.isPending&&<p role="status" className="mt-2 text-sm text-[var(--dim)]">审计记录读取中…</p>}
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
      <div className="grp-divide mt-1">
        {(auditQ.data?.entries ?? []).filter(e=>filter==="all"||e.action===filter).map((e) => (
          <div key={e.id}><button type="button" aria-haspopup="dialog" className="row-btn" onClick={()=>setSelected(e.id)}>
              <span className="min-w-0 [overflow-wrap:anywhere]">{e.who || "有人"} {e.action === "saved" ? "新记" : e.action === "updated" ? "改了" : "忘了"}一条记忆</span>
              <span className="shrink-0 text-[13px] text-[var(--dim)]">{clockText(e.createdAt)}{e.undone ? " · 已撤销" : ""}</span>
            </button>{selected===e.id&&<HomeSubpage title="记忆变更详情" onClose={()=>setSelected("")}><section className="grp px-4 py-3"><p className="wx3-meta">{e.who} · {clockText(e.createdAt)} · {e.action}</p>{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
            <p className="pb-2 text-[14px] leading-5 text-[var(--dim)] [overflow-wrap:anywhere]">{cleanRecordText(e.detail)}</p>
            {!e.undone && (
              e.reversible ? (
                <button type="button" aria-busy={undoBusy||undefined} disabled={undoBusy} onClick={() => {if(window.confirm("根据已保存的回滚依据提交撤销请求？"))void undo(e.id);}}
                  className="mb-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)] disabled:opacity-50">
                  撤销这条
                </button>
              ) : (
                <p className="pb-2 text-[13px] text-[var(--dim)]">这条不能撤：当时没留回滚依据。</p>
              )
            )}
          </section></HomeSubpage>}</div>
        ))}
        {!auditQ.isPending && !auditQ.isError && (auditQ.data?.entries??[]).filter(e=>filter==="all"||e.action===filter).length === 0 && (
          <p className="py-2 text-[14px] text-[var(--dim)]">{filter === "all" ? "暂无记忆变更记录。" : "此分类暂无记忆变更记录。"}</p>
        )}
      </div>
      <details className="wx4-disclosure"><summary>记忆审计说明<span aria-hidden="true">›</span></summary><div className="wx4-detail">      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        谁改了记忆、改了什么、何时。存储不动现有记忆体系，这里只记审计；能撤的给撤销入口并真入队回滚，不能撤的明说。
      </p>
</div></details>
    </section>
  );
}


export function RemotePanel() {
  const [device, setDevice] = useState("");
  const [out, setOut] = useState<{ code: string; status: string; note: string } | null>(null);
  const [error, setError] = useState(""); const [busy,setBusy]=useState(false);
  const pair = async () => {
    if(!device.trim()||busy)return; setBusy(true); setError("");
    try {
      setOut(await api.createPairingCode({ id: `pair-${Date.now()}`, device: device.trim() }));
    } catch (e) {
      setError(`配对码没生成：${e instanceof Error ? e.message : "服务异常"}`);
    } finally {setBusy(false);}
  };
  return (
    <section aria-label="远程直连" className="grp px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">远程直连</h3>
      <p className="wx4-status">未连接</p><div aria-label="设备连接状态" style={{display:"flex",alignItems:"center",justifyContent:"center",gap:16,padding:"12px 0"}}><div style={{textAlign:"center"}}><span style={{display:"block",fontSize:32}}>▯</span>手机</div><span style={{flex:1,borderTop:"2px dashed var(--dim)",maxWidth:120,textAlign:"center",color:"var(--dim)"}}>未连接</span><div style={{textAlign:"center"}}><span style={{display:"block",fontSize:32}}>▣</span>电脑</div></div><ol className="space-y-2 text-sm"><li>1. {out?"已返回配对码（非连接成功）":"生成配对码"}</li><li>2. 电脑端确认授权 · 未核实</li><li>3. 加密通道 · 未连接</li></ol>
      <div className="mt-2 flex flex-wrap gap-2">
        <input type="text" autoComplete="off" enterKeyHint="done" aria-label="要配对的设备名" value={device} onChange={(e) => setDevice(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); void pair(); } }}
          placeholder="设备名，如家里电脑" {...FIELDS.createPairingCode.device}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" aria-busy={busy||undefined} disabled={busy||!device.trim()} title={!device.trim() ? "先填设备名" : undefined} onClick={() => void pair()}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)] disabled:opacity-50">
          {busy ? "生成中…" : "生成配对码"}
        </button>
      </div>
      {out && (
        <p role="status" className="mt-2 text-[14px] leading-5 text-[var(--text)] [overflow-wrap:anywhere]">
          配对码 {out.code} · 状态 {out.status === "waiting" ? "待配对" : out.status}
          <span className="block text-[13px] text-[var(--dim)]">{out.note}</span>
        </p>
      )}
      <details className="wx4-disclosure"><summary>配对条件与连接说明<span aria-hidden="true">›</span></summary><div className="wx4-detail">      <p className="mt-0.5 text-[14px] leading-5 text-[var(--dim)]">
        状态：待配对。扫码确认后连接。
      </p>
</div></details>
      {error && <p role="alert" className="mt-2 text-sm leading-6 text-[var(--red)] [overflow-wrap:anywhere]">{error}<button type="button" aria-busy={busy||undefined} disabled={busy||!device.trim()} onClick={() => void pair()} className="ml-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 font-medium text-[var(--accent)] disabled:opacity-50">重试生成</button></p>}
    </section>
  );
}


export function MemoryPanel({deps}:{deps:MiscDeps}) {
  const {ApprovedTabs,ApprovedDetail,CopyPathRow,DetailLine,IndexReminderCard}=deps;
  const [tab,setTab]=useState("current"); const [idx,setIdx]=useState(0); const e=ARCH_LOG_ENTRIES[Math.min(idx,ARCH_LOG_ENTRIES.length-1)];
  const currentQ=useQuery({queryKey:["work-file","agents/shared/CURRENT.md"],queryFn:()=>api.readWorkFile({path:"agents/shared/CURRENT.md"})});
  const file=currentQ.data;
  return <div className="space-y-3"><ApprovedTabs label="记忆版本分类" value={tab} onChange={setTab} items={[{id:"current",label:"当前记忆"},{id:"history",label:"版本历史"}]}/>{tab==="current"?<><section aria-label="现行说法" className="grp px-4 py-3"><h3 className="text-base font-semibold">当前情况</h3><p className="wx3-meta">来源：CURRENT.md</p>{currentQ.isPending?<p>读取中…</p>:currentQ.isError||file?.error?<p role="alert" className="leading-6 text-[var(--red)] [overflow-wrap:anywhere]">当前情况读取失败：{file?.error||"服务异常"}，这不是空内容。<button type="button" aria-busy={currentQ.isFetching||undefined} disabled={currentQ.isFetching} onClick={()=>void currentQ.refetch()} className="ml-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 font-medium text-[var(--accent)] disabled:opacity-50">重新读取</button></p>:file?.text?<><pre style={{whiteSpace:"pre-wrap",overflowWrap:"anywhere",fontFamily:"inherit",fontSize:14}}>{file.text}</pre>{file.truncated&&<p className="wx3-meta">文件内容已截断</p>}</>:<p>未取得当前内容。<button type="button" aria-busy={currentQ.isFetching||undefined} disabled={currentQ.isFetching} onClick={()=>void currentQ.refetch()} className="ml-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 font-medium text-[var(--accent)] disabled:opacity-50">重新读取</button></p>}<CopyPathRow path="work/agents/shared/CURRENT.md" label="当前情况 · 出处"/><CopyPathRow path="work/agents/shared/COMMON-RULES.md" label="共同守则 · 出处"/></section><ApprovedDetail title="历史索引条数提醒（旧记录）"><IndexReminderCard/></ApprovedDetail></>:<section aria-label="记忆时间线" className="grp px-4 py-3 space-y-3"><p className="wx3-meta">历史变更记录</p>{e&&<><p>{e.date} · {e.type} · {e.owner}</p><input type="range" aria-label="记忆版本位置" aria-valuetext={`${idx+1} / ${ARCH_LOG_ENTRIES.length}，${e.date} ${e.type}`} min={0} max={Math.max(0,ARCH_LOG_ENTRIES.length-1)} value={idx} onChange={ev=>setIdx(Number(ev.target.value))} className="min-h-[44px] w-full accent-[var(--accent)]"/><p className="wx3-meta">{idx+1} / {ARCH_LOG_ENTRIES.length} · 从新到旧</p><DetailLine label="被替代的旧说法" value={e.replaces}/><DetailLine label="登记的新说法" value={e.title}/></>}<div className="grp-divide">{ARCH_LOG_ENTRIES.map((entry,i)=><button key={`${entry.date}-${i}`} type="button" aria-pressed={idx===i} onClick={()=>setIdx(i)} className="row-btn"><span className="min-w-0 flex-1 text-left [overflow-wrap:anywhere]">{entry.title}<span className="block wx3-meta">{entry.date} · {entry.type}</span></span><span aria-hidden="true">›</span></button>)}</div><CopyPathRow path="work/agents/shared/arch-log.json" label="时间线本体 · 机器读"/><CopyPathRow path="work/agents/shared/ARCH-LOG.md" label="时间线本体 · 人读"/></section>}</div>;

}
