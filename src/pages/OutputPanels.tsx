// 按页懒拆（2026-12-18 工部大规模8）：模板/日报/搜索三页从 App.tsx 抽出，
// 点开才下载本 chunk，首屏主包不背。共享小件由 App 注入 deps，
// 面板内部逻辑与 UI 原样。MiscDeps 为 type-only 引用，不拉 MiscPanels。
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, FIELDS, type ApiResponse } from "../api";
import type { MiscDeps } from "./MiscPanels";
const ICON = { plus: "plus", search: "search", template: "template" };
// 按压反馈全局已有（refine.css button:active transform .97/.98），不再叠 Tailwind 独立 scale（会叠乘）。
// 已有 CSS 独立 scale 的元素用 PRESS_ONCE 取消全局 transform，只留一层缩放。
const PRESS_ONCE = "active:transform-none!";
const FOCUS = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]";

type TemplateItem = ApiResponse<typeof api, "getTemplates">["templates"][number];
type DailyReportItem = ApiResponse<typeof api, "getDailyReports">["reports"][number];
export type SearchHitItem = ApiResponse<typeof api, "searchHistory">["hits"][number];

const templateParams = (body: string): string[] => {
  const out: string[] = [];
  for (const m of body.matchAll(/\{\{\s*([^}]+?)\s*\}\}/g)) {
    const name = m[1]?.trim() ?? "";
    if (name && !out.includes(name)) out.push(name);
  }
  return out;
};
const fillTemplate = (body: string, values: Record<string, string>): string =>
  body.replace(/\{\{\s*([^}]+?)\s*\}\}/g, (_all, name: string) => {
    const v = values[name.trim()]?.trim();
    return v ? v : `{{${name.trim()}}}`;
  });

export function TemplatesPanel({deps,
  onUse,
  targetLabel,
}: {
  deps: MiscDeps;
  onUse: (text: string) => void;
  targetLabel: string;
}) {
  const {BottomSheet,Icon,clockText,newRoomMsgId}=deps;
  const queryClient = useQueryClient();
  const templatesQ = useQuery({
    queryKey: ["templates"],
    queryFn: () => api.getTemplates({}),
  });
  const templates = templatesQ.data?.templates ?? [];
  const [using, setUsing] = useState<TemplateItem | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [editing, setEditing] = useState<{ id: string; title: string; body: string } | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["templates"] });
  const save = useMutation({
    mutationFn: (args: { id: string; title: string; body: string; source: "preset" | "mine" | "favorite" }) =>
      api.saveTemplate(args),
    onSuccess: () => {
      invalidate();
      setEditing(null);
      setNotice("模板存好了。");
    },
    onError: (e) => setError(e instanceof Error ? e.message : "模板没存上，再试一次。"),
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.deleteTemplate({ id }),
    onSuccess: invalidate,
    onError: (e) => setError(e instanceof Error ? e.message : "模板没删掉，再试一次。"),
  });
  const preview = using ? fillTemplate(using.body, values) : "";
  const selected = templates.find(t => t.id === expandedId);
  const [templateSearch, setTemplateSearch] = useState("");
  const visibleTemplates = templates.filter(t => `${t.title} ${t.body}`.toLowerCase().includes(templateSearch.trim().toLowerCase()));
  const openUse = (t: TemplateItem) => { setExpandedId(null); setEditing(null); setUsing(t); setValues({}); setNotice(""); setError(""); };
  const openEdit = (t: TemplateItem) => { setExpandedId(null); setUsing(null); setEditing({id:t.id,title:t.title,body:t.body}); setError(""); };
  return (
    <div className="space-y-3">
      <div className="compact-section-head"><span>任务模板</span><span className="compact-meta">{templates.length} 个</span></div>
      <p className="compact-meta">使用模板只填入{targetLabel}草稿，不直接发送。</p>
      <details className="compact-detail compact-help"><summary>如何使用模板</summary><p>带 {"{{占位符}}"} 的模板先填参数、预览，再填草稿。聊天中也可长按消息收藏为模板。</p></details>
      {notice && <p role="status" className="px-1 text-sm font-medium text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="px-1 text-sm text-[var(--red)]">{error}</p>}
      <div className="micro-search-field"><Icon d={ICON.search} size={18}/><input aria-label="搜索模板" placeholder="搜索模板" value={templateSearch} onChange={e=>setTemplateSearch(e.target.value)}/>{templateSearch && <button type="button" aria-label="清空模板搜索" style={{ minWidth: 44 }} className={`min-h-[44px] ${PRESS_ONCE}`} onClick={()=>setTemplateSearch("")}>×</button>}</div>
      <BottomSheet open={!!using} title={using ? `使用模板 · ${using.title}` : "使用模板"} onClose={()=>setUsing(null)}>
      {using && (
        <section id="template-use-editor" aria-label={`使用模板 ${using.title}`} className="micro-template-editor">
          {templateParams(using.body).map((name) => (
            <label key={name} className="mt-2.5 block text-sm text-[var(--dim)]">
              {name}
              <input
                type="text"
                aria-label={`模板参数 ${name}`}
                placeholder={`填${name}`}
                value={values[name] ?? ""}
                onChange={(e) => setValues((v) => ({ ...v, [name]: e.target.value }))}
                className={`mt-1 min-h-[52px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)] ${FOCUS}`}
              />
            </label>
          ))}
          <p className="mt-3 text-sm font-medium text-[var(--dim)]">预览</p>
          <p className="mt-1 whitespace-pre-wrap [overflow-wrap:anywhere] rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[15px] leading-6 text-[var(--text)]">
            {preview}
          </p>
          <div className="mt-3 flex gap-1.5">
            <button
              type="button"
              aria-label={`把模板「${using.title}」填入草稿`}
              onClick={() => { setUsing(null); onUse(preview); }}
              className={`flex min-h-[56px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)]`}
            >
              填入草稿（不直接发）
            </button>
            <button
              type="button"
              aria-label="取消使用模板"
              onClick={() => setUsing(null)}
              className={`flex min-h-[56px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-5 py-3 text-[15px] font-medium text-[var(--text)]`}
            >
              取消
            </button>
          </div>
        </section>
      )}
      </BottomSheet>
      <div className="compact-list">
        {templatesQ.isPending && <p role="status" className="compact-row-detail">正在打开模板库…</p>}
        {templatesQ.isError && <div className="space-y-1"><p role="alert" className="text-[14px] text-[var(--red)]">模板库没读出来，不是空的。</p><button type="button" disabled={templatesQ.isFetching} onClick={() => void templatesQ.refetch()} className={`flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)] disabled:opacity-50`}>{templatesQ.isFetching ? "正在重试…" : "重试读取模板"}</button></div>}
        {visibleTemplates.map((t) => {
          const params = templateParams(t.body);
          return <div key={t.id} className="compact-catalog-row">
            <div className="compact-template-line">
              <button type="button" className={`compact-catalog-trigger ${PRESS_ONCE}`} aria-haspopup="dialog" aria-expanded={expandedId === t.id} aria-label={`查看模板 ${t.title} 全文`} onClick={() => setExpandedId(t.id)}>
                <span className="compact-template-icon"><Icon d={ICON.template} size={20} /></span>
                <span className="compact-catalog-copy"><span className="compact-row-title">{t.title}</span><span className="compact-meta">{t.source === "preset" ? "预置" : t.source === "favorite" ? "收藏" : "我建的"}{params.length ? ` · ${params.join("、")}` : ""}</span></span>
                <span aria-hidden="true" className="compact-chevron">›</span>
              </button>
              <button type="button" aria-label={`使用模板 ${t.title}`} className={`compact-text-action ${PRESS_ONCE}`} onClick={() => openUse(t)}>使用</button>
            </div>

          </div>;
        })}
        {!!templateSearch && !templatesQ.isError && templates.length > 0 && visibleTemplates.length === 0 && <div className="micro-ledger-empty"><p>没有匹配「<span className="[overflow-wrap:anywhere]">{templateSearch}</span>」的模板</p><button type="button" onClick={() => setTemplateSearch("")} className={`mt-1 inline-flex min-h-[44px] min-w-[44px] items-center justify-center px-3 text-[14px] font-medium text-[var(--accent)]`}>清空搜索看全部</button></div>}
        {!templatesQ.isPending && !templatesQ.isError && templates.length === 0 && (
          <div className="py-4"><p className="text-[15px] text-[var(--dim)]">模板库是空的。</p><button type="button" onClick={() => setEditing({ id: "", title: "", body: "" })} className={`mt-1 flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)]`}>新建第一个模板</button></div>
        )}
      </div>
      <BottomSheet open={!!selected} title={selected?.title ?? "模板详情"} onClose={()=>setExpandedId(null)}>
        {selected && <div className="micro-template-editor"><p className="compact-meta">{selected.source === "preset" ? "预置模板" : selected.source === "favorite" ? "收藏模板" : "自建模板"}</p><p className="micro-template-preview">{selected.body}</p><div className="micro-template-actions"><button type="button" className="micro-template-primary" onClick={()=>openUse(selected)}>使用模板</button><button type="button" aria-label={`编辑模板 ${selected.title}`} onClick={()=>openEdit(selected)}>编辑</button><button type="button" aria-label={`删除模板 ${selected.title}`} disabled={remove.isPending} onClick={()=>{if(window.confirm(`删除模板「${selected.title}」？`)){remove.mutate(selected.id,{onSuccess:()=>setExpandedId(null)});}}}>删除</button></div>{error && <p role="alert">{error}</p>}</div>}
      </BottomSheet>
      <BottomSheet open={!!editing} title={editing?.id ? "编辑模板" : "新建模板"} onClose={()=>{if(!save.isPending)setEditing(null);}}>
      {editing && (
        <section id="template-edit-editor" aria-label="编辑模板" className="micro-template-editor">
          <p className="text-[16px] font-semibold text-[var(--text)]">
            {editing.id ? "编辑模板" : "新建模板"}
          </p>
          <label className="mt-2.5 block text-sm text-[var(--dim)]">
            模板名
            <input
              {...FIELDS.saveTemplate.title}
              type="text"
              aria-label="模板名"
              placeholder="比如：派活"
              value={editing.title}
              onChange={(e) => setEditing({ ...editing, title: e.target.value })}
              className={`mt-1 min-h-[52px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)] ${FOCUS}`}
            />
          </label>
          <label className="mt-2.5 block text-sm text-[var(--dim)]">
            模板内容（{"{{版本}}"} 这样写就是要填的参数）
            <textarea
              {...FIELDS.saveTemplate.body}
              aria-label="模板内容"
              placeholder="比如：把 {{版本}} 推上测试站并验活…"
              rows={4}
              value={editing.body}
              onChange={(e) => setEditing({ ...editing, body: e.target.value })}
              className={`mt-1 min-h-[44px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)] ${FOCUS}`}
            />
          </label>
          {error && <p role="alert" className="text-sm text-[var(--red)]">{error}</p>}
          <div className="mt-3 flex gap-1.5">
            <button
              type="button"
              aria-label="存下模板"
              disabled={save.isPending || !editing.title.trim() || !editing.body.trim()}
              onClick={() => {
                setError("");
                save.mutate({
                  id: editing.id || `tpl-${newRoomMsgId()}`,
                  title: editing.title.trim(),
                  body: editing.body.trim(),
                  source: editing.id.startsWith("preset-") ? "preset" : "mine",
                });
              }}
              className={`flex min-h-[56px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)] disabled:opacity-50`}
            >
              存下模板
            </button>
            <button
              type="button"
              aria-label="取消编辑模板"
              onClick={() => setEditing(null)}
              className={`flex min-h-[56px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-5 py-3 text-[15px] font-medium text-[var(--text)]`}
            >
              取消
            </button>
          </div>
        </section>
      )}
      </BottomSheet>
        <button
          type="button"
          aria-label="新建模板"
          onClick={() => setEditing({ id: "", title: "", body: "" })}
          className={`flex min-h-[56px] w-full items-center justify-center gap-2 rounded-full bg-[var(--surface)] px-4 py-3 text-[16px] font-semibold text-[var(--text)] ring-1 ring-[var(--border)]`}
        >
          <Icon d={ICON.plus} size={18} />
          新建模板
        </button>
    </div>
  );
}

function DailySection({ title, lines, open, humanizeLog }: { title: string; lines: string[]; open?: boolean; humanizeLog: (raw: string) => string }) {
  if (lines.length === 0) return null;
  return (
    <details open={open} className="fold grp">
      <summary className="fold-head">
        {title}
        <span className="ml-2 text-[13px] font-normal tabular-nums text-[var(--faint)]">{lines.length}</span>
      </summary>
      <ul className="daily-list">
        {lines.map((line, i) => (
          <li key={i}>{humanizeLog(line)}</li>
        ))}
      </ul>
    </details>
  );
}

export function DailyPanel({deps}:{deps:MiscDeps}) {
  const {ApprovedTabs,clockText,humanizeLog,newRoomMsgId}=deps;
  const queryClient = useQueryClient();
  const today = new Date().toLocaleDateString("en-CA");
  const [date, setDate] = useState(today);
  const [dailyTab,setDailyTab]=useState("done");
  const [error, setError] = useState("");
  const reportsQ = useQuery({
    queryKey: ["daily-reports"],
    queryFn: () => api.getDailyReports({}),
  });
  const reports = reportsQ.data?.reports ?? [];
  const current: DailyReportItem | undefined = reports.find((r) => r.date === date);
  const generate = useMutation({
    mutationFn: (d: string) => api.generateDailyReport({ date: d }),
    onSuccess: () => {
      setError("");
      queryClient.invalidateQueries({ queryKey: ["daily-reports"] });
    },
    onError: (e) => setError(e instanceof Error ? e.message : "日报没生成，再试一次。"),
  });
  // 最近 7 天做成横滑日期条，像日历 App；有日报的日子下面带个点。
  const days = Array.from({ length: 7 }, (_, i) => {
    const d = new Date();
    d.setDate(d.getDate() - i);
    const key = d.toLocaleDateString("en-CA");
    const label = i === 0 ? "今天" : i === 1 ? "昨天" : `周${"日一二三四五六"[d.getDay()]}`;
    return { key, label, day: d.getDate(), has: reports.some((r) => r.date === key) };
  });
  const dayWord = date === today ? "今天" : `${Number(date.slice(5, 7))}月${Number(date.slice(8, 10))}日`;
  return (
    <div className="space-y-3">
      <div className="day-strip" role="group" aria-label="选日子">
        {days.map((d) => (
          <button
            key={d.key}
            type="button"
            aria-pressed={d.key === date}
            aria-label={`看${d.label}的日报`}
            onClick={() => setDate(d.key)}
            className="day-chip"
          >
            <span className="day-chip-l">{d.label}</span>
            <span className="day-chip-n">{d.day}</span>
            <span className={`day-chip-dot ${d.has ? "on" : ""}`} />
          </button>
        ))}
      </div>
      {error && <p role="alert" className="px-1 text-sm text-[var(--red)]">{error}</p>}
      {reportsQ.isError && reports.length > 0 && (
        <div className="grp px-4 py-3"><p role="alert" className="text-[14px] text-[var(--red)]">日报没读到最新，下面是上次读到的。</p><button type="button" disabled={reportsQ.isFetching} onClick={() => void reportsQ.refetch()} className="flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)] disabled:opacity-50">{reportsQ.isFetching ? "正在重试…" : "重试读取日报"}</button></div>
      )}
      {reportsQ.isPending ? (
        <p role="status" className="grp px-4 py-6 text-center text-[14px] text-[var(--dim)]">正在读取日报…</p>
      ) : reportsQ.isError && reports.length === 0 ? (
        <section className="grp flex flex-col items-center px-6 py-8 text-center"><p role="alert" className="text-[15px] text-[var(--red)]">日报没读出来，不是还没有日报。</p><button type="button" disabled={reportsQ.isFetching} onClick={() => void reportsQ.refetch()} className={`mt-3 flex min-h-[44px] min-w-[44px] items-center rounded-full bg-[var(--surface-alt)] px-5 text-[14px] font-medium text-[var(--text)] disabled:opacity-50`}>{reportsQ.isFetching ? "正在重试…" : "重试读取日报"}</button></section>
      ) : current ? (
        <>
          <section aria-label={`${current.date} 日报结论`} className="grp px-4 py-4">
            <p className="text-[12px] tabular-nums text-[var(--faint)]">
              {dayWord} · {clockText(current.generatedAt)} 生成
            </p>
            <p className="mt-1 text-[17px] font-semibold leading-7 text-[var(--text)] [overflow-wrap:anywhere]">{humanizeLog(current.headline)}</p>
            <p className="mt-2 flex flex-wrap gap-x-3 text-[13px] text-[var(--dim)]">
              <span>做完 {current.done.length}</span>
              {current.anomalies.length > 0 && <span className="text-[var(--amber)]">要留意 {current.anomalies.length}</span>}
              {current.gates.length > 0 && <span>等你定 {current.gates.length}</span>}
              {current.pending.length > 0 && <span>没办完 {current.pending.length}</span>}
            </p>
          </section>
          <ApprovedTabs label="日报分类" value={dailyTab} onChange={setDailyTab} items={[{id:"done",label:`成果 ${current.done.length}`},{id:"pending",label:`待办 ${current.pending.length}`},{id:"anomaly",label:`异常 ${current.anomalies.length}`},{id:"gate",label:`决策 ${current.gates.length}`},{id:"cost",label:`费用 ${current.costs.length}`}]} />
          <section className="grp px-4 py-3" aria-label="日报分类正文">{(()=>{const lines=dailyTab==="done"?current.done:dailyTab==="pending"?current.pending:dailyTab==="anomaly"?current.anomalies:dailyTab==="gate"?current.gates:current.costs;return lines.length?<ul className="daily-list [overflow-wrap:anywhere]">{lines.map((line,i)=><li key={i}>{humanizeLog(line)}</li>)}</ul>:<p className="text-sm text-[var(--dim)]">此分类暂无记录。</p>})()}</section>
          <button
            type="button"
            disabled={generate.isPending}
            onClick={() => generate.mutate(date)}
            className={`flex min-h-[44px] w-full items-center justify-center text-[14px] text-[var(--dim)] disabled:opacity-50`}
          >
            {generate.isPending ? "正在重算…" : "按最新记录重算一份"}
          </button>
        </>
      ) : (
        <section className="grp flex flex-col items-center px-6 py-8 text-center">
          <p className="text-[16px] font-semibold text-[var(--text)]">{dayWord}还没有日报</p>
          <p className="mt-1 text-[14px] text-[var(--dim)]">做完什么、哪里卡住、什么等你定，一页看完。</p>
          <button
            type="button"
            aria-label={`生成 ${date} 的日报`}
            disabled={generate.isPending}
            onClick={() => generate.mutate(date)}
            className={`mt-4 flex min-h-[44px] min-w-[44px] items-center rounded-full bg-[var(--accent)] px-6 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-60`}
          >
            {generate.isPending ? "生成中…" : `生成${dayWord}的日报`}
          </button>
        </section>
      )}
    </div>
  );
}

const SEARCH_KIND_LABEL: Record<SearchHitItem["kind"], string> = {
  chat: "聊天",
  record: "往来记录",
  task: "任务",
  idea: "想法",
  queue: "消息队列",
};

export function SearchPanel({ deps, onJump }: { deps: MiscDeps; onJump: (hit: SearchHitItem) => void }) {
  const {Icon,clockText}=deps;
  const [query, setQuery] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [kind, setKind] = useState<"all" | SearchHitItem["kind"]>("all");
  const [error, setError] = useState("");
  const searchQ = useQuery({
    queryKey: ["history-search", submitted],
    queryFn: () => api.searchHistory({ query: submitted, limit: 60 }),
    enabled: submitted.length > 0,
  });
  const hits = searchQ.data?.hits ?? [];
  const submit = () => {
    const q = query.trim();
    if (!q) {
      setError("先写要找的词。");
      return;
    }
    setError("");
    setSubmitted(q);
    setKind("all");
  };
  return (
    <div className="space-y-3">

      <form
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
        className="flex gap-1.5"
      >
        <input
          type="search"
          aria-label="搜索历史"
          {...FIELDS.searchHistory.query}
          placeholder="搜一句话、一个人、一个文件名…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            // Esc 清空搜索（刑部审加速前端11条件3：此前此框无 Esc 处理，
            // 按 Esc 不清是真 bug）。组词中不拦截；清词同时清已提交词与
            // 错误提示，焦点留在框里可直接重输。
            if (e.key === "Escape" && !e.nativeEvent.isComposing && (query || submitted || error)) {
              e.preventDefault();
              setQuery("");
              setSubmitted("");
              setError("");
              setKind("all");
            }
          }}
          className={`min-h-[56px] min-w-0 flex-1 px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)] ${FOCUS}`}
        />
        <button
          type="submit"
          aria-label="开始搜索"
          disabled={searchQ.isFetching}
          className={`flex min-h-[56px] shrink-0 items-center rounded-full bg-[var(--accent)] px-5 py-3 text-[16px] font-semibold text-[var(--on-accent)] disabled:opacity-50`}
        >
          {searchQ.isFetching ? "搜着…" : "搜索"}
        </button>
      </form>
      {error && <p role="alert" className="px-1 text-sm text-[var(--red)]">{error}</p>}
      {searchQ.isError && <div className="wx3-empty"><p role="alert">搜索失败，没读到结果。</p><button type="button" disabled={searchQ.isFetching} onClick={() => void searchQ.refetch()} className={`mt-1 inline-flex min-h-[44px] min-w-[44px] items-center justify-center px-3 text-[14px] font-medium text-[var(--accent)] disabled:opacity-50`}>{searchQ.isFetching ? "正在重试…" : "重试这次搜索"}</button></div>}
      {submitted && !searchQ.isFetching && !searchQ.isError && (
        <p className="px-1 text-sm tabular-nums text-[var(--dim)] [overflow-wrap:anywhere]" role="status">
          「{submitted}」找到 {searchQ.data?.total ?? 0} 条
          {(searchQ.data?.total ?? 0) > hits.length ? `，先看最近 ${hits.length} 条` : ""}
        </p>
      )}
      {hits.length > 0 && <div className="compact-tabs flex overflow-x-auto" role="group" aria-label="搜索结果类型">{(["all", ...new Set<SearchHitItem["kind"]>(hits.map(h=>h.kind))] as const).map(k=><button key={k} type="button" aria-pressed={kind===k} className={`min-h-[44px] min-w-[44px] ${PRESS_ONCE}`} onClick={()=>setKind(k)}>{k==="all"?"全部":SEARCH_KIND_LABEL[k]} {k==="all"?hits.length:hits.filter(h=>h.kind===k).length}</button>)}</div>}
      {!submitted && <p className="wx3-empty">搜索聊天、任务、人员记录和文件名</p>}
      <div className="grp grp-divide px-3">
        {hits.filter(h=>kind==="all"||h.kind===kind).map((hit, i) => (
          <button
            key={`${hit.kind}-${hit.messageId}-${hit.taskId}-${i}`}
            type="button"
            aria-label={`跳回原处：${hit.who}在${hit.where}说的「${hit.snippet.slice(0, 40)}」`}
            onClick={() => onJump(hit)}
            className={`block min-h-[44px] w-full py-3 text-left`}
          >
            <span className="flex flex-wrap items-baseline gap-x-2">
              <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--dim)]">
                {SEARCH_KIND_LABEL[hit.kind]}
              </span>
              <span className="min-w-0 max-w-full truncate text-[15px] font-semibold text-[var(--text)]">{hit.who}</span>
              <span className="min-w-0 flex-1 truncate text-[13px] text-[var(--dim)]">{hit.where}</span>
              <span className="shrink-0 text-[13px] tabular-nums text-[var(--faint)]">
                {hit.at ? clockText(hit.at) : ""}
              </span>
            </span>
            <span className="mt-1 block [overflow-wrap:anywhere] text-[14px] leading-6 text-[var(--dim)]">
              {hit.snippet}
            </span>
          </button>
        ))}
        {submitted && !searchQ.isFetching && !searchQ.isError && hits.length === 0 && (
          <div className="py-4"><p className="text-[15px] text-[var(--dim)] [overflow-wrap:anywhere]">没找到「{submitted}」。换个词试试，或确认这句话真的说过。</p><button type="button" onClick={() => { setQuery(""); setSubmitted(""); setError(""); }} className={`mt-1 flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)]`}>清空搜索</button></div>
        )}
      </div>
    </div>
  );
}
