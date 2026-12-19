// 独立壳替代原内部 SDK 的 OneScreen：一屏高、内容区填满。
// 改布局时改这里，或直接在 App.tsx 里换成普通 div。
//
// 2026-12-18 兵部增补（原 UI 不变，只增加）：
// - minWidth:0 / boxSizing：flex 子项不再把 390px 窄屏撑出横溢；
// - overscrollBehavior:none：一屏壳不把橡皮筋滚动传给页面外层；
// - prefers-reduced-motion：壳内动画/过渡降到近乎静止（尊重系统设置）；
// - 可选 busy/statusText：加载时 aria-busy + 读屏状态播报，默认不渲染、
//   不改变现有调用方（App.tsx）的任何呈现；
// - 可选 skipToId：键盘跳过导航直达内容区，默认关闭。
import type { CSSProperties, ReactNode } from "react";

// 壳内作用域样式：只挂在 [data-onescreen] 之下，不污染壳外。
// focus-visible 已有 interaction-fixes.css 全局规则，这里不重复定义，
// 只补 reduced-motion 的兜底（各页自己的 reduced-motion 规则优先，
// 这里用近零时长而非 none，保留 animationend/transitionend 事件语义）。
const SHELL_CSS = `
[data-onescreen] .onescreen-sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0}
[data-onescreen] .onescreen-skip{position:absolute;left:12px;top:-64px;z-index:60;display:inline-flex;align-items:center;box-sizing:border-box;min-height:44px;max-width:calc(100% - 24px);overflow-wrap:anywhere;padding:10px 16px;border-radius:12px;background:var(--bg,#fff);color:var(--text,#111);border:1px solid var(--border,#ddd);font-size:14px;transition:top .18s ease}
[data-onescreen] .onescreen-skip:focus-visible{top:12px}
@media (prefers-reduced-motion: reduce){
  [data-onescreen] *,[data-onescreen] *::before,[data-onescreen] *::after{
    animation-duration:.01ms !important;animation-iteration-count:1 !important;
    transition-duration:.01ms !important;scroll-behavior:auto !important}
}
`;

function Fill({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div
      className={className}
      style={{
        flex: 1,
        minHeight: 0,
        // flex 子项默认 min-width:auto，长内容会撑宽整屏；归零防 390px 横溢。
        minWidth: 0,
        display: "flex",
        flexDirection: "column",
      }}
    >
      {children}
    </div>
  );
}

export function OneScreen({
  children,
  className,
  maxWidth,
  busy,
  statusText,
  skipToId,
  skipLabel = "跳到主要内容",
}: {
  children: ReactNode;
  className?: string;
  maxWidth?: string;
  /** 加载中：壳 aria-busy=true；不传则不输出该属性，行为与旧版一致。 */
  busy?: boolean;
  /** 读屏状态播报（如「加载中」「已更新」）；视觉上不显示。 */
  statusText?: string;
  /** 传入内容区元素 id 后渲染键盘可见的跳过链接；不传不渲染。 */
  skipToId?: string;
  skipLabel?: string;
}) {
  const style: CSSProperties = {
    height: "100dvh",
    width: "100%",
    maxWidth: maxWidth || "100%",
    margin: "0 auto",
    display: "flex",
    flexDirection: "column",
    minWidth: 0,
    boxSizing: "border-box",
    // 一屏壳自身不滚动：阻止滚动链把手势传到浏览器外层（下拉刷新/橡皮筋）。
    overscrollBehavior: "none",
  };
  return (
    <div
      className={className}
      style={style}
      data-onescreen=""
      aria-busy={busy === undefined ? undefined : busy}
    >
      <style>{SHELL_CSS}</style>
      {skipToId ? (
        <a className="onescreen-skip" href={`#${skipToId}`}>
          {skipLabel}
        </a>
      ) : null}
      {statusText ? (
        <span className="onescreen-sr-only" role="status" aria-live="polite">
          {statusText}
        </span>
      ) : null}
      {children}
    </div>
  );
}
OneScreen.Fill = Fill;
