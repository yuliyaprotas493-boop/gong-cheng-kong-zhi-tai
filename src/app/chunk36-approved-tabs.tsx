// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 11000–11145 行。
import { HomePageRow, HomeSubpage, Icon, ICON } from "./index";
import { type ReactNode, useEffect, useState } from "./externals";

// 队员档案页：真头像原样，状态/集群/等级分数勋章，职责与常驻指令
// 可编辑落盘，模型/思考/备用/线路/技能/记忆改了即改派活口径
// （服务端把档案写进派活指令；备用模型先登记不自动切）。
// 用户批准的十项呈现替换：复用原有页面、图标、业务接口和主题。
export function ApprovedTabs({ label, items, value, onChange }: {label:string; items:{id:string;label:string}[];value:string;onChange:(id:string)=>void}) {
  return <div role="group" aria-label={label} style={{display:"flex", overflowX:"auto", gap:12, borderBottom:"1px solid var(--border)", background:"var(--surface)", padding:"0 8px"}}>{items.map(item=><button key={item.id} type="button" aria-label={`${label}：${item.label}`} aria-pressed={value===item.id} onClick={()=>onChange(item.id)} style={{flex:"1 0 auto",minHeight:48,minWidth:48,padding:"8px 4px",whiteSpace:"nowrap",fontSize:14,fontWeight:value===item.id?600:400,color:value===item.id?"var(--text)":"var(--dim)",borderBottom:`2px solid ${value===item.id?"var(--accent)":"transparent"}`}}>{item.label}</button>)}</div>;
}
export function SharedApprovedView({label,initial,items}:{label:string;initial:string;items:{id:string;label:string;content:ReactNode}[]}){const [active,setActive]=useState(initial);return <div className="space-y-3"><ApprovedTabs label={label} value={active} onChange={setActive} items={items}/>{items.find(i=>i.id===active)?.content}</div>;}
export function ApprovedDetail({ title, value, children }: {title:string;value?:string;children:ReactNode}) {
  const [open,setOpen]=useState(false);
  return <><HomePageRow title={title} value={value} onClick={()=>setOpen(true)}/>{open&&<HomeSubpage title={title} onClose={()=>setOpen(false)}>{children}</HomeSubpage>}</>;
}

// 费用真账逐条 + 记账入口（费用页按人区内）：逐条加总与汇总一致，
// 订阅/免费记额度消耗不硬折钱，分不清归属进 unknown 不摊派。
// ---------- reference pages: 更多网格 / 设置分组 / 站点列表 ----------
// Bottom big capsule search shared by the three pages （照截图）.
export function BottomSearch({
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

export type MoreItem = {
  label: string;
  meta: string;
  icon: string;
  color: string;
  run: () => void;
  isGroup?: boolean;
};

// Retain the existing two-column grid. Group entries navigate, never expand in place.
// 2026-12-18 增补（只增加）：顶部搜索过滤 + 最近用过快捷行，卡片与网格原样。
export const MORE_RECENT_KEY = "more-recent-v1";
export function MorePage({ items }: { items: MoreItem[] }) {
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
export function useMdUp(): boolean {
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