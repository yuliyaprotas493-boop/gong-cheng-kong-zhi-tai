// 按页懒拆（2026-12-18 工部大规模8）：文件/浏览器/ACP 三页从 App.tsx 抽出，
// 点开才下载本 chunk，首屏主包不背。共享小件由 App 注入 deps，
// 面板内部逻辑与 UI 原样。MiscDeps 为 type-only 引用，不拉 MiscPanels。
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, FIELDS, type ApiResponse } from "../api";
import type { MiscDeps } from "./MiscPanels";
import { FileIndexCard, FILE_INDEX_LIVE_EMPTY } from "../ui/RustLiveCards";
const ICON = { chevRight: "chevRight", search: "search", x: "x" };
// 按压反馈全局已有（refine.css button:active transform .97/.98），不再叠 Tailwind 独立 scale（会叠乘）。
// 已有 CSS 独立 scale 的元素用 PRESS_ONCE 取消全局 transform，只留一层缩放。
const PRESS_ONCE = "active:transform-none!";
const FOCUS = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]";

export function FilesPanel({ deps, bots, snap }: { deps: MiscDeps; bots: any[]; snap?: any }) {
  const {ApprovedTabs,ApprovedDetail,FileTransferSection,Icon,HomeSubpage,DetailLine,clockText,ScreenshotAsk,listTimeLabel}=deps;
  const [dir, setDir] = useState("");
  const [openPath, setOpenPath] = useState("");
  const [fileReview,setFileReview]=useState(false);
  const fileListRef = useRef<HTMLDivElement>(null);
  const filePreviewRef = useRef<HTMLElement>(null);
  const [lastFile, setLastFile] = useState("");
  const [fileQuery, setFileQuery] = useState("");
  const [fileKind, setFileKind] = useState<"all" | "dir" | "file">("all");
  const [pathCopied, setPathCopied] = useState<"" | "ok" | "fail">("");
  useEffect(() => { setFileQuery(""); setFileKind("all"); }, [dir]);
  useEffect(() => {
    if (openPath) {
      filePreviewRef.current?.scrollIntoView({ block: "start" });
      return;
    }
    if (!lastFile) return;
    const rows = fileListRef.current?.querySelectorAll<HTMLButtonElement>("button[data-file-path]");
    const target = Array.from(rows ?? []).find((button) => button.dataset.filePath === lastFile);
    target?.focus({ preventScroll: true });
    target?.scrollIntoView({ block: "nearest" });
  }, [openPath, lastFile]);
  const listQ = useQuery({
    queryKey: ["work-files", dir],
    queryFn: () => api.listWorkFiles({ dir }),
  });
  const readQ = useQuery({
    queryKey: ["work-file", openPath],
    queryFn: () => api.readWorkFile({ path: openPath }),
    enabled: !!openPath,
  });
  const entries = listQ.data?.entries ?? [];
  const shownEntries = entries.filter((e) =>
    (fileKind === "all" || (fileKind === "dir" ? e.isDir : !e.isDir)) &&
    e.name.toLowerCase().includes(fileQuery.trim().toLowerCase()));
  const parent = dir.includes("/") ? dir.slice(0, dir.lastIndexOf("/")) : "";
  const sizeWord = (n: number) =>
    n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`;
  const file = readQ.data;
  const binaryLike =
    !!file?.text && (file.text.includes("�") || /\.(png|jpe?g|gif|webp|pdf|zip|db|sqlite|mp4|mp3)$/i.test(openPath));
  return (
    <div className="space-y-3">
      <FileIndexCard live={snap?.fileIndexLive ?? FILE_INDEX_LIVE_EMPTY}/>
      <div ref={fileListRef} hidden={!!openPath}><section aria-label="工作区文件" className="grp wx3-file-list">
        <div className="wx3-file-crumb"><span>工作区文件</span><span className="wx3-meta">只读</span></div><nav aria-label="文件目录" className="wx3-crumbs"><button type="button" className={`min-h-[44px] min-w-[44px]`} onClick={() => {setDir("");setLastFile("");}}>根目录</button>{dir.split("/").filter(Boolean).map((part,i,parts)=><span key={i} className="min-w-0"> / <button type="button" aria-current={i === parts.length - 1 ? "page" : undefined} className={`min-h-[44px] min-w-[44px] max-w-full text-left [overflow-wrap:anywhere]`} onClick={()=>{setDir(parts.slice(0,i+1).join("/"));setLastFile("");}}>{part}</button></span>)}</nav>
        <div className="file-tools">
          <span className="file-tools-ico" aria-hidden="true"><Icon d={ICON.search} size={18} /></span>
          <input type="search" aria-label="在本目录找文件" placeholder="在本目录找文件" value={fileQuery}
            onChange={(e) => setFileQuery(e.target.value)} className="file-tools-input" />
          {fileQuery && (
            <button type="button" aria-label="清空文件搜索" onClick={() => setFileQuery("")} className="file-tools-clear">
              <Icon d={ICON.x} size={16} />
            </button>
          )}
        </div>
        <div className="file-chips" role="group" aria-label="按类型看文件">
          {([["all", "全部", entries.length], ["dir", "文件夹", entries.filter((e) => e.isDir).length], ["file", "文件", entries.filter((e) => !e.isDir).length]] as const).map(([k, label, n]) => (
            <button key={k} type="button" aria-pressed={fileKind === k} onClick={() => setFileKind(k)}
              className={`file-chip${fileKind === k ? " on" : ""}`}>{label}<span className="file-chip-n">{n}</span></button>
          ))}
          {(fileQuery || fileKind !== "all") && <span className="file-result-count" role="status">{shownEntries.length} / {entries.length} 项</span>}
        </div>
        {dir && (
          <button type="button" aria-label="返回上级目录"
            onClick={() => { setDir(parent); setOpenPath(""); }}
            className="wx3-back-row">
            ← 返回上级
          </button>
        )}
        {listQ.isPending ? (
          <p className="mt-2 text-[14px] text-[var(--dim)]">读取中…</p>
        ) : listQ.isError || listQ.data?.error ? (
          <div className="mt-2 space-y-1">
            <p role="alert" className="text-[14px] text-[var(--red)]">{entries.length > 0 ? "文件列表没读到最新，下面是上次读到的。" : listQ.data?.error || "文件列表读取失败，请重试。"}</p>
            <button type="button" onClick={() => void listQ.refetch()} disabled={listQ.isFetching} className="wx3-text-button w-full text-left disabled:opacity-50">
              {listQ.isFetching ? "正在重试…" : "重试读取"}
            </button>
          </div>
        ) : entries.length === 0 ? (
          <div className="mt-2"><p className="text-[14px] text-[var(--dim)]">这个目录是空的。</p><button type="button" disabled={listQ.isFetching} onClick={() => dir ? (setDir(parent), setOpenPath("")) : void listQ.refetch()} className={`mt-1 flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)] disabled:opacity-50`}>{dir ? "返回上级目录" : listQ.isFetching ? "正在重新读取…" : "重新读取"}</button></div>
        ) : shownEntries.length === 0 ? (
          <div className="file-empty">
            <p>没找到合条件的文件。</p>
            <button type="button" className="file-empty-clear" onClick={() => { setFileQuery(""); setFileKind("all"); }}>看全部</button>
          </div>
        ) : null}
        {entries.length > 0 && shownEntries.length > 0 && !listQ.isPending && (
          <ul className="grp-divide mt-1">
            {shownEntries.map((e, i) => (
              <li key={e.path}>
                <button
                  type="button"
                  aria-label={e.isDir ? `打开文件夹 ${e.name}` : `预览文件 ${e.name}`}
                  data-file-path={e.path}
                  style={{ animationDelay: `${Math.min(i, 8) * 45}ms` }}
                  onClick={() => (e.isDir ? (setDir(e.path), setOpenPath(""), setLastFile("")) : (setLastFile(e.path), setOpenPath(e.path)))}
                  className="file-row file-row-in flex w-full items-center gap-3 text-left"
                >
                  <span className="type-tile file-tile" aria-hidden="true">
                    {e.isDir ? "夹" : (e.name.split(".").pop() || "文").slice(0, 3).toUpperCase()}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block break-all text-[15px] font-medium leading-6 text-[var(--text)]">{e.name}</span>
                    <span className="block text-[12px] tabular-nums text-[var(--dim)]">
                      {e.isDir ? "文件夹" : sizeWord(e.size)} · {listTimeLabel(new Date(e.mtimeMs).toISOString())}
                    </span>
                  </span>
                  <span className="file-chev shrink-0 text-[var(--faint)]"><Icon d={ICON.chevRight} size={16} /></span>
                </button>
              </li>
            ))}
          </ul>
        )}
        {(listQ.isError || listQ.data?.error) && entries.length > 0 && shownEntries.length === 0 && (
          <div className="file-empty"><p>没找到合条件的文件。</p><button type="button" className="file-empty-clear" onClick={() => { setFileQuery(""); setFileKind("all"); }}>看全部</button></div>
        )}
      </section><section className="grp mt-3"><ApprovedDetail title="文件互发评审"><FileTransferSection bots={bots}/></ApprovedDetail></section></div>
      {openPath && (
        <section ref={filePreviewRef} aria-label="文件预览" className="grp wx3-file-preview file-preview-in"><button type="button" aria-label="关闭文件预览" onClick={() => setOpenPath("")} className="wx3-back-row file-back">‹ 返回文件列表</button>
          <div className="flex items-center gap-2"><p className="min-w-0 flex-1 break-all text-[16px] font-semibold leading-6 text-[var(--text)]">{openPath.split("/").pop() || openPath}</p><button type="button" aria-label="复制文件路径" className={`file-copy-btn min-h-[48px] min-w-[44px] shrink-0 text-sm text-[var(--accent)]`} onClick={async () => { try { await navigator.clipboard.writeText(openPath); setPathCopied("ok"); } catch { setPathCopied("fail"); } setTimeout(() => setPathCopied(""), 1800); }}>{pathCopied === "ok" ? "已复制 ✓" : pathCopied === "fail" ? "复制没成" : "复制路径"}</button><button type="button" aria-label="发给智能体评审" className={`min-h-[48px] min-w-[44px] shrink-0 text-sm text-[var(--accent)]`} onClick={()=>setFileReview(true)}>发起评审 ›</button></div>{fileReview&&<HomeSubpage title="文件评审" onClose={()=>setFileReview(false)}><FileTransferSection bots={bots} initialPath={openPath}/></HomeSubpage>}<details className="compact-detail"><summary>完整路径</summary><p className="break-all">{openPath}</p></details>
          {(readQ.isError || file?.error) && file?.text && (
            <div className="mt-1"><p role="alert" className="text-[14px] text-[var(--red)]">文件没读到最新，下面是上次读到的。</p><button type="button" disabled={readQ.isFetching} onClick={() => void readQ.refetch()} className="flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)] disabled:opacity-50">{readQ.isFetching ? "正在重试…" : "重试读取这个文件"}</button></div>
          )}
          {readQ.isPending && !file ? (
            <p className="mt-1 text-[14px] text-[var(--dim)]">读取中…</p>
          ) : (readQ.isError || file?.error) && !file?.text ? (
            <div className="mt-1"><p role="alert" className="text-[14px] leading-6 text-[var(--red)] [overflow-wrap:anywhere]">{file?.error || "文件读取失败。"}</p><button type="button" disabled={readQ.isFetching} onClick={() => void readQ.refetch()} className={`mt-1 flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)] disabled:opacity-50`}>{readQ.isFetching ? "正在重试…" : "重试读取这个文件"}</button></div>
          ) : binaryLike ? (
            <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
              二进制文件（{sizeWord(file?.size ?? 0)}），暂无预览。
            </p>
          ) : (
            <>
              <p className="mt-0.5 text-[13px] tabular-nums text-[var(--dim)]">
                {sizeWord(file?.size ?? 0)}{file?.truncated ? " · 太长，只显示前 60000 字" : ""}
              </p>
              <pre className="file-pre mt-2 max-h-[60dvh] overflow-auto whitespace-pre-wrap break-all rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[13px] leading-6 text-[var(--text)]">
                {file?.text ?? ""}
              </pre>
            </>
          )}

        </section>
      )}
    </div>
  );
}

// 浏览器只看面：多标签 + 地址栏 + 只读 iframe，操控后置明标。
// 被站点拦截（X-Frame-Options/CSP）时明说并给外部打开。
// 下方是浏览器任务真事件（browser-events.jsonl），等接管明标。
export function BrowserPanel({ deps, snap, bots }: { deps: MiscDeps; snap: any; bots: any[] }) {
  const {ApprovedTabs,BottomSheet,BrowserExecutionReplay,Icon,usePrefsCtx,listTimeLabel,clockText,DetailLine,ScreenshotAsk}=deps;
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const frameRef = useRef<HTMLIFrameElement | null>(null);
  const ctrlQ = useQuery({ queryKey: ["browser-control"], queryFn: () => api.getBrowserControl({}) });
  const [section,setSection]=useState("web"); const [authPending,setAuthPending]=useState<{name:string;grant:boolean}|null>(null);
  const [actor, setActor] = useState("我");
  const [grantName, setGrantName] = useState("");
  const [typeText, setTypeText] = useState("");
  const authorizedNames = ["我", "小总", ...(ctrlQ.data?.authorized.map((x) => x.name) ?? [])];
  const canControl = authorizedNames.includes(actor);
  const control = async (op: string, fn: (w: Window) => void) => {
    let ok = false; let detail = "";
    if (!canControl) { setNotice(`${actor} 未授权操控，只能看。先在下面授权名单里加上。`); return; }
    try {
      const w = frameRef.current?.contentWindow;
      if (!w) throw new Error("页面还没打开");
      fn(w); ok = true;
    } catch (e) {
      detail = "这个页面不能在控制台内操控，请外部打开。";
      setNotice(detail);
    }
    try {
      await api.recordBrowserOp({ id: `bop-${Date.now()}`, actor, op, detail: detail || (active?.url ?? ""), ok });
      await queryClient.invalidateQueries({ queryKey: ["browser-control"] });
      if (ok) setNotice(`${actor} 已${op}，留痕了。`);
    } catch (e) {
      setNotice(`操控留痕没成：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  const [tabs, setTabs] = useState<{ id: number; url: string }[]>([{ id: 1, url: "" }]);
  const [activeId, setActiveId] = useState(1);
  const [address, setAddress] = useState("");
  const [frameKey, setFrameKey] = useState(0);
  const [frameLoading, setFrameLoading] = useState(false);
  const [notice, setNotice] = useState("");
  const active = tabs.find((t) => t.id === activeId) ?? tabs[0];
  const go = () => {
    let url = address.trim();
    if (!url) {
      setNotice("先填地址。");
      return;
    }
    if (!/^https?:\/\//i.test(url)) url = `https://${url}`;
    try {
      new URL(url);
    } catch {
      setNotice("这个地址不像网址，检查一下。");
      return;
    }
    setNotice("");
    setTabs((cur) => cur.map((t) => (t.id === activeId ? { ...t, url } : t)));
    setFrameLoading(true);
    setFrameKey((k) => k + 1);
  };
  return (
    <div className="space-y-3">
      <section aria-label="浏览器只看面" className="grp bw-panel px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">浏览器</p>
        <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="浏览器标签">
          {tabs.map((t, i) => (
            <span key={t.id} className="flex items-center gap-1">
              <button type="button" aria-pressed={t.id === activeId}
                aria-label={`切换到标签 ${i + 1}${t.url ? `：${t.url}` : ""}`}
                onClick={() => { setActiveId(t.id); setAddress(t.url); setFrameLoading(!!t.url); }}
                className={`bw-tab flex min-h-[48px] max-w-[180px] items-center rounded-full px-4 py-2 text-[13px] font-semibold ${
                  t.id === activeId ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}>
                <span className="one-line">{t.url ? t.url.replace(/^https?:\/\//, "") : `标签 ${i + 1}`}</span>
              </button>
              {tabs.length > 1 && (
                <button type="button" aria-label={`关闭标签 ${i + 1}`}
                  onClick={() => {
                    const next = tabs.filter((x) => x.id !== t.id);
                    setTabs(next);
                    if (t.id === activeId && next[0]) {
                      setActiveId(next[0].id);
                      setAddress(next[0].url);
                    }
                  }}
                  className="bw-tab-close grid h-12 w-11 min-w-[44px] place-items-center rounded-full bg-[var(--surface-alt)] text-[var(--dim)]">
                  <Icon d={ICON.x} size={16} />
                </button>
              )}
            </span>
          ))}
          <button type="button" aria-label="新建浏览器标签"
            onClick={() => {
              const id = Date.now();
              setTabs((cur) => [...cur, { id, url: "" }]);
              setActiveId(id);
              setAddress("");
            }}
            className="bw-btn flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
            + 新标签
          </button>
        </div>
        <div className="mt-2 flex gap-2">
          <input type="url" inputMode="url" aria-label="浏览器地址栏" placeholder="填网址，比如 example.com"
            value={address} onChange={(e) => setAddress(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing && e.nativeEvent.keyCode !== 229) go(); }}
            className="bw-addr min-h-[52px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
          <button type="button" aria-label="打开这个网址" onClick={go}
            className="bw-open flex min-h-[52px] shrink-0 items-center rounded-full bg-[var(--accent)] px-5 py-2.5 text-[15px] font-semibold text-[var(--on-accent)]">
            打开
          </button>
        </div>
        {notice && <p role="alert" className="bw-notice mt-2 text-[14px] text-[var(--red)]">{notice}</p>}
        {active?.url ? (
          <>
            <div className="mt-3 flex flex-wrap gap-2">
              <button type="button" aria-label="刷新当前页" aria-busy={frameLoading} onClick={() => { setFrameLoading(true); setFrameKey((k) => k + 1); }}
                className="bw-btn flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
                刷新
              </button>
              <a href={active.url} target="_blank" rel="noreferrer" aria-label="在外部打开当前页"
                className="bw-btn flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
                外部打开
              </a>
              <button type="button" aria-label="复制当前地址"
                onClick={async () => {
                  try {
                    if (!navigator.clipboard?.writeText) throw new Error("Clipboard unavailable");
                    await navigator.clipboard.writeText(active.url);
                    setNotice("地址复制好了。");
                  } catch {
                    setNotice("复制没成，长按地址栏手动复制。");
                  }
                }}
                className="bw-btn flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
                复制地址
              </button>
            </div>
            {frameLoading && <div aria-hidden="true" className="bw-loadbar"><span /></div>}
            <iframe
              onLoad={() => setFrameLoading(false)}
              ref={frameRef}
              key={`${active.id}-${frameKey}`}
              title={`浏览器只看：${active.url}`}
              src={active.url}
              sandbox="allow-scripts allow-same-origin allow-forms allow-popups"
              className="bw-frame mt-3 h-[55dvh] w-full rounded-[24px] border border-[var(--border)] bg-white"
            />
            <p className="mt-1.5 text-[13px] leading-5 text-[var(--dim)]">
              白屏多半是站点不让内嵌，点外部打开看。页面里的点击输入不回传控制台。
            </p>
          </>
        ) : (
          <p className="mt-3 text-[14px] leading-6 text-[var(--dim)]">填个网址点打开，就能在这里看。</p>
        )}
        <div className="mt-3"><ApprovedTabs label="浏览器工作区" items={[{"id": "web", "label": "操控"}, {"id": "auth", "label": "授权"}, {"id": "ops", "label": "记录"}]} value={section} onChange={setSection}/><div className="mt-2 flex items-center gap-2 text-sm"><span className="min-w-0 flex-1 rounded-lg bg-[var(--surface-alt)] p-2 [overflow-wrap:anywhere]">{actor} · {canControl?"已授权":"未授权"}</span><span aria-hidden="true">→</span><span className="min-w-0 flex-1 rounded-lg bg-[var(--surface-alt)] p-2">{active?.url?"网页已指定":"未打开网页"}</span></div><div hidden={section!=="web"}>        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          多标签、地址栏，能看能停。有些站点不让内嵌，会白屏——点外部打开。
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <select aria-label="谁在操控浏览器" value={actor} onChange={(e) => setActor(e.target.value)}
            className="bw-select min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
            <option value="我">我（我）</option>
            <option value="小总">小总（Muse）</option>
            {bots.map((b) => <option key={b.name} value={displayName(b.name)}>{displayName(b.name)}</option>)}
          </select>
          <span className="text-[13px] text-[var(--dim)]">{canControl ? `${actor} 已授权可操控` : `${actor} 未授权，只能看不能操控`}</span>
        </div>
        <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label="浏览器操控">
          <button type="button" aria-label="向上滚动当前页" onClick={() => void control("向上滚动", (w) => w.scrollBy(0, -400))}
            className="bw-btn min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">上滚</button>
          <button type="button" aria-label="向下滚动当前页" onClick={() => void control("向下滚动", (w) => w.scrollBy(0, 400))}
            className="bw-btn min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">下滚</button>
          <button type="button" aria-label="点按当前页中心" onClick={() => void control("点按中心", (w) => { const el = w.document.elementFromPoint(w.innerWidth / 2, w.innerHeight / 2) as HTMLElement | null; if (!el) throw new Error("中心没元素"); el.click(); })}
            className="bw-btn min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">点中心</button>
          <button type="button" aria-label="停止加载当前页" onClick={() => void control("停止加载", (w) => w.stop())}
            className="bw-btn min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">停</button>
        </div>
        <div className="mt-2 flex gap-2">
          <input aria-label="往当前页输入文字" value={typeText} onChange={(e) => setTypeText(e.target.value)}
            placeholder="输入/填表文字" {...FIELDS.recordBrowserOp.detail}
            className="bw-addr min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
          <button type="button" aria-label="把文字填进当前页焦点框"
            onClick={() => void control("输入填表", (w) => { const el = w.document.activeElement as HTMLInputElement | null; if (!el || !("value" in el)) throw new Error("当前页没有焦点输入框"); el.value = typeText; el.dispatchEvent(new Event("input", { bubbles: true })); })}
            className="min-h-[48px] shrink-0 rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">填入</button>
        </div>
        </div><div hidden={section!=="auth"} className="mt-3">{ctrlQ.isError ? <div><p role="alert" className="text-sm text-[var(--red)]">授权名单没读出来，不是没人授权。{(ctrlQ.data?.authorized.length ?? 0) > 0 ? "下面是上次读到的名单。" : ""}</p><button type="button" disabled={ctrlQ.isFetching} onClick={() => void ctrlQ.refetch()} className={`mt-1 flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)] disabled:opacity-50`}>{ctrlQ.isFetching ? "正在重试…" : "重试读取授权名单"}</button></div> : <p className="text-sm text-[var(--dim)]">我、小总恒可；已授权 {(ctrlQ.data?.authorized.length??0)} 人</p>}
          <div className="grp-divide">
            {(ctrlQ.data?.authorized ?? []).map((x) => (
              <div key={x.name} className="flex min-h-[48px] flex-wrap items-center gap-2 py-1">
                <span className="min-w-0 flex-1 text-[14px] text-[var(--text)] [overflow-wrap:anywhere]">{x.name}<span className="text-[13px] text-[var(--dim)]"> · {x.grantedBy} 授权</span></span>
                <button type="button" aria-label={`收回${x.name}的操控授权`}
                  onClick={()=>setAuthPending({name:x.name,grant:false})}
                  className="bw-btn min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--red)]">收回</button>
              </div>
            ))}
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <select aria-label="授权给谁操控" value={grantName} onChange={(e) => setGrantName(e.target.value)}
              className="bw-select min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
              <option value="">授权给…</option>
              {bots.map((b) => <option key={b.name} value={displayName(b.name)}>{displayName(b.name)}</option>)}
            </select>
            <button type="button" aria-label="确认授权操控"
              onClick={() => { if (!grantName) { setNotice("先选授权给谁。"); return; } setAuthPending({name:grantName,grant:true}); }}
              className="bw-open min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)]">授权</button>
          </div>
</div><div hidden={section!=="ops"}>{(ctrlQ.data?.ops.length ?? 0) > 0 ? (<>
            {ctrlQ.isError && <div className="mt-2"><p role="alert" className="text-sm text-[var(--red)]">操作记录没读到最新，下面是上次读到的。</p><button type="button" disabled={ctrlQ.isFetching} onClick={() => void ctrlQ.refetch()} className="flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)] disabled:opacity-50">{ctrlQ.isFetching ? "正在刷新…" : "刷新操作记录"}</button></div>}
            <div className="grp-divide mt-2">
              {(ctrlQ.data?.ops ?? []).map((o) => (
                <p key={o.id} className="bw-op-row py-1.5 text-[13px] leading-5 text-[var(--dim)] [overflow-wrap:anywhere]">
                  {clockText(o.createdAt)} · {o.actor} {o.op} · {o.ok ? "成了" : "没成"}
                </p>
              ))}
            </div></>
          ) : <div className="py-3"><p role={ctrlQ.isError ? "alert" : undefined} className={`text-sm ${ctrlQ.isError ? "text-[var(--red)]" : "text-[var(--dim)]"}`}>{ctrlQ.isError ? "操作记录没读出来。" : "暂无操作记录"}</p><button type="button" disabled={ctrlQ.isFetching} onClick={() => void ctrlQ.refetch()} className={`mt-1 flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)] disabled:opacity-50`}>{ctrlQ.isFetching ? "正在刷新…" : "刷新操作记录"}</button></div>}</div></div>
      </section>
      <BottomSheet open={!!authPending} title="核对浏览器权限" onClose={()=>setAuthPending(null)}>{authPending&&<div className="space-y-3 py-3"><DetailLine label="操作者" value={actor}/><DetailLine label="对象" value={authPending.name}/><DetailLine label="变更" value={authPending.grant?"授予操控权限":"收回操控权限"}/><p className="text-sm text-[var(--dim)]">保留原有服务端授权检查和同源限制。</p><button type="button" className={`min-h-[48px] w-full rounded-xl bg-[var(--accent)] text-[var(--on-accent)]`} onClick={()=>{const a=authPending;setAuthPending(null);void api.setBrowserAuth({...a,grantedBy:actor}).then(()=>queryClient.invalidateQueries({queryKey:["browser-control"]})).catch(e=>setNotice(e instanceof Error?e.message:"授权未完成"))}}>确认变更</button></div>}</BottomSheet>
      <ScreenshotAsk bots={bots} />
      <section aria-label="浏览器任务事件" className="grp bw-replay px-4 py-3">
        <p className="mb-3 text-[17px] font-semibold text-[var(--text)]">浏览器任务回放</p>
        <BrowserExecutionReplay events={snap.browserEvents}/>
      </section>
    </div>
  );
}

// ACP 统一接入面：逐家入口实测（--version 探针），协议本身未通明标，
// 现行 argv 适配继续用，不推倒。未接入本控制台的平台停用不测。
const ACP_PROVIDERS: { id: string; name: string; note: string }[] = [
  { id: "claude-code", name: "Claude Code", note: "现行 argv 适配在用" },
  { id: "codex", name: "Codex CLI", note: "现行 argv 适配在用" },
  { id: "opencode", name: "OpenCode", note: "现行 argv 适配在用" },
  { id: "qoder", name: "Qoder 国际版", note: "现行 argv 适配在用" },
  { id: "qoder-cn", name: "Qoder CN", note: "现行 argv 适配在用" },
  { id: "zcode", name: "ZCode", note: "现行 argv 适配在用" },
  { id: "minimax", name: "MiniMax Code", note: "现行 argv 适配在用" },
  { id: "gemini", name: "Gemini CLI", note: "现行 argv 适配在用" },
  { id: "muse", name: "Muse", note: "总指挥本机，无本地 CLI 入口探针" },
  { id: "deepseek", name: "DeepSeek", note: "经 OpenCode 用，无独立入口" },
  { id: "glm", name: "GLM API", note: "API 接入，无本地入口" },
  { id: "today", name: "Today", note: "网页/App，无 CLI/API" },
  { id: "orca", name: "Orca", note: "编排服务，按需启停" },
  { id: "antigravity", name: "谷歌反重力", note: "未启用" },
];
export function AcpPanel({ deps, snap }: { deps: MiscDeps; snap: any }) {
  const {ApprovedDetail,ApprovedTabs,HomeSubpage,DetailLine,clockText,listTimeLabel}=deps;
  const [tab,setTab]=useState("status"); const [selected,setSelected]=useState(""); const [tested,setTested]=useState(false);
  const [prompt, setPrompt] = useState("");
  const [reply, setReply] = useState("");
  const [acpError, setAcpError] = useState("");
  const [lastSent, setLastSent] = useState("");
  const session = useMutation({
    mutationFn: (text: string) => api.acpSession({ prompt: text }),
    onSuccess: (r) => {
      setTested(r.ok);
      if (r.ok) {
        setAcpError("");
        setReply(
          r.streamedText +
            (r.permissionCards > 0
              ? `\n（${r.permissionCards} 张权限卡进了待我定，批了才继续）`
              : ""),
        );
      } else {
        setReply(r.streamedText);
        setAcpError(r.error || "ACP 会话没完成。");
      }
    },
    onError: (e) => {setTested(false);setAcpError(`没发成：${e instanceof Error ? e.message : "服务异常"}。`);},
  });
  const sendAcp = (text: string) => { setLastSent(text); session.mutate(text); };
  const probeQ = useQuery({
    queryKey: ["acp-probe"],
    queryFn: () => api.acpProbe({}),
    staleTime: 60000,
  });
  const probed = new Map<string, ApiResponse<typeof api, "acpProbe">["providers"][number]>((probeQ.data?.providers ?? []).map((p) => [p.id, p]));
  const sessionsByAgent = new Map<string, number>(snap.sessionsLive.byAgent.map((b) => [b.agent, b.count]));
  return (
    <div className="space-y-3"><ApprovedTabs label="ACP 接入视图" value={tab} onChange={setTab} items={[{id:"status",label:"接入状态"},{id:"test",label:"会话测试"}]}/>
      <section aria-label="ACP 接入状态" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">ACP 统一接入</p>
        <p className="mt-1 text-[13px] tabular-nums text-[var(--dim)]">
          {probeQ.isPending
            ? "正在检测…"
            : probeQ.isError
              ? probeQ.data ? "没读到最新，下面是上次检测结果。" : "暂无结果。"
              : `检测于 ${probeQ.data?.probedAt ? listTimeLabel(probeQ.data.probedAt) : "刚刚"}`}
        </p>
        {tab==="test"&&<><label className="mt-3 block text-[13px] text-[var(--dim)]">
          发一句给 OpenCode（ACP 真会话）
          <input
            aria-label="ACP 会话输入"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="比如：只回两个字：收到"
            className={`mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)] ${FOCUS}`}
          />
        </label>
        <button type="button" aria-label="发送 ACP 会话" disabled={session.isPending || !prompt.trim()}
          onClick={() => sendAcp(prompt.trim())}
          className={`mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2 text-[14px] font-semibold text-[var(--on-accent)] disabled:opacity-50 ${PRESS_ONCE}`}>
          {session.isPending ? "会话进行中…（权限卡去待我定批）" : "发送"}
        </button>
        {reply && (
          <p className="mt-2 whitespace-pre-wrap [overflow-wrap:anywhere] rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[14px] leading-6 text-[var(--text)]">
            {reply}
          </p>
        )}
        {acpError && <div className="mt-2"><p role="alert" className="text-[14px] text-[var(--red)] [overflow-wrap:anywhere]">{acpError}</p>{lastSent && <button type="button" disabled={session.isPending} onClick={() => sendAcp(lastSent)} className={`mt-1 flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)] disabled:opacity-50 ${PRESS_ONCE}`}>{session.isPending ? "正在重发…" : "重新发送这一句"}</button>}</div>}
        </>}{tab==="status"&&<><button type="button" aria-label="重新检测" disabled={probeQ.isFetching}
          onClick={() => void probeQ.refetch()}
          className={`mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50 ${PRESS_ONCE}`}>
          {probeQ.isFetching ? "检测中…" : "重新检测"}
        </button>
        <details className="wx4-disclosure"><summary>接入方式与限制<span aria-hidden="true">›</span></summary><div className="wx4-detail">        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          OpenCode 已连接；其余各家状态如下。
        </p>
</div></details></>}
      </section>
      {tab==="status"&&<section aria-label="各家入口" className="grp px-4 py-3"><div style={{display:"grid",gridTemplateColumns:"minmax(0,1fr) 80px 74px",gap:8,alignItems:"center"}}><b>平台</b><small>入口</small><small>协议</small>{ACP_PROVIDERS.map(p=>{const probe=probed.get(p.id);return <button key={p.id} type="button" aria-haspopup="dialog" aria-expanded={selected===p.id} className={PRESS_ONCE} onClick={()=>setSelected(p.id)} style={{gridColumn:"1 / -1",display:"grid",gridTemplateColumns:"minmax(0,1fr) 80px 74px",gap:8,textAlign:"left",minHeight:48,alignItems:"center",borderTop:"1px solid var(--border)"}}><span className="min-w-0 [overflow-wrap:anywhere]">{p.name}</span><small>{p.id==="antigravity"?"停用":probe?probe.found?"已发现":"未发现":"未测"}</small><small>{p.id==="opencode"&&tested?"本次成功":p.id==="antigravity"?"停用":p.id==="opencode"?"未连接":"未连接"}</small></button>;})}</div>{ACP_PROVIDERS.filter(p=>p.id===selected).map(p=><HomeSubpage key={p.id} title={p.name} onClose={()=>setSelected("")} nested><section className="grp px-4 py-3"><p className="[overflow-wrap:anywhere]">{p.note}</p><DetailLine label="入口版本" value={probed.get(p.id)?.version||"未知"}/><DetailLine label="会话数" value={String(sessionsByAgent.get(p.id)??"未记录")}/><DetailLine label="协议" value={p.id==="opencode"&&tested?"本次测试成功":p.id==="opencode"?"未连接":"未连接"}/></section></HomeSubpage>)}</section>}

    </div>
  );
}

// 技能落盘区（技能库页顶）：页面状态以文件为准，装/卸/启停真写文件，
// 变更留记录可回滚，刷新不回弹。不做市场、不外网自动装。
