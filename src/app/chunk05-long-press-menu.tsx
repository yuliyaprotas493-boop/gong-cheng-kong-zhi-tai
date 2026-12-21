// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 1367–1715 行。
import { chatTimeLabel, ExpandableText, extractFiles, FileCard, Icon, ICON, MsgActionsContext, msgHashKey, REACTION_BAR, REACTION_MORE } from "./index";
import { createPortal, focusWithUnmountFallback, returnFocusFromCollapse, useContext, useEffect, useMemo, useRef, useState } from "./externals";

const MENU_FOCUSABLE_SELECTOR = 'a[href], button, input:not([type="hidden"]), select, textarea, [contenteditable]:not([contenteditable="false"]), [tabindex]';

function getMenuFocusableElements(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(MENU_FOCUSABLE_SELECTOR)).filter((element) =>
    element.tabIndex >= 0
    && !element.matches(":disabled")
    && !element.closest("[hidden], [inert], [aria-hidden='true']")
    && element.getClientRects().length > 0
    && window.getComputedStyle(element).visibility !== "hidden",
  );
}

export function LongPressMenu({
  text,
  who,
  mine,
  msgKey,
  onClose,
  onFavorite,
  anchor,
}: {
  anchor: { x: number; y: number };
  text: string;
  who: string;
  mine: boolean;
  msgKey: string;
  onClose: () => void;
  onFavorite?: () => void;
}) {
  const { reactions, toggleReaction, onReply } = useContext(MsgActionsContext);
  const [more, setMore] = useState(false);
  const [copied, setCopied] = useState(false);
  const [copyError,setCopyError]=useState(false);
  const [selecting, setSelecting] = useState(false);
  const current = reactions[msgKey] ?? "";
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  // 菜单是 portal 条件渲染，关闭即卸载：焦点在菜单内时掉 body（真渲染13
  // 三档实测）。打开时记下原焦点，卸载时若焦点仍在菜单内（或已掉 body）
  // 还给原处（如输入框）；回复等动作已把焦点移走时不抢。
  const rootRef = useRef<HTMLDivElement>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    prevFocusRef.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    const root = rootRef.current;
    const focusFrame = requestAnimationFrame(() => {
      const first = root ? getMenuFocusableElements(root)[0] : null;
      (first ?? root)?.focus({ preventScroll: true });
    });
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        closeRef.current();
        return;
      }
      if (e.key !== "Tab" || !root) return;
      const focusable = getMenuFocusableElements(root);
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (!first || !last) {
        e.preventDefault();
        root.focus({ preventScroll: true });
      } else if (e.shiftKey && (active === first || active === root || !root.contains(active))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (active === last || active === root || !root.contains(active))) {
        e.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", key);
    return () => {
      cancelAnimationFrame(focusFrame);
      document.removeEventListener("keydown", key);
      const prev = prevFocusRef.current;
      const ae = document.activeElement;
      if (
        root &&
        (ae === document.body || (ae instanceof Node && root.contains(ae)))
      ) {
        if (prev && prev !== document.body && prev.isConnected && !root.contains(prev)) {
          // 原焦点随后同批卸载时走兜底链（真渲染14）。
          focusWithUnmountFallback(prev, [root]);
        } else if (prev && prev !== document.body && !prev.isConnected) {
          // 原焦点已卸载：以菜单为锚还同作用域最近可聚焦/标题/主区。
          focusWithUnmountFallback(root, [root], { anchorGone: true });
        }
      }
    };
  }, []);
  const copy = async (value = text) => {
    setCopyError(false);
    try {
      await navigator.clipboard.writeText(value);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = value;
      document.body.appendChild(ta);
      ta.select();
      let ok=false;try{ok=document.execCommand("copy");}catch{}finally{ta.remove();}
      if(!ok){setCopyError(true);return;}
    }
    setCopied(true);
    setTimeout(onClose, 650);
  };
  const reactBtn = (emoji: string) => (
    <button
      key={emoji}
      type="button"
      aria-label={current === emoji ? `取消反应 ${emoji}` : `反应 ${emoji}`}
      aria-pressed={current === emoji}
      onClick={() => {
        toggleReaction(msgKey, emoji);
        onClose();
      }}
      className={`grp-react-btn grid h-12 w-12 shrink-0 place-items-center rounded-full text-[26px] leading-none ${
        current === emoji ? "bg-[var(--hover)] ring-2 ring-[var(--text)]" : ""
      }`}
    >
      <span aria-hidden="true">{emoji}</span>
    </button>
  );
  const menuRow = (
    label: string,
    icon: string,
    run: () => void,
  ) => (
    <button
      type="button"
      aria-label={label}
      onClick={run}
      className="grp-menu-row flex min-h-[56px] w-full items-center gap-4 px-5 py-3 text-left text-[17px] text-[var(--text)] hover:bg-[var(--surface-alt)]"
    >
      <Icon d={icon} size={22} />
      <span className="flex-1">{label}</span>
    </button>
  );
  return createPortal(
    <div
      ref={rootRef}
      className="wx-message-menu wx5-message-menu fixed inset-0 z-50"
      role="dialog"
      aria-modal="true"
      aria-label={`消息菜单：${who}的话`}
      tabIndex={-1}
      onClick={onClose}
    >
      <div
        className="wx5-message-pop flex flex-col gap-2"
        style={{left: Math.max(8, Math.min(anchor.x - 152, window.innerWidth - 312)), top: selecting ? 12 : Math.max(8, Math.min(anchor.y + 12, window.innerHeight - (more ? 330 : 270)))}}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="obs-item flex max-w-full items-center gap-0.5 overflow-x-auto rounded-full bg-[var(--surface)] px-2 py-1.5 shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
          {REACTION_BAR.map(reactBtn)}
          <button
            type="button"
            aria-label={more ? "收起更多表情" : "更多表情"}
            aria-expanded={more}
            onClick={(e) => {
              if (more) returnFocusFromCollapse(e.currentTarget);
              setMore((v) => !v);
            }}
            className={`grid h-12 w-12 shrink-0 place-items-center rounded-full ${
              more ? "bg-[var(--hover)] text-[var(--text)]" : "text-[var(--dim)]"
            }`}
          >
            <Icon d={ICON.smile} size={26} />
          </button>
        </div>
        {more && (
          <div data-collapse-panel className="obs-item flex max-w-full items-center gap-0.5 overflow-x-auto rounded-full bg-[var(--surface)] px-2 py-1.5 shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
            {REACTION_MORE.map(reactBtn)}
          </div>
        )}
        {selecting && <div
          className={`max-h-[34dvh] w-full overflow-y-auto rounded-[24px] px-4 py-3 text-[16px] leading-[1.55] shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)] ${
            mine
              ? "bg-[var(--bubble-me)] text-white"
              : "bg-[var(--surface)] text-[var(--text)]"
          } ${selecting ? "select-text" : "select-none"}`}
        >
          {selecting ? (
            <p className="whitespace-pre-wrap break-words">{text}</p>
          ) : (
            <p className="line-clamp-6 whitespace-pre-wrap break-words">{text}</p>
          )}
        </div>}
        {selecting ? (
          <div className="obs-item w-full overflow-hidden rounded-[24px] bg-[var(--surface)] shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
            <p className="px-5 pb-1 pt-4 text-[14px] leading-5 text-[var(--dim)]">
              在上面的文字上长按，选好要复制的那段。
            </p>
            {menuRow("复制选中文字", ICON.copy, ()=>{const selected=window.getSelection()?.toString();if(selected)void copy(selected);else setCopyError(true);})}
            {menuRow("复制全部", ICON.copy, ()=>void copy())}
            {menuRow("完成", ICON.check, onClose)}
          </div>
        ) : (
          <div className="obs-item wx5-menu-actions w-full overflow-hidden rounded-[24px] bg-[var(--surface)] py-1.5 shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
            {onReply &&
              menuRow("回复", ICON.reply, () => {
                onReply(who, text);
                onClose();
              })}
            {menuRow(copied ? "已复制" : "复制", ICON.copy, ()=>void copy())}
            {menuRow("选择文本", ICON.list, () => setSelecting(true))}
            {onFavorite &&
              menuRow("收藏为模板", ICON.template, () => {
                onFavorite();
                onClose();
              })}
          </div>
        )}
        {copyError && <p role="alert" className="wx5-copy-error">复制未完成，请选择文字后重试。</p>}
      </div>
    </div>, document.body
  );
}

// The bubble itself: text (long ones fold) plus any file cards lifted
// out of it, all aligned to the sender's side. Long-press (or right
// click) opens the reaction + reply/copy/select menu; a chosen
// reaction stays pinned to the bubble's lower corner, tap to cancel.
export function ChatBubble({
  text,
  mine,
  streamOnMount = false,
  msgKey,
  who = "",
  onFavorite,
}: {
  text: string;
  mine: boolean;
  streamOnMount?: boolean;
  msgKey?: string;
  who?: string;
  onFavorite?: () => void;
}) {
  const { rest, files } = useMemo(() => extractFiles(text), [text]);
  const { reactions, toggleReaction } = useContext(MsgActionsContext);
  const [menuOpen, setMenuOpen] = useState(false);
  const [pressing, setPressing] = useState(false);
  const [menuAnchor, setMenuAnchor] = useState({x: 160, y: 200});
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const startXY = useRef<{ x: number; y: number } | null>(null);
  const openedAt = useRef(0);
  const key = msgKey ?? msgHashKey(who, text);
  // 长篇 AI 汇报走 GPT 式自然正文（全宽、无窄白卡）；短消息保留气泡。
  const prose = !mine && rest.length > 360;
  const reaction = reactions[key] ?? "";
  const clearTimer = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    setPressing(false);
  };
  useEffect(() => () => { if (timer.current) clearTimeout(timer.current); }, []);
  const openMenu = () => {
    setPressing(false);
    try { navigator.vibrate?.(10); } catch { /* 无震动硬件时静默 */ }
    setMenuAnchor(startXY.current ?? {x: window.innerWidth / 2, y: window.innerHeight / 3});
    openedAt.current = Date.now();
    setMenuOpen(true);
  };
  return (
    <div className={`flex w-full min-w-0 flex-col gap-1.5 ${mine ? "items-end" : "items-start"}`}>
      {rest && (
        <div className="relative max-w-full">
          <div
            className={`chat-bubble grp-bubble ${pressing ? "grp-pressing" : ""} ${menuOpen ? "grp-menu-open" : ""} ${prose ? "chat-prose" : mine ? "chat-bubble-me" : "chat-bubble-other"} max-w-full rounded-[20px] px-4 py-3 text-left ${prose ? "select-text" : "select-none [-webkit-touch-callout:none]"} ${
              mine
                ? "bg-[var(--bubble-me)] text-[var(--on-bubble-me)]"
                : "bg-[var(--bubble-other)] text-[var(--text)]"
            } ${reaction ? "mb-3" : ""}`}
            onPointerDown={(e) => {
              if (e.button !== 0 || (e.target as HTMLElement).closest("button,a,input,textarea")) return;
              startXY.current = { x: e.clientX, y: e.clientY };
              clearTimer();
              setPressing(true);
              timer.current = setTimeout(openMenu, 450);
            }}
            onPointerMove={(e) => {
              const s = startXY.current;
              if (s && Math.hypot(e.clientX - s.x, e.clientY - s.y) > 10) clearTimer();
            }}
            onPointerUp={clearTimer}
            onPointerCancel={clearTimer}
            onPointerLeave={clearTimer}
            onContextMenu={(e) => {
              e.preventDefault();
              startXY.current = {x:e.clientX,y:e.clientY};
              clearTimer();
              openMenu();
            }}
            onClickCapture={(e) => {
              // The click that ends a long-press must not also expand
              // the folded text underneath the menu.
              if (Date.now() - openedAt.current < 600) {
                e.preventDefault();
                e.stopPropagation();
              }
            }}
          >
            <ExpandableText
              text={rest}
              limit={prose ? 1600 : 360}
              tone={mine ? "me" : "other"}
              streamOnMount={streamOnMount}
            />
          </div>
          {reaction && (
            <button
              type="button"
              aria-label={`取消反应 ${reaction}`}
              onClick={() => toggleReaction(key, reaction)}
              className={`grp-reaction-pin absolute -bottom-3 grid h-8 min-w-8 place-items-center rounded-full border border-[var(--border)] bg-[var(--surface)] px-1.5 text-[15px] leading-none shadow-[0_4px_14px_rgba(0,0,0,0.14)] ${
                mine ? "right-2" : "left-2"
              }`}
            >
              <span aria-hidden="true">{reaction}</span>
            </button>
          )}
        </div>
      )}
      {files.map((f) => (
        <FileCard key={f.name} file={f} />
      ))}
      {menuOpen && (
        <LongPressMenu
          anchor={menuAnchor}
          text={text}
          who={who || (mine ? "我" : "对方")}
          mine={mine}
          msgKey={key}
          onClose={() => setMenuOpen(false)}
          onFavorite={onFavorite}
        />
      )}
    </div>
  );
}

export function ChatTimeDivider({ value }: { value: string }) {
  const label = chatTimeLabel(value);
  if (!label) return null;
  return (
    <p aria-hidden="true" className="py-3 text-center text-[12px] leading-4 tabular-nums text-[var(--chat-meta)]">
      {label}
    </p>
  );
}

export function CapBar({ shown, total, label }: { shown: number; total: number; label: string }) {
  const pct = total > 0 ? Math.min(100, Math.round((shown / total) * 100)) : 0;
  return (
    <div className="flex items-center gap-2.5">
      <span className="text-[22px] font-semibold leading-none tabular-nums text-[var(--text)]">
        {shown}
      </span>
      <span className="text-sm text-[var(--faint)]">/ {total} {label}</span>
      <span
        className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"
        role="img"
        aria-label={`已显示 ${shown}，共 ${total} ${label}`}
      >
        <span className="bar-fill block h-full bg-[var(--accent)]" style={{ width: `${pct}%` }} />
      </span>
    </div>
  );
}

export function Plaque({ value, label, danger }: { value: string; label: string; danger?: boolean }) {
  return (
    <div className="rounded-[18px] border border-[var(--border)] bg-[var(--surface)] px-4 py-3.5">
      <p
        className="plaque-num font-bold leading-none tabular-nums"
        style={{ color: danger ? "var(--red)" : "var(--text)" }}
      >
        {value}
      </p>
      <p className="mt-1.5 text-[13px] text-[var(--dim)]">{label}</p>
    </div>
  );
}
