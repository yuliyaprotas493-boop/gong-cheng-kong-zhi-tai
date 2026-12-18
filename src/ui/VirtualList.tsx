// 长列表虚拟化（2026-12-15 GitHub 选型落地）。
// 用 TanStack/virtual 的 React 包 @tanstack/react-virtual（MIT，活跃维护，
// 与已在用的 @tanstack/react-query 同族）：只渲染屏幕里看得见的行，
// 记录/任务/清单再长也不卡。无样式，行长什么样由调用方决定，不改审美。
// 架构规矩：src/ui 是纯呈现层，不许 import App/api（scripts/check-arch.mjs 守）。
//
// 2026-12-18 兵部增补（原 UI/数据口径不变，只增加）：
// - 键盘：容器可聚焦，↑/↓ 逐行、PgUp/PgDn 整页、Home/End 首尾滚动；
//   焦点在行内输入框/文本域时不劫持按键；
// - aria：每行 aria-posinset/aria-setsize（虚拟化后读屏仍知「第几项/共几项」），
//   加载 aria-busy，空/加载有 role=status 文案；
// - 空状态与加载状态反馈（此前空列表只剩一个空白框）；
// - prefers-reduced-motion 时键盘滚动改为瞬时、骨架屏不闪烁；
// - 滚动性能：translate3d 走合成层、scrollbar-gutter 防布局抖动、
//   touch-action:pan-y 防横向手势抢滚动、列表变短时钳制 scrollTop 防白屏。
import {
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { useVirtualizer } from "@tanstack/react-virtual";

function usePrefersReducedMotion(): boolean {
  const [reduced, setReduced] = useState<boolean>(
    () =>
      typeof window !== "undefined" &&
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches,
  );
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => setReduced(e.matches);
    setReduced(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);
  return reduced;
}

export function VirtualList<T>({
  items,
  estimateSize = 56,
  height = 420,
  getKey,
  renderItem,
  ariaLabel,
  overscan = 6,
  loading = false,
  loadingText = "加载中…",
  emptyText = "暂无内容",
}: {
  items: T[];
  estimateSize?: number;
  height?: number;
  getKey: (item: T, index: number) => string;
  renderItem: (item: T, index: number) => ReactNode;
  ariaLabel: string;
  /** 视口外预渲染行数；快速滚动白屏多可调大，行很重可调小。默认与旧版一致。 */
  overscan?: number;
  /** 加载中：aria-busy + 骨架行 + 状态播报；已有数据时保留旧行不闪空。 */
  loading?: boolean;
  loadingText?: string;
  /** items 为空且不在加载时显示的空状态文案。 */
  emptyText?: string;
}) {
  const parentRef = useRef<HTMLDivElement>(null);
  const reducedMotion = usePrefersReducedMotion();
  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => estimateSize,
    overscan,
    // 列表变短的瞬间 index 可能越界，守卫避免 getKey 拿到 undefined 抛错。
    getItemKey: (index) =>
      index < items.length ? getKey(items[index], index) : `__out-of-range-${index}`,
  });

  // 数据变短（筛选/删除）后把滚动位置钳回可达范围，避免停在空白区。
  useEffect(() => {
    const el = parentRef.current;
    if (!el) return;
    const max = Math.max(0, el.scrollHeight - el.clientHeight);
    if (el.scrollTop > max) el.scrollTop = max;
  }, [items.length]);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const el = parentRef.current;
    if (!el) return;
    // 行内有输入控件时按键归控件（Home/End 移光标、↑/↓ 选值），不劫持。
    const target = e.target as HTMLElement;
    if (target.closest("input, textarea, select, [contenteditable='true']")) return;
    const page = Math.max(estimateSize, el.clientHeight - estimateSize);
    let top: number | null = null;
    switch (e.key) {
      case "ArrowDown":
        top = el.scrollTop + estimateSize;
        break;
      case "ArrowUp":
        top = el.scrollTop - estimateSize;
        break;
      case "PageDown":
        top = el.scrollTop + page;
        break;
      case "PageUp":
        top = el.scrollTop - page;
        break;
      case "Home":
        top = 0;
        break;
      case "End":
        top = el.scrollHeight;
        break;
      default:
        return;
    }
    e.preventDefault();
    // 长距离（Home/End 跨多页）平滑滚动会滑很久且中途行全是空白，直接瞬时到位；
    // 近距离（逐行/整页）才平滑。reduced-motion 一律瞬时。
    const far = Math.abs(top - el.scrollTop) > page * 2;
    el.scrollTo({ top, behavior: reducedMotion || far ? "auto" : "smooth" });
  };

  const boxHeight = Math.min(
    height,
    Math.max(estimateSize, items.length * estimateSize),
  );
  const showEmpty = !loading && items.length === 0;
  const showSkeleton = loading && items.length === 0;
  const skeletonRows = Math.max(1, Math.min(6, Math.floor(boxHeight / estimateSize)));

  return (
    <div
      ref={parentRef}
      role="list"
      aria-label={ariaLabel}
      aria-busy={loading || undefined}
      tabIndex={0}
      onKeyDown={onKeyDown}
      className="overflow-y-auto overscroll-contain rounded-2xl border border-[var(--border)] bg-white/60 focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-[var(--accent)]"
      style={{
        height: boxHeight,
        // 滚动条出现/消失不挤压行宽；纵向手势独占，避免横滑抢滚动。
        scrollbarGutter: "stable",
        touchAction: "pan-y",
        WebkitOverflowScrolling: "touch",
      }}
    >
      {showEmpty ? (
        <p
          role="status"
          className="flex h-full items-center justify-center px-4 text-center text-[14px] text-[var(--dim)]"
        >
          {emptyText}
        </p>
      ) : showSkeleton ? (
        <div role="status" aria-label={loadingText} className="px-4 py-2">
          <span className="sr-only">{loadingText}</span>
          {Array.from({ length: skeletonRows }, (_, i) => (
            <div
              key={i}
              aria-hidden="true"
              className={`my-2 rounded-lg bg-[var(--border)]/50 ${
                reducedMotion ? "" : "animate-pulse"
              }`}
              style={{ height: Math.max(20, estimateSize - 16) }}
            />
          ))}
        </div>
      ) : (
        <div className="relative w-full" style={{ height: virtualizer.getTotalSize() }}>
          {virtualizer.getVirtualItems().map((row) => (
            <div
              key={row.key}
              role="listitem"
              aria-posinset={row.index + 1}
              aria-setsize={items.length}
              data-index={row.index}
              ref={virtualizer.measureElement}
              className="absolute left-0 top-0 w-full"
              style={{ transform: `translate3d(0, ${row.start}px, 0)` }}
            >
              {renderItem(items[row.index], row.index)}
            </div>
          ))}
        </div>
      )}
      {loading && items.length > 0 ? (
        <span role="status" aria-live="polite" className="sr-only">
          {loadingText}
        </span>
      ) : null}
    </div>
  );
}
