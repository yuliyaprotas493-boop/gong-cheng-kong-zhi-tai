// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 787–1147 行。
import { ageText, characterMarkup, type DsLiveMarkInstance, fnv1a, kindLabel, LiveMark, lookOf, MAIN_LOOK, MASK_ID, parseTime, shapeId, shapeOf, type Status, type Task } from "./index";
import { ICON_FILL, ICON_PATHS, TAB_PATHS, useEffect, useId, useMemo, useRef, useState } from "./externals";

// ---------- small pieces ----------
export function Icon({ d, size = 18 }: { d: string; size?: number }) {
  const solid = ICON_FILL[d];
  if (solid)
    return (
      <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" className="shrink-0">
        {solid.map((p, i) => <path key={i} d={p} fillRule="evenodd" clipRule="evenodd" />)}
      </svg>
    );
  const paths = ICON_PATHS[d];
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={paths ? 1.75 : 2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="shrink-0"
    >
      {paths ? paths.map((p, i) => <path key={i} d={p} />) : <path d={d} />}
    </svg>
  );
}

export function TabIcon({ name, size = 24 }: { name: string; size?: number }) {
  const t = TAB_PATHS[name];
  if (!t) return <Icon d={name} size={size} />;
  const shape = (cls: string, ps: string[], stroke: number | null) =>
    stroke ? (
      <svg className={cls} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={stroke} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        {ps.map((p, i) => <path key={i} d={p} />)}
      </svg>
    ) : (
      <svg className={cls} width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
        {ps.map((p, i) => <path key={i} d={p} fillRule="evenodd" clipRule="evenodd" />)}
      </svg>
    );
  const lineStroke = t.kind === "t" ? 1.75 : null;
  const on = t.fill.length ? shape("tg-fill", t.fill, null) : shape("tg-fill", t.line, 2.4);
  return (
    <span className="tab-glyph" style={{ width: size, height: size }}>
      {shape("tg-line", t.line, lineStroke)}
      {on}
    </span>
  );
}

export const ICON = {
  search: "search",
  refresh: "refresh",
  back: "back",
  x: "x",
  up: "M12 19V5m-7 7 7-7 7 7",
  users: "users",
  tasks: "tasks",
  scale: "scale",
  replay: "replay",
  wallet: "wallet",
  play: "play",
  pause: "pause",
  pencil: "pencil",
  pin: "pin",
  eye: "eye",
  eyeOff: "eyeOff",
  chevUp: "chevUp",
  chevDown: "chevDown",
  chevRight: "chevRight",
  check: "check",
  chat: "chat",
  list: "list",
  dots: "dots",
  fleet: "fleet",
  branch: "branch",
  gate: "gate",
  plus: "plus",
  medal: "medal",
  template: "template",
  daily: "daily",
  feishu: "feishu",
  star: "star",
  handoff: "handoff",
  home: "home",
  menu: "menu",
  gear: "gear",
  grid: "grid",
  gridDots: "gridDots",
  folder: "folder",
  bell: "bell",
  shield: "shield",
  lock: "lock",
  mic: "mic",
  copy: "copy",
  reply: "reply",
  smile: "smile",
  info: "info",
  chart: "chart",
  sliders: "sliders",
  clock: "clock",
  compose: "compose",
  database: "database",
  wave: "wave",
  site: "site",
  records: "records",
  panorama: "panorama",
  waits: "waits",
  rank: "rank",
  vision: "vision",
  platform: "platform",
  disputes: "disputes",
  replay2: "replay2",
  cost: "cost",
  tmpl: "tmpl",
  daily2: "daily2",
  hsearch: "hsearch",
  feishu2: "feishu2",
  tabChat: "tabChat",
  tabGate: "tabGate",
  tabTasks: "tabTasks",
  tabAgents: "tabAgents",
  tabMore: "tabMore",
};

// Bot avatars: DS Bot's original character system, copied verbatim into
// src/dsbot/ (Apache-2.0, see src/dsbot/README.md) — flat art plus the
// live 3D animation engine (dsbot/avatar/). Assignment is upstream's:
// lookOf({id}) hashes the bot name (FNV-1a) into a character + ink, so
// faces scatter across the list yet each bot keeps its own; the chief
// wears MAIN_LOOK (the whale). Wiring mirrors upstream mark.js BotMark /
// useLive: the flat SVG paints first, a LiveMark canvas takes over from
// the same pose when the mark first moves; one shared clock animates
// only visible marks, off-screen and hidden-page marks are skipped, and
// prefers-reduced-motion holds them still. Running bots play the
// upstream 'working' state; resting bots are 'live' at the 'lively'
// motion level, so they blink and fidget like upstream's sidebar.
// Seat numbers stay in the text beside the avatar.
export let dsMotionReady = false;
export function ensureDsMotionSettings() {
  if (dsMotionReady || typeof document === "undefined") return;
  dsMotionReady = true;
  // Upstream reads its motion level from body[data-bt-motion]
  // (avatar/live.js motionSettings); 'lively' is what makes resting
  // marks blink and fidget. Dark mode reaches the engine the same way
  // upstream signals it: body[data-ds-dark-theme] flips the ink epoch.
  document.body.dataset.btMotion = "lively";
  const dark = window.matchMedia("(prefers-color-scheme: dark)");
  const syncDark = () => {
    if (dark.matches) document.body.dataset.dsDarkTheme = "";
    else delete document.body.dataset.dsDarkTheme;
  };
  syncDark();
  dark.addEventListener?.("change", syncDark);
}

export function Avatar({
  name = "",
  running,
  chief,
  size: sizeProp = 36,
}: {
  name?: string;
  seat?: number;
  running?: boolean;
  chief?: boolean;
  size?: number;
}) {
  // The size asked for is the size shown (list 52, header 40, group
  // bubble 36) on a rice-yellow backdrop, the glyph optically centered
  // at ~84% so every face reads the same size and nothing stretches.
  // Status is only the small dot.
  const box = Math.min(72, Math.max(24, sizeProp));
  const size = Math.round(box * 0.84);
  const look = chief ? MAIN_LOOK : lookOf({ id: name });
  const state = running ? "working" : "idle";
  const maskId = useId().replace(/[^a-zA-Z0-9]/g, "");
  const markup = useMemo(
    () => characterMarkup(look.shape, look.color).replaceAll(MASK_ID, `bt-${maskId}`),
    [look.shape, look.color, maskId],
  );
  const hostRef = useRef<HTMLSpanElement>(null);
  const markRef = useRef<DsLiveMarkInstance | null>(null);
  // Made once per shape and kept until the mark goes, so it plays its
  // way back to rest instead of jumping there (upstream useLive).
  useEffect(() => {
    ensureDsMotionSettings();
    const node = hostRef.current;
    if (!node) return undefined;
    const mark = new LiveMark(node, {
      look: { shape: shapeId(look.shape), color: look.color },
      def: shapeOf(look.shape),
      size,
      seed: fnv1a(name || look.shape),
      live: true,
      state,
    });
    markRef.current = mark;
    return () => {
      mark.destroy();
      if (markRef.current === mark) markRef.current = null;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [look.shape]);
  useEffect(() => {
    markRef.current?.update({
      look: { shape: shapeId(look.shape), color: look.color },
      def: shapeOf(look.shape),
      size,
      live: true,
      state,
    });
  }, [look.shape, look.color, size, state]);
  return (
    <span
      aria-hidden="true"
      className="wx-avatar relative grid shrink-0 select-none place-items-center self-start bg-[var(--surface-alt)]"
      style={{ width: box, height: box, minWidth: box, minHeight: box, borderRadius: Math.round(box * 0.28) }}
    >
      <span
        ref={hostRef}
        className="bt-mark aspect-square shrink-0"
        data-shape={shapeId(look.shape)}
        data-state={state}
        style={{ width: size, height: size, minWidth: size, minHeight: size }}
        onPointerEnter={(e) => {
          const rect = e.currentTarget.getBoundingClientRect();
          markRef.current?.act((engine) =>
            engine.pet(true, e.clientX < rect.left + rect.width / 2 ? -1 : 1),
          );
        }}
        onPointerLeave={() => markRef.current?.act((engine) => engine.pet(false))}
        onClick={() => markRef.current?.act((engine) => engine.poke())}
      >
        <svg
          width={size}
          height={size}
          viewBox="0 0 100 100"
          style={{ display: "block", overflow: "visible" }}
          dangerouslySetInnerHTML={{ __html: markup }}
        />
      </span>
      {running && (
        <span className="live-dot absolute -bottom-0.5 -right-0.5 z-10 h-2.5 w-2.5 rounded-full border-2 border-[var(--bg)] bg-[var(--green)]" />
      )}
    </span>
  );
}

export function KindChip({ kind }: { kind: string }) {
  const danger = kind === "ruling" || kind === "review-request";
  return (
    <span
      className="shrink-0 rounded-full px-2 py-px text-[11px] font-medium leading-4"
      style={{
        background: "var(--surface-alt)",
        color: danger ? "var(--amber)" : "var(--dim)",
      }}
    >
      {kindLabel(kind)}
    </span>
  );
}

export function StatusDot({ status, stale }: { status: Status; stale?: boolean }) {
  const color = stale
    ? "var(--amber)"
    : status === "RUNNING" || status === "MERGING"
      ? "var(--green)"
      : status === "BLOCKED" || status === "FAILED"
        ? "var(--red)"
        : status === "VERIFYING" || status === "待拍板" || status === "停滞/待输入"
          ? "var(--amber)"
          : "var(--faint)";
  return (
    <span
      aria-hidden="true"
      className={`h-2 w-2 shrink-0 rounded-full ${status === "RUNNING" && !stale ? "live-dot" : ""}`}
      style={{ background: color }}
    />
  );
}

// A RUNNING task with no recent real activity is not shown as live:
// 10 分钟内有活动才算真在干；超 10 分钟没动静（或没活动记录）标
// 可能卡住，超 30 分钟就是旧记录，不再算在干（见 buildBots 三档）。
export function taskStale(t: Task, now: number): boolean {
  if (t.status !== "RUNNING" && t.status !== "MERGING") return false;
  const ms = parseTime(t.lastActivityAt);
  return ms === null || now - ms > 10 * 60 * 1000;
}
export function activityText(t: Task, now: number): string {
  const ms = parseTime(t.lastActivityAt);
  if (ms === null) return "无活动记录";
  return `最后活动 ${ageText(now - ms)}`;
}

// Long messages never flood the feed: past ~240 chars the default is a
// short summary (the opening sentences, markdown stripped) with one big
// tap target to open the full text. Opening streams the text in like a
// chat reply arriving; tapping the text finishes it instantly. The full
// original is always one tap away, never truncated away.
export function summaryOf(text: string, max = 90): string {
  const plain = text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/[#>*`_|-]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (plain.length <= max) return plain;
  const cut = plain.slice(0, max);
  const stop = Math.max(
    cut.lastIndexOf("。"),
    cut.lastIndexOf("；"),
    cut.lastIndexOf("！"),
    cut.lastIndexOf("？"),
  );
  return `${stop > 40 ? cut.slice(0, stop + 1) : cut}…`;
}

export const prefersReducedMotion = () =>
  typeof window !== "undefined" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// Reveal text progressively (streaming显字）. Used when a long message is
// opened and when a fresh chief reply lands. Instant under reduced
// motion; `done` flips when the whole text is on screen.
export function useStreamedText(text: string, active: boolean): { shown: string; done: boolean; finish: () => void } {
  const [count, setCount] = useState(0);
  const [finished, setFinished] = useState(false);
  useEffect(() => {
    if (!active) return;
    if (prefersReducedMotion() || text.length <= 240) {
      setCount(text.length);
      setFinished(true);
      return;
    }
    setCount(0);
    setFinished(false);
    const step = Math.max(8, Math.ceil(text.length / 45));
    const timer = setInterval(() => {
      setCount((c) => {
        const next = c + step;
        if (next >= text.length) {
          clearInterval(timer);
          setFinished(true);
          return text.length;
        }
        return next;
      });
    }, 24);
    return () => clearInterval(timer);
  }, [text, active]);
  return {
    shown: finished ? text : text.slice(0, count),
    done: finished,
    finish: () => {
      setCount(text.length);
      setFinished(true);
    },
  };
}