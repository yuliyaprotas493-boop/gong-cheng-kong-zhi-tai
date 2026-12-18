// 手机底部抽屉（2026-12-15 GitHub 选型落地）。
// 机制借 emilkowalski/vaul（MIT，拖拽关闭/速度判定/吸附感），
// 但该仓作者已声明停维护，故不装依赖、按机制自研零依赖版：
// 只拖手柄/标题区（内容区正常滚动不打架）、松手按距离+速度决定关不关、
// Esc/点遮罩关闭、尊重 prefers-reduced-motion、底部留安全区。
// 架构规矩：src/ui 是纯呈现层，不许 import App/api（scripts/check-arch.mjs 守）。
import { useEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

const FOCUSABLE_SELECTOR = 'a[href],area[href],input:not([type="hidden"]),select,textarea,button,iframe,object,embed,summary,[contenteditable]:not([contenteditable="false"]),[tabindex]';

function getFocusableElements(panel: HTMLElement) {
  return Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter((element) =>
    element.tabIndex >= 0
    && !element.matches(":disabled")
    && !element.closest("[hidden], [inert], [aria-hidden='true']")
    && element.getClientRects().length > 0
    && window.getComputedStyle(element).visibility !== "hidden",
  );
}

export function BottomSheet({ open, title, onClose, children }: {
  open: boolean; title: string; onClose: () => void; children: ReactNode;
}) {
  const [dragY, setDragY] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [closing, setClosing] = useState(false);
  const [entered, setEntered] = useState(false);
  const closeTimer = useRef<number | null>(null);
  const start = useRef<{ y: number; t: number } | null>(null);
  const closeRef=useRef(onClose);closeRef.current=onClose;
  const panelRef=useRef<HTMLDivElement|null>(null);
  const reduced = typeof window !== "undefined"
    && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

  useEffect(() => {
    if (!open) return;
    setDragY(0);setDragging(false);setClosing(false);setEntered(false);start.current=null;
    const enterFrame=requestAnimationFrame(()=>requestAnimationFrame(()=>setEntered(true)));
    if(window.matchMedia?.("(prefers-reduced-motion: reduce)").matches)setEntered(true);
    const previous=document.activeElement as HTMLElement|null;
    const onKey = (e: KeyboardEvent) => {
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
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      cancelAnimationFrame(frame);cancelAnimationFrame(enterFrame);
      document.removeEventListener("keydown", onKey);
      if(previous?.isConnected)previous.focus({preventScroll:true});
      document.body.style.overflow = prev;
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
      <button type="button" aria-label="关闭" onClick={requestClose}
        className="absolute inset-0 h-full w-full bg-black/35"
        style={{ opacity: closing ? 0 : Math.max(0.35, 1 - dragY / 320), transition: reduced ? "none" : "opacity 190ms ease" }} />
      <div ref={panelRef} tabIndex={-1} className="absolute inset-x-0 bottom-0 mx-auto flex max-h-[86dvh] w-full max-w-[640px] flex-col rounded-t-[22px] bg-[var(--surface)] shadow-[0_-8px_36px_rgba(60,45,25,0.22)]"
        style={{
          transform: closing ? "translateY(105%)" : entered ? `translateY(${dragY}px)` : "translateY(105%)",
          transition: dragging || reduced ? "none" : "transform 280ms cubic-bezier(0.32,0.72,0,1)",
          paddingBottom: "env(safe-area-inset-bottom)",
        }}>
        <div className="shrink-0 cursor-grab touch-none px-5 pb-1 pt-2 active:cursor-grabbing"
          onPointerDown={(e) => {
            if (e.button !== undefined && e.button !== 0) return;
            if ((e.target as HTMLElement).closest("button")) return;
            start.current = { y: e.clientY, t: performance.now() };
            setDragging(true);
            (e.target as HTMLElement).setPointerCapture?.(e.pointerId);
          }}
          onPointerMove={(e) => {
            if (!start.current) return;
            const dy=e.clientY-start.current.y; setDragY(dy>=0?dy:Math.max(-24,dy/3));
          }}
          onPointerUp={(e) => {
            if (!start.current) return;
            settle(Math.max(0, e.clientY - start.current.y), performance.now() - start.current.t);
          }}
          onPointerCancel={() => settle(0, 1)}>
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
