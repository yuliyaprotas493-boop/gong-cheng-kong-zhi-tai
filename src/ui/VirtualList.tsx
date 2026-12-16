// 长列表虚拟化（2026-12-15 GitHub 选型落地）。
// 用 TanStack/virtual 的 React 包 @tanstack/react-virtual（MIT，活跃维护，
// 与已在用的 @tanstack/react-query 同族）：只渲染屏幕里看得见的行，
// 记录/任务/清单再长也不卡。无样式，行长什么样由调用方决定，不改审美。
// 架构规矩：src/ui 是纯呈现层，不许 import App/api（scripts/check-arch.mjs 守）。
import { useRef, type ReactNode } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";

export function VirtualList<T>({ items, estimateSize = 56, height = 420, getKey, renderItem, ariaLabel }: {
  items: T[];
  estimateSize?: number;
  height?: number;
  getKey: (item: T, index: number) => string;
  renderItem: (item: T, index: number) => ReactNode;
  ariaLabel: string;
}) {
  const parentRef = useRef<HTMLDivElement>(null);
  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => estimateSize,
    overscan: 6,
    getItemKey: (index) => getKey(items[index], index),
  });
  return (
    <div ref={parentRef} role="list" aria-label={ariaLabel}
      className="overflow-y-auto overscroll-contain rounded-2xl border border-[var(--border)] bg-white/60"
      style={{ height: Math.min(height, Math.max(estimateSize, items.length * estimateSize)) }}>
      <div className="relative w-full" style={{ height: virtualizer.getTotalSize() }}>
        {virtualizer.getVirtualItems().map((row) => (
          <div key={row.key} role="listitem" data-index={row.index}
            ref={virtualizer.measureElement}
            className="absolute left-0 top-0 w-full"
            style={{ transform: `translateY(${row.start}px)` }}>
            {renderItem(items[row.index], row.index)}
          </div>
        ))}
      </div>
    </div>
  );
}
