// 记录搜索（微信式记录页搜索面板）。
// 用途：给工程控制台的「记录」页一个独立的搜索面板。顶部一个搜索框（placeholder「搜索」），
// 没输入时给出「搜索指定内容」分类格：群成员 / 日期 / 图片与视频 / 文件 / 链接，
// 再拼上调用方传入的记录类型 kinds；输入关键词或选中任一分类后切到结果列表——
// 每行是微信聊天记录式的「头像 + 名字 + 右上人话时间 + 一行摘要」，搜索词在名字和摘要里高亮，
// 点整行通过 onPick 把记录 id 回抛给调用方去跳转。
// 设计约束：
//   1. 纯呈现层，不 import App/api/dashboard（scripts/check-arch.mjs 守）。
//      数据、头像、中文名、清洗后的文案、类型名一律由调用方以函数注入，组件自己不取数、不改数据。
//   2. 样式只用 tailwind 类 + 主题 CSS 变量（--surface/--text/--dim/--faint/--surface-alt/--border），
//      米黄白克制配色；所有可点区域触控区 ≥ 44px；按 390 宽手机屏设计，横向不溢出（页签区横向滚动）。
//   3. 没有结果时给一句人话「没找到，换个词试试」加可操作出口（清空/取消筛选/查看全部/重置），不做空白页。
//   4. 键盘与焦点：Esc 分层退出（清词→清筛选→返回子页，组词中不拦截）；触发元素被卸载的动作
//      在键盘操作时把焦点还给搜索框，触摸不清焦也不回焦免得无故弹键盘；结果数走 aria-live polite
//      且 live 区不重挂。输入字号 16px 与全局 interaction-fixes.css 移动端
//      input{font-size:16px!important} 口径对齐（改前 computed 已是 16，非本文件独创防缩放）。
//      reduced-motion 由 interaction-fixes.css 的 rs-* 规则覆盖（新按钮复用 rs-tab），
//      本文件不重复定义。
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { bucketOf, dayDiff, msUntilNextLocalMidnight, parseTime } from "./recordDateBuckets.mjs";

export type RecordItem = {
  id: string;
  from: string;
  to?: string;
  time: string;
  kind: string;
  text: string;
};

export type RecordSearchProps = {
  items: RecordItem[];
  kinds: { name: string; count: number }[];
  onPick: (id: string) => void;
  renderAvatar: (name: string) => ReactNode;
  displayName: (name: string) => string;
  cleanText: (text: string) => string;
  kindLabel: (kind: string) => string;
};

type DateBucket = "today" | "yesterday" | "week" | "earlier";

type Filter =
  | { type: "person"; name: string }
  | { type: "date"; bucket: DateBucket }
  | { type: "media" }
  | { type: "file" }
  | { type: "link" }
  | { type: "record"; name: string };

type Stage = "home" | "people" | "date";

const MEDIA_RE = /(图片|截图|视频|图)/;
const FILE_RE = /(文件|附件|文档)|\.(pdf|docx?|xlsx?|pptx?|txt|csv|md|json|xml|zip|rar|7z|apk|ipa|dmg|mp4|mov|avi|mp3|wav|m4a|png|jpe?g|gif|webp|psd)\b/i;
const LINK_RE = /https?:\/\//i;

const DATE_BUCKETS: { key: DateBucket; label: string }[] = [
  { key: "today", label: "今天" },
  { key: "yesterday", label: "昨天" },
  { key: "week", label: "近7天" },
  { key: "earlier", label: "更早" },
];

const GLYPH: Record<string, string[]> = {
  users: [
    "M5 7a4 4 0 1 0 8 0a4 4 0 1 0 -8 0",
    "M3 21v-2a4 4 0 0 1 4 -4h4a4 4 0 0 1 4 4v2",
    "M16 3.13a4 4 0 0 1 0 7.75",
    "M21 21v-2a4 4 0 0 0 -3 -3.85",
  ],
  calendar: ["M5 5h14a1 1 0 0 1 1 1v13a1 1 0 0 1 -1 1H5a1 1 0 0 1 -1 -1V6a1 1 0 0 1 1 -1z", "M8 3v4", "M16 3v4", "M4 9h16"],
  image: ["M4 5h16v14H4z", "M4 15.5l4.5 -4.5l4 4l2.5 -2.5L20 17", "M9 9.5m-1.2 0a1.2 1.2 0 1 0 2.4 0a1.2 1.2 0 1 0 -2.4 0"],
  file: ["M6 3h7l5 5v13H6z", "M13 3v5h5"],
  link: [
    "M10.5 13.5a4 4 0 0 0 5.66 0l2 -2a4 4 0 0 0 -5.66 -5.66l-1 1",
    "M13.5 10.5a4 4 0 0 0 -5.66 0l-2 2a4 4 0 0 0 5.66 5.66l1 -1",
  ],
  search: ["M3 10a7 7 0 1 0 14 0a7 7 0 1 0 -14 0", "M21 21l-6 -6"],
  kind: ["M5 4h9l5 5v11H5z", "M14 4v5h5"],
};

function Glyph({ name, size = 18 }: { name: string; size?: number }) {
  const paths = GLYPH[name] ?? GLYPH.kind;
  return (
    <svg viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor"
      strokeWidth={1.7} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {paths.map((d, i) => (
        <path key={i} d={d} />
      ))}
    </svg>
  );
}

function pad2(n: number): string {
  return n < 10 ? `0${n}` : String(n);
}

/** 人话时间：今天给时分，昨天给「昨天」，往年给「12月3日 / 2025年12月3日」。 */
function humanTime(value: string, now: Date): string {
  const d = parseTime(value);
  if (!d) return value ?? "";
  const diff = dayDiff(value, now);
  if (diff === 0) return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  if (diff === 1) return "昨天";
  if (d.getFullYear() === now.getFullYear()) return `${d.getMonth() + 1}月${d.getDate()}日`;
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日`;
}

/** 搜索词高亮：命中片段套 <mark>，米黄底色用 inline style（tailwind 任意值写法在个别构建下不稳）。 */
function highlight(text: string, query: string): ReactNode {
  const needle = query.trim().toLowerCase();
  if (!needle || !text) return text;
  const hay = text.toLowerCase();
  const out: ReactNode[] = [];
  let from = 0;
  let idx = hay.indexOf(needle);
  let key = 0;
  while (idx !== -1) {
    if (idx > from) out.push(text.slice(from, idx));
    out.push(
      <mark key={key++} className="rs-mark" style={{ background: "#f3e5c3", color: "#4a3f2a", borderRadius: 3, padding: "0 1px" }}>
        {text.slice(idx, idx + needle.length)}
      </mark>,
    );
    from = idx + needle.length;
    idx = hay.indexOf(needle, from);
  }
  if (from < text.length) out.push(text.slice(from));
  return out.length ? out : text;
}

function truncate(text: string, max = 40): string {
  const one = text.replace(/\s+/g, " ").trim();
  return one.length > max ? `${one.slice(0, max)}…` : one;
}

export function RecordSearch({ items, kinds, onPick, renderAvatar, displayName, cleanText, kindLabel }: RecordSearchProps) {
  const [query, setQuery] = useState("");
  const [stage, setStage] = useState<Stage>("home");
  const [filter, setFilter] = useState<Filter | null>(null);
  const [tab, setTab] = useState("all");
  const [now, setNow] = useState(() => new Date());
  const inputRef = useRef<HTMLInputElement>(null);
  const countId = useId();
  const resultsId = useId();
  // 焦点管理：触发元素会被卸载的动作（清空/重置/取消筛选/返回/选筛选）后，
  // 键盘操作（click 的 detail 为 0）时把焦点还给搜索框，不让它掉回 body；
  // 触摸/鼠标操作不抢焦点，避免手机上无故弹出键盘。
  const focusInput = () => inputRef.current?.focus({ preventScroll: true });
  const focusInputIfKeyboard = (e?: { detail: number }) => {
    if (!e || e.detail === 0) focusInput();
  };
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>;
    const scheduleMidnight = () => {
      timer = setTimeout(() => {
        setNow(new Date());
        scheduleMidnight();
      }, msUntilNextLocalMidnight(new Date()));
    };
    const refreshOnReturn = () => {
      if (document.visibilityState === "visible") {
        clearTimeout(timer);
        setNow(new Date());
        scheduleMidnight();
      }
    };
    scheduleMidnight();
    window.addEventListener("focus", refreshOnReturn);
    document.addEventListener("visibilitychange", refreshOnReturn);
    return () => {
      clearTimeout(timer);
      window.removeEventListener("focus", refreshOnReturn);
      document.removeEventListener("visibilitychange", refreshOnReturn);
    };
  }, []);

  const people = useMemo(() => {
    const counter = new Map<string, number>();
    for (const it of items) {
      if (it.from) counter.set(it.from, (counter.get(it.from) ?? 0) + 1);
      if (it.to) counter.set(it.to, (counter.get(it.to) ?? 0) + 1);
    }
    return [...counter.entries()]
      .map(([name, count]) => ({ name, count }))
      .sort((a, b) => b.count - a.count || a.name.localeCompare(b.name, "zh"));
  }, [items]);

  const bucketCounts = useMemo(() => {
    const counts: Record<DateBucket, number> = { today: 0, yesterday: 0, week: 0, earlier: 0 };
    for (const it of items) {
      const bucket = bucketOf(it.time, now);
      if (bucket !== null) counts[bucket] += 1;
    }
    return counts;
  }, [items, now]);

  const matchesFilter = (it: RecordItem): boolean => {
    if (!filter) return true;
    switch (filter.type) {
      case "person":
        return it.from === filter.name || it.to === filter.name;
      case "date":
        return bucketOf(it.time, now) === filter.bucket;
      case "media":
        return MEDIA_RE.test(it.text ?? "");
      case "file":
        return FILE_RE.test(it.text ?? "");
      case "link":
        return LINK_RE.test(it.text ?? "");
      case "record":
        return it.kind === filter.name;
      default:
        return true;
    }
  };

  const matchesTab = (it: RecordItem): boolean => {
    if (tab === "all") return true;
    if (tab === "image") return MEDIA_RE.test(it.text ?? "");
    if (tab === "file") return FILE_RE.test(it.text ?? "");
    if (tab === "link") return LINK_RE.test(it.text ?? "");
    if (tab.startsWith("kind:")) return it.kind === tab.slice(5);
    return true;
  };

  const results = useMemo(() => {
    const q = query.trim().toLowerCase();
    return items.filter((it) => {
      if (!matchesFilter(it)) return false;
      if (!matchesTab(it)) return false;
      if (q) {
        const hay = `${displayName(it.from)} ${it.from} ${it.to ?? ""} ${it.to ? displayName(it.to) : ""} ${it.text}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [items, filter, query, tab, now, displayName]);

  const searching = query.trim() !== "" || filter !== null || tab !== "all";

  const clearQuery = (e?: { detail: number }) => {
    setQuery("");
    // ×/「清空关键词」随之卸载。键盘激活（detail=0）才回焦搜索框，不让焦点掉回 body；
    // 触摸/鼠标不回焦：键盘已收起时点 × 不重新弹键盘（刑部 F7）。
    focusInputIfKeyboard(e);
  };
  // 清空钮 mousedown 阻止默认聚焦转移（同仓 clearableInput 的 ClearButton 既有写法）：
  // 输入中触摸点 × 不清焦、键盘不收；键盘已收起时也不抢焦。click 照常触发。
  const keepFocusOnClear = (e: { preventDefault: () => void }) => e.preventDefault();

  const resetAll = (e?: { detail: number }) => {
    setQuery("");
    setFilter(null);
    setTab("all");
    setStage("home");
    focusInputIfKeyboard(e);
  };

  const pickFilter = (next: Filter, e?: { detail: number }) => {
    setFilter(next);
    setTab("all");
    setStage("home");
    focusInputIfKeyboard(e);
  };

  const removeFilter = (e?: { detail: number }) => {
    setFilter(null);
    focusInputIfKeyboard(e);
  };

  const goStage = (next: Stage, e?: { detail: number }) => {
    setStage(next);
    focusInputIfKeyboard(e);
  };

  // Esc 分层退出：先清关键词，再清筛选/页签，最后从成员/日期子页返回；
  // 输入法组词中的 Esc 只取消组词，不动搜索状态。
  const onEscapeKeyDown = (e: ReactKeyboardEvent) => {
    if (e.key !== "Escape" || e.nativeEvent.isComposing) return;
    if (query) setQuery("");
    else if (filter || tab !== "all") {
      setFilter(null);
      setTab("all");
      setStage("home");
    } else if (stage !== "home") setStage("home");
    else return;
    e.preventDefault();
    focusInput();
  };

  const tabs = useMemo(
    () => [
      { key: "all", label: "全部" },
      { key: "image", label: "图片" },
      { key: "file", label: "文件" },
      { key: "link", label: "链接" },
      ...kinds.slice(0, 3).map((k) => ({ key: `kind:${k.name}`, label: kindLabel(k.name) })),
    ],
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [kinds, kindLabel],
  );

  const filterLabel = filter
    ? filter.type === "person"
      ? `群成员 · ${displayName(filter.name)}`
      : filter.type === "date"
        ? `日期 · ${DATE_BUCKETS.find((b) => b.key === filter.bucket)?.label ?? ""}`
        : filter.type === "record"
          ? `类型 · ${kindLabel(filter.name)}`
          : filter.type === "media"
            ? "图片与视频"
            : filter.type === "file"
              ? "文件"
              : "链接"
    : "";

  const cell = "flex min-h-[44px] items-center justify-center rounded-full px-3 text-[13px]";

  return (
    <div className="w-full min-w-0 overflow-hidden" onKeyDown={onEscapeKeyDown}>
      {/* 顶部搜索框：有字才出「取消」 */}
      <div className="flex items-center gap-2">
        <div className="rs-box flex min-h-[44px] min-w-0 flex-1 items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--surface-alt)] px-3">
          <span className="rs-ico shrink-0 text-[var(--faint)]">
            <Glyph name="search" size={16} />
          </span>
          <input
            ref={inputRef}
            type="text"
            inputMode="search"
            enterKeyHint="search"
            autoComplete="off"
            autoCorrect="off"
            spellCheck={false}
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              if (e.target.value.trim()) setStage("home");
            }}
            placeholder="搜索"
            aria-label="搜索记录"
            aria-controls={searching ? resultsId : undefined}
            aria-describedby={searching ? countId : undefined}
            className="min-h-[44px] min-w-0 flex-1 bg-transparent text-[16px] text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
          {query ? (
            <button type="button" aria-label="清空关键词" onMouseDown={keepFocusOnClear} onClick={clearQuery}
              className="rs-clear -mr-1 flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-[18px] leading-none text-[var(--faint)]">×</button>
          ) : null}
        </div>
        {query || filter || tab !== "all" ? (
          <button type="button" onClick={resetAll} aria-label="清空搜索与筛选" className={cell + " shrink-0 text-[var(--dim)] active:bg-[var(--surface-alt)]"}>重置</button>
        ) : null}
      </div>

      {/* 未输入：搜索指定内容（分类格 / 人列表 / 日期档） */}
      {!searching && stage === "home" ? (
        <section className="mt-2">
          <h2 className="text-[13px] font-semibold text-[var(--dim)]">搜索指定内容</h2>
          <div className="mt-2 grid grid-cols-3 gap-2">
            <button type="button" onClick={(e) => goStage("people", e)} style={{ animationDelay: "0ms" }}
              className="rs-cell flex min-h-[56px] items-center justify-center gap-1.5 rounded-2xl border border-[var(--border)] bg-[var(--surface-alt)] px-1 py-2 active:opacity-70">
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--surface)] text-[var(--dim)]">
                <Glyph name="users" />
              </span>
              <span className="text-[12px] leading-tight text-[var(--dim)]">群成员</span>
            </button>
            <button type="button" onClick={(e) => goStage("date", e)} style={{ animationDelay: "45ms" }}
              className="rs-cell flex min-h-[56px] items-center justify-center gap-1.5 rounded-2xl border border-[var(--border)] bg-[var(--surface-alt)] px-1 py-2 active:opacity-70">
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--surface)] text-[var(--dim)]">
                <Glyph name="calendar" />
              </span>
              <span className="text-[12px] leading-tight text-[var(--dim)]">日期</span>
            </button>
            <button type="button" onClick={(e) => pickFilter({ type: "media" }, e)} style={{ animationDelay: "90ms" }}
              className="rs-cell flex min-h-[56px] items-center justify-center gap-1.5 rounded-2xl border border-[var(--border)] bg-[var(--surface-alt)] px-1 py-2 active:opacity-70">
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--surface)] text-[var(--dim)]">
                <Glyph name="image" />
              </span>
              <span className="text-[12px] leading-tight text-[var(--dim)]">图片与视频</span>
            </button>
            <button type="button" onClick={(e) => pickFilter({ type: "file" }, e)} style={{ animationDelay: "135ms" }}
              className="rs-cell flex min-h-[56px] items-center justify-center gap-1.5 rounded-2xl border border-[var(--border)] bg-[var(--surface-alt)] px-1 py-2 active:opacity-70">
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--surface)] text-[var(--dim)]">
                <Glyph name="file" />
              </span>
              <span className="text-[12px] leading-tight text-[var(--dim)]">文件</span>
            </button>
            <button type="button" onClick={(e) => pickFilter({ type: "link" }, e)} style={{ animationDelay: "180ms" }}
              className="rs-cell flex min-h-[56px] items-center justify-center gap-1.5 rounded-2xl border border-[var(--border)] bg-[var(--surface-alt)] px-1 py-2 active:opacity-70">
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--surface)] text-[var(--dim)]">
                <Glyph name="link" />
              </span>
              <span className="text-[12px] leading-tight text-[var(--dim)]">链接</span>
            </button>
            {kinds.map((k, ki) => (
              <button key={k.name} type="button" onClick={(e) => pickFilter({ type: "record", name: k.name }, e)} style={{ animationDelay: `${Math.min(5 + ki, 10) * 45}ms` }}
                className="rs-cell flex min-h-[56px] items-center justify-center gap-1.5 rounded-2xl border border-[var(--border)] bg-[var(--surface-alt)] px-1 py-2 active:opacity-70">
                <span className="flex h-8 w-8 items-center justify-center rounded-full bg-[var(--surface)] text-[var(--dim)]">
                  <Glyph name="kind" />
                </span>
                <span className="flex w-full items-center justify-center gap-1 text-[12px] leading-tight text-[var(--dim)]">
                  <span className="max-w-[72px] truncate">{kindLabel(k.name)}</span>
                  <span className="text-[11px] text-[var(--faint)]">{k.count}</span>
                </span>
              </button>
            ))}
          </div>
        </section>
      ) : null}

      {/* 群成员名单 */}
      {!searching && stage === "people" ? (
        <section className="mt-3">
          <div className="flex items-center gap-2">
            <button type="button" onClick={(e) => goStage("home", e)}
              className={cell + " -ml-3 shrink-0 text-[var(--dim)] active:bg-[var(--surface-alt)]"}>
              返回
            </button>
            <h2 className="text-[13px] font-semibold text-[var(--dim)]">群成员</h2>
          </div>
          <div className="mt-1">
            {people.length === 0 ? (
              <p className="py-6 text-center text-[13px] text-[var(--faint)]">没有可搜的成员</p>
            ) : (
              people.map((p, pi) => (
                <button key={p.name} type="button" onClick={(e) => pickFilter({ type: "person", name: p.name }, e)} style={{ animationDelay: `${Math.min(pi, 10) * 40}ms` }}
                  className="rs-row flex min-h-[56px] w-full items-center gap-3 rounded-xl px-1 text-left active:bg-[var(--surface-alt)]">
                  <span className="flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-full bg-[var(--surface-alt)]">
                    {renderAvatar(p.name)}
                  </span>
                  <span className="min-w-0 flex-1 truncate text-[15px] text-[var(--text)]">{displayName(p.name)}</span>
                  <span className="shrink-0 text-[12px] text-[var(--faint)]">{p.count} 条</span>
                </button>
              ))
            )}
          </div>
        </section>
      ) : null}

      {/* 日期四档 */}
      {!searching && stage === "date" ? (
        <section className="mt-3">
          <div className="flex items-center gap-2">
            <button type="button" onClick={(e) => goStage("home", e)}
              className={cell + " -ml-3 shrink-0 text-[var(--dim)] active:bg-[var(--surface-alt)]"}>
              返回
            </button>
            <h2 className="text-[13px] font-semibold text-[var(--dim)]">日期</h2>
          </div>
          <div className="mt-1">
            <p className="mb-1 text-[12px] text-[var(--faint)]">日期档按今天及过去日期分组；晚于今天的日期不会计入这四档。</p>
            {DATE_BUCKETS.map((b, bi) => (
              <button key={b.key} type="button" onClick={(e) => pickFilter({ type: "date", bucket: b.key }, e)} style={{ animationDelay: `${bi * 40}ms` }}
                className="rs-row flex min-h-[56px] w-full items-center gap-3 rounded-xl px-1 text-left active:bg-[var(--surface-alt)]">
                <span className="min-w-0 flex-1 truncate text-[15px] text-[var(--text)]">{b.label}</span>
                <span className="shrink-0 text-[12px] text-[var(--faint)]">{bucketCounts[b.key]} 条</span>
              </button>
            ))}
          </div>
        </section>
      ) : null}

      {/* 有搜索词或筛选：结果列表 */}
      {searching ? (
        <section className="mt-3">
          <div className="flex items-center gap-2">
            <div className="rs-tabs -mx-3 flex min-w-0 flex-1 gap-2 overflow-x-auto px-3 pb-1">
              {tabs.map((t) => (
                <button key={t.key} type="button" onClick={() => setTab(t.key)}
                  aria-pressed={tab === t.key}
                  className={cell + " rs-tab shrink-0 whitespace-nowrap " + (tab === t.key
                    ? "bg-[var(--text)] text-[var(--surface)]"
                    : "bg-[var(--surface-alt)] text-[var(--dim)] active:opacity-70")}>
                  {t.label}
                </button>
              ))}
            </div>
          </div>
          {filter ? (
            <div className="mt-2 flex items-center gap-2">
              <button type="button" className="micro-filter-token min-h-[44px]" aria-label={`取消筛选：${filterLabel}`} onClick={removeFilter}><span>{filterLabel}</span><span aria-hidden="true">×</span></button>
            </div>
          ) : null}
          {/* live 区本身不重挂（重挂会漏播报）；弹跳动画只重挂内层 span */}
          <p id={countId} role="status" aria-live="polite" aria-atomic="true" className="micro-search-count">
            <span key={results.length} className="rs-count inline-block">{results.length} 条结果</span>
          </p>
          {results.length === 0 ? (
            <div id={resultsId} className="rs-empty py-10 text-center">
              <p className="text-[14px] text-[var(--faint)]">没找到，换个词试试</p>
              <div className="mt-3 flex flex-wrap items-center justify-center gap-2">
                {query ? (
                  <button type="button" onMouseDown={keepFocusOnClear} onClick={clearQuery}
                    className={cell + " rs-tab bg-[var(--surface-alt)] text-[var(--dim)] active:opacity-70"}>清空关键词</button>
                ) : null}
                {filter ? (
                  <button type="button" onClick={removeFilter} aria-label={`取消筛选：${filterLabel}`}
                    className={cell + " rs-tab bg-[var(--surface-alt)] text-[var(--dim)] active:opacity-70"}>取消筛选</button>
                ) : null}
                {tab !== "all" ? (
                  <button type="button" onClick={(e) => { setTab("all"); focusInputIfKeyboard(e); }}
                    className={cell + " rs-tab bg-[var(--surface-alt)] text-[var(--dim)] active:opacity-70"}>查看全部类型</button>
                ) : null}
                <button type="button" onClick={resetAll}
                  className={cell + " rs-tab bg-[var(--surface-alt)] text-[var(--dim)] active:opacity-70"}>重置全部</button>
              </div>
            </div>
          ) : (
            <div id={resultsId} className="mt-1">
              {results.map((it, ri) => {
                const sender = displayName(it.from);
                const recipient = it.to && it.to !== it.from ? displayName(it.to) : "";
                const name = recipient ? `${sender} → ${recipient}` : sender;
                const summary = truncate(cleanText(it.text ?? "") || kindLabel(it.kind));
                return (
                  <button key={it.id} type="button" onClick={() => onPick(it.id)} style={{ animationDelay: `${Math.min(ri, 10) * 40}ms` }}
                    className="rs-row flex min-h-[56px] w-full items-center gap-3 rounded-xl px-1 py-2 text-left active:bg-[var(--surface-alt)]">
                    <span className="flex h-10 w-10 shrink-0 items-center justify-center overflow-hidden rounded-full bg-[var(--surface-alt)]">
                      {renderAvatar(it.from)}
                    </span>
                    <span className="flex min-w-0 flex-1 flex-col">
                      <span className="flex min-w-0 items-baseline gap-2">
                        <span className="min-w-0 flex-1 truncate text-[15px] font-medium text-[var(--text)]">
                          {highlight(name, query)}
                        </span>
                        <span className="shrink-0 text-[12px] text-[var(--faint)]">{humanTime(it.time, now)}</span>
                      </span>
                      <span className="mt-0.5 truncate text-[13px] text-[var(--dim)]">{highlight(summary, query)}</span>
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </section>
      ) : null}
    </div>
  );
}
