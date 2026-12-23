import { prefersReducedMotion } from "./index";
import { useRef, useEffect } from "./externals";

// Keep the reading position when older messages prepend, and stick to the
// newest message while the reader is already at the bottom.
export const anchorStore = new WeakMap<object, number>();
export function keepScrollAnchor(ref: React.RefObject<HTMLDivElement | null>) {
  const el = ref.current;
  if (el) anchorStore.set(el, el.scrollHeight - el.scrollTop);
}
export function useStickToBottom(
  ref: React.RefObject<HTMLDivElement | null>,
  count: number,
  viewKey: string,
  suppressAutoStick = false,
) {
  const stick = useRef(true);
  const lastKey = useRef("");
  const lastCount = useRef(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const onScroll = () => {
      stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 160;
    };
    el.addEventListener("scroll", onScroll, { passive: true });
    return () => el.removeEventListener("scroll", onScroll);
  }, [ref]);
  useEffect(() => {
    const el = ref.current;
    if (!el || count === 0) return;
    if (suppressAutoStick) {
      lastKey.current = viewKey;
      lastCount.current = count;
      stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 160;
      return;
    }
    const anchor = anchorStore.get(el);
    if (anchor !== undefined) {
      anchorStore.delete(el);
      el.scrollTop = el.scrollHeight - anchor;
      lastCount.current = count;
      return;
    }
    const viewChanged = lastKey.current !== viewKey;
    if (viewChanged) {
      lastKey.current = viewKey;
      stick.current = true;
    }
    if (stick.current) {
      // First paint / view switch: land at the newest message at once.
      // New message while already at the bottom: glide, never jump.
      // Reading older messages (not sticking): never yank the reader.
      if (viewChanged || lastCount.current === 0 || prefersReducedMotion()) {
        el.scrollTop = el.scrollHeight;
      } else if (count !== lastCount.current) {
        el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
      }
    }
    lastCount.current = count;
  }, [ref, count, viewKey, suppressAutoStick]);
}
