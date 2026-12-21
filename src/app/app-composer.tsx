// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
import { useLayoutEffect } from "react";
import { Avatar, FIELDS, fnLabel, Icon, ICON } from "./index";
import { returnFocusIfInside } from "./externals";

function resizeComposer(el: HTMLTextAreaElement) {
  if (!el.getClientRects().length) return;
  el.style.height = "auto";
  if (el.value) el.style.height = `${Math.min(132, el.scrollHeight)}px`;
}

export function AppComposerBar({ s: __bag }: { s: any }) {
  // 草稿不只由输入事件改变：发送失败、快捷指令及切回说话都会恢复或替换文本。
  // 每次草稿/显示状态变化后重新测量，且宽度变化时重算换行；隐藏时不测量。
  useLayoutEffect(() => {
    const el: HTMLTextAreaElement | null = __bag.composerRef.current;
    if (el) resizeComposer(el);
  }, [__bag.composer, __bag.composerMode, __bag.view.kind, __bag.mobileOpen, Boolean(__bag.snap)]);

  useLayoutEffect(() => {
    const el: HTMLTextAreaElement | null = __bag.composerRef.current;
    if (!el) return;
    const resize = () => resizeComposer(el);
    let width = el.getBoundingClientRect().width;
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => {
      const nextWidth = el.getBoundingClientRect().width;
      if (nextWidth !== width) { width = nextWidth; resize(); }
    });
    observer?.observe(el);
    window.addEventListener("resize", resize);
    return () => { observer?.disconnect(); window.removeEventListener("resize", resize); };
  }, [__bag.composerMode, __bag.view.kind, __bag.mobileOpen, Boolean(__bag.snap)]);

  // The quick-action and @-mention panels share the same anchor and vertical
  // slot. Treat them as exclusive popovers in both send and search modes.
  useLayoutEffect(() => {
    if (__bag.quickOpen && __bag.atQuery !== null && __bag.atMatches.length > 0) {
      __bag.setQuickOpen(false);
    }
  }, [__bag.quickOpen, __bag.atQuery, __bag.atMatches.length]);

  return (
    <>
{__bag.awayFromBottom && __bag.snap && (__bag.chiefChat || __bag.view.kind === "room" || __bag.view.kind === "bot" || __bag.view.kind === "group") && (
          <button
            type="button"
            aria-label={__bag.newBelow ? "有新消息，回到底部看" : "回到底部"}
            onClick={__bag.scrollToBottom}
            className={`mist-strong obs-item absolute right-4 z-20 grid h-12 w-12 place-items-center rounded-full text-[var(--text)] ${
              __bag.view.kind === "room" ? "bottom-28" : __bag.chiefChat ? "bottom-24" : "bottom-24 md:bottom-32"
            }`}
          >
            <Icon d={ICON.chevDown} size={20} />
            {__bag.newBelow && (
              <span aria-hidden="true" className="live-dot absolute right-1 top-1 h-2.5 w-2.5 rounded-full border-2 border-[var(--surface)] bg-[var(--green)]" />
            )}
          </button>
        )}

        {__bag.view.kind !== "panel" && __bag.view.kind !== "fleet" && __bag.view.kind !== "room" && __bag.view.kind !== "profile" && __bag.snap && (
          <div
            className={`shrink-0 px-3 sm:px-4 ${__bag.chatSurface ? "bg-[var(--chat-bg)]" : ""} ${
              __bag.view.kind === "chat" || __bag.view.kind === "bot" || __bag.view.kind === "group"
                ? __bag.fullChat
                  ? "pb-safe"
                  : ""
                : "hidden"
            }`}
          >
            <div className="relative mx-auto w-full max-w-[768px] pb-3 pt-1">
              {__bag.quickOpen && (
                <div ref={__bag.quickPanelRef} data-collapse-panel className="obs-item absolute bottom-full left-0 right-0 mb-2 grid grid-cols-5 gap-1.5 rounded-[24px] border border-[var(--chat-line)] bg-[var(--chat-bg)] p-2 shadow-lg">
                  {(
                    [
                      {
                        label: "刷新",
                        icon: ICON.refresh,
                        run: () => {
                          __bag.live.refetch();
                          __bag.routesQ.refetch();
                          __bag.refresh.mutate();
                        },
                      },
                      {
                        label: "派活",
                        icon: ICON.branch,
                        run: () => {
                          __bag.setComposerMode("send");
                          __bag.setComposer("派个活：");
                          requestAnimationFrame(() =>
                            __bag.composerRef.current?.focus(),
                          );
                        },
                      },
                      {
                        label: "查预算",
                        icon: ICON.wallet,
                        run: () => __bag.openView({ kind: "panel", panel: "budget" }),
                      },
                      {
                        label: __bag.composerMode === "search" ? "说话" : "找话",
                        icon: ICON.search,
                        run: () => {
                          __bag.setComposerMode((m) => (m === "send" ? "search" : "send"));
                          __bag.setComposerError("");
                        },
                      },
                      {
                        label: "看制度",
                        icon: ICON.list,
                        run: () => {
                          __bag.openView({ kind: "chat" });
                          setTimeout(() => {
                            document
                              .querySelector<HTMLButtonElement>(
                                '[aria-label="点开看工程制度板块"]',
                              )
                              ?.click();
                            document
                              .getElementById("hook-institution")
                              ?.scrollIntoView({
                                behavior: "smooth",
                                block: "start",
                              });
                          }, 80);
                        },
                      },
                    ] as const
                  ).map((item) => (
                    <button
                      key={item.label}
                      type="button"
                      aria-label={item.label}
                      onClick={() => {
                        returnFocusIfInside(__bag.quickBtnRef.current, __bag.quickPanelRef.current);
                        __bag.setQuickOpen(false);
                        item.run();
                      }}
                      className="flex min-h-[56px] flex-col items-center justify-center gap-1 rounded-xl bg-[var(--bubble-other)] px-1 py-2 text-[13px] font-medium text-[var(--text)]"
                    >
                      <Icon d={item.icon} size={19} />
                      {item.label}
                    </button>
                  ))}
                </div>
              )}
              {__bag.atQuery !== null && __bag.atMatches.length > 0 && (
                <div className="obs-item absolute bottom-full left-0 right-0 mb-2 overflow-hidden rounded-[24px] bg-[var(--surface)] shadow-lg">
                  {__bag.atMatches.map((b) => (
                    <button
                      key={b.name}
                      type="button"
                      aria-label={`打开 ${__bag.displayName(b.name)} 的对话`}
                      onClick={() => {
                        __bag.setComposer("");
                        __bag.setSearchText("");
                        __bag.openSingle(b);
                      }}
                      className="flex min-h-[52px] w-full items-center gap-2.5 px-3 py-2 text-left hover:bg-[var(--surface-alt)]"
                    >
                      <Avatar name={b.name} running={b.running} chief={b.name === __bag.chief?.name} size={40} />
                      <span className="min-w-0 flex-1 truncate text-sm font-medium">{__bag.displayName(b.name)}</span>
                      <span className="shrink-0 text-xs text-[var(--dim)]">
                        做{fnLabel(b.fn)}这块
                      </span>
                    </button>
                  ))}
                </div>
              )}
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const first = __bag.atMatches[0];
                  if (__bag.atQuery !== null && first) {
                    __bag.setComposer("");
                    __bag.setSearchText("");
                    __bag.openSingle(first);
                  } else if (__bag.composerMode === "send") {
                    __bag.doSend();
                  }
                }}
                className="wx-composer flex min-h-[56px] items-end gap-1 border border-[var(--chat-line)] py-1.5 pl-1.5 pr-1.5"
              >
                <button
                  type="button"
                  ref={__bag.quickBtnRef}
                  aria-label={__bag.quickOpen ? "收起快捷功能" : "快捷功能：刷新、派活、找话、查预算、看制度"}
                  aria-expanded={__bag.quickOpen}
                  onClick={() => {
                    if (__bag.quickOpen) returnFocusIfInside(__bag.quickBtnRef.current, __bag.quickPanelRef.current);
                    __bag.setQuickOpen((v) => !v);
                  }}
                  className={`grid h-11 w-11 shrink-0 place-items-center rounded-full ${
                    __bag.quickOpen
                      ? "bg-[var(--bubble-me)] text-white"
                      : "text-[var(--dim)] hover:bg-[var(--bubble-other)]"
                  }`}
                >
                  <Icon d={ICON.plus} size={22} />
                </button>
                {__bag.composerMode === "search" && (
                  <button
                    type="button"
                    aria-label="回到说话"
                    onClick={() => {
                      __bag.setComposerMode("send");
                      __bag.setComposerError("");
                      requestAnimationFrame(() => __bag.composerRef.current?.focus());
                    }}
                    className="flex min-h-[44px] shrink-0 items-center rounded-full bg-[var(--bubble-me)] px-3.5 text-sm font-medium text-white"
                  >
                    说话
                  </button>
                )}
                {__bag.composerMode === "search" ? (
                  <input
                    {...FIELDS.getMessages.query}
                    type="search"
                    aria-label="找这条对话里的话，或输入 @ 找人"
                    placeholder={__bag.composerPlaceholder}
                    value={__bag.searchText}
                    onChange={(e) => __bag.setSearchText(e.target.value)}
                    className="min-w-0 flex-1 bg-transparent py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--chat-meta)]"
                  />
                ) : (
                  <textarea
                    {...FIELDS.sendMessage.text}
                    ref={__bag.composerRef}
                    rows={1}
                    aria-label={`跟${__bag.chiefDisplay}说话`}
                    placeholder={__bag.composerPlaceholder}
                    value={__bag.composer}
                    onChange={(e) => {
                      __bag.setComposer(e.target.value);
                      __bag.setComposerError("");
                    }}
                    onKeyDown={(e) => {
                      // IME 确认键可能在 compositionend 后到达，isComposing 已是 false；229 仍表示输入法接管。
                      if (
                        e.key === "Enter" &&
                        !e.shiftKey &&
                        !e.nativeEvent.isComposing &&
                        e.nativeEvent.keyCode !== 229
                      ) {
                        e.preventDefault();
                        const first = __bag.atMatches[0];
                        if (__bag.atQuery !== null && first) {
                          __bag.setComposer("");
                          __bag.setSearchText("");
                          __bag.openSingle(first);
                        } else {
                          __bag.doSend();
                        }
                      }
                    }}
                    className="thin-scroll ph-center max-h-[132px] min-w-0 flex-1 resize-none bg-transparent py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--chat-meta)]"
                  />
                )}
                {__bag.searchText && __bag.composerMode === "search" && (
                  <button
                    type="button"
                    aria-label="清空过滤"
                    onClick={() => __bag.setSearchText("")}
                    className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--bubble-other)]"
                  >
                    <Icon d={ICON.x} size={15} />
                  </button>
                )}
                {__bag.composerMode === "send" && !__bag.composer.trim() && __bag.atQuery === null ? (
                  <button
                    type="button"
                    aria-label="语音输入"
                    onClick={() => {
                      __bag.setNotice("语音暂不可用，先打字发。");
                      __bag.setNoticeAction(null);
                    }}
                    className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--bubble-other)]"
                  >
                    <Icon d={ICON.mic} size={22} />
                  </button>
                ) : (
                  <button
                    type="submit"
                    aria-label={
                      __bag.atQuery !== null
                        ? "打开这个人"
                        : __bag.composerMode === "send"
                          ? `发给${__bag.chiefDisplay}`
                          : "找"
                    }
                    disabled={__bag.composerMode === "send" && __bag.sendMessage.isPending}
                    className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] text-white disabled:opacity-50"
                  >
                    <Icon d={ICON.up} size={19} />
                  </button>
                )}
              </form>
              {__bag.composerError && (
                <p role="alert" className="pt-1.5 text-center text-xs text-[var(--red)]">
                  {__bag.composerError}
                </p>
              )}
            </div>
          </div>
        )}
    </>
  );
}
