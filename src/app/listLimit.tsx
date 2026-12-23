import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "./externals";

// 性能（加速前端24/25）：长列表初始只渲染 initial 件、每次「显示更多」
// +initial、「展开全部」到全部、「收起」回 initial——件数口径不变
// （标题/牌面仍全量），不藏件（剩余件数明标、可展开到全部）；件数回落
// 到 ≤initial 时上限复位，新一批长列表仍从 initial 起。桌面决策页
// initial=20（24 口径不变）；手机桌面共用的顶部决策卡每卡多按钮、
// 一卡近一屏，initial=10（25）；手机 orca 待定卡/工作间/差异/预览/
// 文件 chips 同 10（26），orca 任务卡沿既有首看 5 件改可展开（26）。
export const DESKTOP_LIST_INITIAL = 20;
export const TOP_CARD_INITIAL = 10;
export const ORCA_TASK_INITIAL = 5;
export function useListLimit(total: number, initial: number = DESKTOP_LIST_INITIAL) {
  const [limit, setLimit] = useState(initial);
  useEffect(() => {
    if (total <= initial && limit !== initial) setLimit(initial);
  }, [total, limit, initial]);
  const more = useCallback(() => setLimit((n) => n + initial), [initial]);
  const all = useCallback(() => setLimit(Number.POSITIVE_INFINITY), []);
  const collapse = useCallback(() => setLimit(initial), [initial]);
  return {
    limit,
    initial,
    shown: Math.min(limit, total),
    more,
    all,
    collapse,
    reset: collapse,
  };
}
export function ListMoreFooter({
  label,
  total,
  list,
}: {
  label: string;
  total: number;
  list: ReturnType<typeof useListLimit>;
}) {
  // 焦点管理（加速前端24刑部条件C1）：展开全部/显示更多恰补满/收起后，
  // 被点按钮随条件卸载，焦点会落回 body——动作前置 pending 标记，
  // shown 变化后把焦点移到本段页脚（优先收起按钮，无则计数 span）。
  const countRef = useRef<HTMLSpanElement>(null);
  const collapseRef = useRef<HTMLButtonElement>(null);
  const focusPendingRef = useRef(false);
  useLayoutEffect(() => {
    if (!focusPendingRef.current) return;
    focusPendingRef.current = false;
    // preventScroll：展开全部后页脚沉到长列表末尾，不把阅读位置拽走。
    (collapseRef.current ?? countRef.current)?.focus({ preventScroll: true });
  }, [list.shown]);
  if (total <= list.initial) return null;
  const remaining = total - list.shown;
  const expanded = list.shown > list.initial;
  const btn =
    "flex min-h-[44px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]";
  return (
    <div className="flex flex-wrap items-center gap-2 py-3">
      <span
        ref={countRef}
        tabIndex={-1}
        className="text-sm tabular-nums text-[var(--dim)]"
        role="status"
      >
        已显示 {list.shown} / 共 {total} 件
      </span>
      {remaining > 0 && (
        <>
          <button
            type="button"
            onClick={() => {
              // 恰补满时本按钮卸载，须接焦点；未补满按钮留位焦点不丢。
              if (remaining <= list.initial)
                focusPendingRef.current = true;
              list.more();
            }}
            aria-expanded={expanded}
            aria-label={`${label}显示更多，已显示 ${list.shown} / 共 ${total} 件`}
            className={btn}
          >
            显示更多（再 {Math.min(list.initial, remaining)} 件）
          </button>
          <button
            type="button"
            onClick={() => {
              focusPendingRef.current = true;
              list.all();
            }}
            aria-expanded={expanded}
            aria-label={`${label}展开全部，共 ${total} 件`}
            className={btn}
          >
            展开全部（共 {total} 件）
          </button>
        </>
      )}
      {expanded && (
        <button
          ref={collapseRef}
          type="button"
          onClick={() => {
            focusPendingRef.current = true;
            list.collapse();
          }}
          aria-expanded={true}
          aria-label={`${label}收起，只显示前 ${list.initial} 件`}
          className={btn}
        >
          收起
        </button>
      )}
    </div>
  );
}
