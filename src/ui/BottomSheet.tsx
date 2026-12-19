// 手机底部抽屉（2026-12-15 GitHub 选型落地）。
// 机制借 emilkowalski/vaul（MIT，拖拽关闭/速度判定/吸附感），
// 但该仓作者已声明停维护，故不装依赖、按机制自研零依赖版：
// 只拖手柄/标题区（内容区正常滚动不打架）、松手按距离+速度决定关不关、
// Esc/点遮罩关闭、尊重 prefers-reduced-motion、底部留安全区。
// 架构规矩：src/ui 是纯呈现层，不许 import App/api（scripts/check-arch.mjs 守）。
import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

const FOCUSABLE_SELECTOR = 'a[href],area[href],input:not([type="hidden"]),select,textarea,button,iframe,object,embed,summary,[contenteditable]:not([contenteditable="false"]),[tabindex]';

// 滚动锁引用计数（2026-12-19 刑部 F5 返工）：多只抽屉同开时只有首个打开者
// 保存原 overflow/padding 并加锁，最后一个关闭者才恢复——任意关闭顺序
// （含外层先关）都不会把页面永久锁死。padding 补偿叠加在原值之上，不覆盖。
let scrollLockCount = 0;
let savedScrollLock: { bodyOverflow: string; htmlOverflow: string; bodyPaddingRight: string } | null = null;

function acquireScrollLock() {
  if (scrollLockCount === 0) {
    savedScrollLock = {
      bodyOverflow: document.body.style.overflow,
      htmlOverflow: document.documentElement.style.overflow,
      bodyPaddingRight: document.body.style.paddingRight,
    };
    // body 与 html 一起锁（只锁 body 时部分移动浏览器仍能滚背景）；
    // 按滚动条宽度在原 paddingRight 之上补，避免锁定时页面横向跳动。
    const scrollbar = window.innerWidth - document.documentElement.clientWidth;
    if (scrollbar > 0) {
      const originalPadding = parseFloat(window.getComputedStyle(document.body).paddingRight) || 0;
      document.body.style.paddingRight = `${originalPadding + scrollbar}px`;
    }
    document.body.style.overflow = "hidden";
    document.documentElement.style.overflow = "hidden";
  }
  scrollLockCount += 1;
}

function releaseScrollLock() {
  if (scrollLockCount === 0) return;
  scrollLockCount -= 1;
  if (scrollLockCount > 0 || !savedScrollLock) return;
  document.body.style.overflow = savedScrollLock.bodyOverflow;
  document.documentElement.style.overflow = savedScrollLock.htmlOverflow;
  document.body.style.paddingRight = savedScrollLock.bodyPaddingRight;
  savedScrollLock = null;
}

// 叠层栈（加速前端5返工A，GLM 编码+人工集成）：所有 BottomSheet 实例共享，
// 打开入栈唯一 token、清理出栈，后入栈者为顶层。只有栈顶处理 Esc/Tab，
// 非栈顶直接让行——一次 Esc 只关顶层（焦点经 restoreSheetFocus 落剩余模态内），
// 顶层出栈后下层升为栈顶，再 Esc 才关下层回原触发器；Tab 陷阱同理不打架。
const sheetStack: symbol[] = [];

function getFocusableElements(panel: HTMLElement) {
  return Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter((element) =>
    element.tabIndex >= 0
    && !element.matches(":disabled")
    && !element.closest("[hidden], [inert], [aria-hidden='true']")
    && element.getClientRects().length > 0
    && window.getComputedStyle(element).visibility !== "hidden",
  );
}

// 回焦兜底（加速前端5-A，GLM 编码+人工补强）：关闭（含 Esc 经 effect 清理）时
// 先回触发器；触发器已卸载/禁用/隐藏或打开时本就无触发器（焦点在 body）时，
// 依次落最近存活祖先容器内的标题/第一个可聚焦元素、文档序最近可聚焦元素、
// main 标题、body 第一个可聚焦元素，不裸落 body。每步聚焦后验 activeElement，
// focus() 静默失败（禁用/隐藏）自动试下一个。还有其他模态对话框时只落其内，
// 不把焦点抢到模态外。页面上实在无任何可聚焦元素时才留 body（无处可落）。
function restoreSheetFocus(previous: HTMLElement | null, ancestors: HTMLElement[], panel: HTMLElement | null): void {
  const inPanel = (el: HTMLElement): boolean => panel !== null && (el === panel || panel.contains(el));
  const tryFocus = (el: HTMLElement): boolean => {
    if (!el.isConnected || inPanel(el)) return false;
    el.focus({ preventScroll: true });
    return document.activeElement === el;
  };
  const headingIn = (root: HTMLElement): HTMLElement | null => {
    const heading = Array.from(root.querySelectorAll<HTMLElement>("h1,h2,h3,h4,h5,h6,[role='heading']"))
      .find((el) => !inPanel(el) && !el.closest("[hidden], [inert], [aria-hidden='true']")
        && el.getClientRects().length > 0 && window.getComputedStyle(el).visibility !== "hidden");
    if (heading && !heading.hasAttribute("tabindex")) heading.tabIndex = -1;
    return heading ?? null;
  };
  const focusableIn = (root: HTMLElement) =>
    getFocusableElements(root).filter((el) => el !== previous && !inPanel(el));
  // 其他模态还在（叠层抽屉关掉一层）：候选只限最后一个其他对话框内。
  const ownDialog = panel?.closest("[role='dialog']");
  const others = Array.from(document.querySelectorAll<HTMLElement>("[role='dialog'][aria-modal='true']"))
    .filter((el) => el !== ownDialog && el.isConnected);
  const scope = others[others.length - 1];
  if (scope) {
    if (previous && scope.contains(previous) && tryFocus(previous)) return;
    const heading = headingIn(scope);
    if (heading && tryFocus(heading)) return;
    const [first] = focusableIn(scope);
    if (first && tryFocus(first)) return;
    const scopePanel = scope.querySelector<HTMLElement>("[tabindex='-1']");
    if (scopePanel) tryFocus(scopePanel);
    return;
  }
  const candidates: HTMLElement[] = [];
  const push = (el: HTMLElement | null | undefined) => {
    if (el && !candidates.includes(el)) candidates.push(el);
  };
  if (previous && previous !== document.body) push(previous);
  // 祖先链由近到远逐级试：近处容器有同级按钮先落它，容器已空才升到上层标题。
  let nearestSurviving: HTMLElement | null = null;
  for (const ancestor of ancestors) {
    if (!ancestor.isConnected) continue;
    nearestSurviving ??= ancestor;
    push(headingIn(ancestor));
    push(focusableIn(ancestor)[0]);
    if (candidates.length > (previous && previous !== document.body ? 1 : 0)) break;
  }
  // 存活容器内无处可落：文档序里容器之后最近、再之前最近的可聚焦元素。
  if (nearestSurviving && document.body) {
    const all = focusableIn(document.body);
    push(all.find((el) => nearestSurviving!.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING));
    push([...all].reverse().find((el) => nearestSurviving!.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_PRECEDING));
  }
  const main = document.querySelector<HTMLElement>("main, [role='main']");
  if (main) { push(headingIn(main)); push(focusableIn(main)[0]); }
  if (document.body) push(focusableIn(document.body)[0]);
  for (const el of candidates) if (tryFocus(el)) return;
}

export function BottomSheet({ open, title, onClose, children }: {
  open: boolean; title: string; onClose: () => void; children: ReactNode;
}) {
  const [dragY, setDragY] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [closing, setClosing] = useState(false);
  const [entered, setEntered] = useState(false);
  const closeTimer = useRef<number | null>(null);
  const start = useRef<{ y: number; t: number; id: number } | null>(null);
  const closeRef=useRef(onClose);closeRef.current=onClose;
  const panelRef=useRef<HTMLDivElement|null>(null);
  // reduced-motion 跟随系统设置实时变化（开着抽屉改设置也生效），不只读首次渲染。
  const [reduced, setReduced] = useState(() => typeof window !== "undefined"
    && !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches);
  useEffect(() => {
    const mq = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!mq) return;
    const onChange = (e: MediaQueryListEvent) => setReduced(e.matches);
    setReduced(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  useEffect(() => {
    if (!open) return;
    // 上一轮关闭动画的定时器若还在，重新打开时必须作废，否则会误关新抽屉。
    if (closeTimer.current) { window.clearTimeout(closeTimer.current); closeTimer.current = null; }
    setDragY(0);setDragging(false);setClosing(false);setEntered(false);start.current=null;
    const enterFrame=requestAnimationFrame(()=>requestAnimationFrame(()=>setEntered(true)));
    if(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches)setEntered(true);
    const previous=document.activeElement as HTMLElement|null;
    // 打开时记下触发器祖先链与面板节点：关闭清理时面板 ref 可能已被 React 摘掉，
    // 触发器也可能已随刷新卸载，靠这份快照找最近存活容器兜底（见 restoreSheetFocus）。
    const ancestors:HTMLElement[]=[];
    for(let el=previous?.parentElement;el&&el!==document.body&&el!==document.documentElement;el=el.parentElement)ancestors.push(el);
    const panelAtOpen=panelRef.current;
    const sheetToken=Symbol("sheet");
    sheetStack.push(sheetToken);
    const onKey = (e: KeyboardEvent) => {
      // 非栈顶让行：Esc/Tab 只由顶层处理，一次 Esc 不双关叠层。
      if (sheetStack[sheetStack.length - 1] !== sheetToken) return;
      if (e.key === "Escape") {
        e.preventDefault();
        closeRef.current();
        return;
      }
      if (e.key !== "Tab") return;
      const panel = panelRef.current;
      if (!panel) return;
      const focusable = getFocusableElements(panel);
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (!first || !last) {
        e.preventDefault();
        panel.focus();
      } else if (e.shiftKey && (active === first || active === panel || !panel.contains(active))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (active === last || active === panel || !panel.contains(active))) {
        e.preventDefault();
        first.focus();
      }
    };
    const frame=requestAnimationFrame(()=>panelRef.current?.focus());
    document.addEventListener("keydown", onKey);
    acquireScrollLock();
    return () => {
      cancelAnimationFrame(frame);cancelAnimationFrame(enterFrame);
      document.removeEventListener("keydown", onKey);
      const stackIndex=sheetStack.indexOf(sheetToken);
      if (stackIndex > -1) sheetStack.splice(stackIndex, 1);
      // Esc 与点遮罩/关闭钮/拖拽关闭都经此处回焦（Esc 调 onClose 后 open 变 false 触发清理）。
      restoreSheetFocus(previous,ancestors,panelAtOpen);
      releaseScrollLock();
      // 关闭同批刷新若随后卸载刚聚焦的元素，焦点会掉回 body；下一帧只在掉 body
      // （或焦点节点已断开）时补落兜底，不抢用户/新弹层已移走的焦点。
      requestAnimationFrame(()=>{
        const active=document.activeElement as HTMLElement|null;
        if(!active||active===document.body||!active.isConnected)restoreSheetFocus(previous,ancestors,panelAtOpen);
      });
    };
  }, [open]);

  const requestClose = () => {
    if (closing) return;
    try { navigator.vibrate?.(10); } catch { /* 无震动硬件时静默 */ }
    if (reduced) { onClose(); return; }
    setClosing(true); setDragging(false); start.current = null;
    closeTimer.current = window.setTimeout(() => {
      onClose();
      // 父级若条件拦截关闭（如保存中），抽屉弹回而非卡在屏外
      closeTimer.current = window.setTimeout(() => { setClosing(false); setDragY(0); }, 80);
    }, 190);
  };
  useEffect(() => () => { if (closeTimer.current) window.clearTimeout(closeTimer.current); }, []);
  if (!open) return null;
  // 传送到 body：面板祖先有 transform 时 fixed 会被顶出屏幕（真测发现）。
  const settle = (dy: number, dt: number) => {
    const velocity = dt > 0 ? dy / dt : 0; // px/ms，向下为正
    if (dy > 120 || velocity > 0.5) { requestClose(); return; }
    setDragY(0); setDragging(false); start.current = null;
  };
  return createPortal(
    <div className="fixed inset-0 z-50 micro-sheet-viewport" role="dialog" aria-modal="true" aria-label={title}>
      {/* 遮罩是纯指针层：div 不可聚焦、aria-hidden 读屏不报（面板内已有「关闭」按钮），
          点按仍关闭；不用 button，避免 aria-hidden 内含可聚焦元素的反模式（刑部 F3） */}
      <div aria-hidden="true" onClick={requestClose}
        className="absolute inset-0 h-full w-full bg-black/35"
        style={{ opacity: closing ? 0 : Math.max(0.35, 1 - dragY / 320), transition: reduced ? "none" : "opacity 190ms ease" }} />
      <div ref={panelRef} tabIndex={-1} className="absolute inset-x-0 bottom-0 mx-auto flex max-h-[86dvh] w-full max-w-[640px] flex-col rounded-t-[22px] bg-[var(--surface)] shadow-[0_-8px_36px_rgba(60,45,25,0.22)] outline-none"
        style={{
          transform: closing ? "translateY(105%)" : entered ? `translateY(${dragY}px)` : "translateY(105%)",
          transition: dragging || reduced ? "none" : "transform 280ms cubic-bezier(0.32,0.72,0,1)",
          paddingBottom: "env(safe-area-inset-bottom)",
        }}>
        <div className="shrink-0 cursor-grab touch-none px-5 pb-1 pt-2 active:cursor-grabbing"
          onPointerDown={(e) => {
            if (e.button !== undefined && e.button !== 0) return;
            if (start.current) return; // 已有一根手指在拖，第二根不抢
            if ((e.target as HTMLElement).closest("button")) return;
            start.current = { y: e.clientY, t: performance.now(), id: e.pointerId };
            setDragging(true);
            (e.currentTarget as HTMLElement).setPointerCapture?.(e.pointerId);
          }}
          onPointerMove={(e) => {
            if (!start.current || e.pointerId !== start.current.id) return;
            const dy=e.clientY-start.current.y; setDragY(dy>=0?dy:Math.max(-24,dy/3));
          }}
          onPointerUp={(e) => {
            if (!start.current || e.pointerId !== start.current.id) return;
            settle(Math.max(0, e.clientY - start.current.y), performance.now() - start.current.t);
          }}
          onPointerCancel={(e) => {
            if (!start.current || e.pointerId !== start.current.id) return;
            // 系统打断手势（来电/切后台）时按已拖距离判定，不一律弹回。
            settle(Math.max(0, dragY), performance.now() - start.current.t);
          }}>
          <div className="mx-auto h-1.5 w-11 rounded-full" aria-hidden style={{background:dragY>120?"var(--accent)":"var(--border)",transform:dragY>120?"scaleX(1.35)":"none",transition:reduced?"none":"background 150ms,transform 150ms"}} />
          <div className="flex items-center gap-2 pt-2">
            <p className="min-w-0 flex-1 truncate text-[17px] font-bold text-[var(--text)]">{title}</p>
            <button type="button" onClick={requestClose} aria-label="关闭抽屉"
              className="flex min-h-[48px] min-w-[48px] items-center justify-center rounded-full text-[15px] font-semibold text-[var(--accent)] active:bg-[var(--accent-soft)]">
              关闭
            </button>
          </div>

        </div>
        <div className="min-h-0 overflow-y-auto overscroll-contain px-5 pb-5">{children}</div>
      </div>
    </div>,
    document.body,
  );
}
