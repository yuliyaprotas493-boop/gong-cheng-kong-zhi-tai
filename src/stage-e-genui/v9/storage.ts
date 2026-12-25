import type { V9ChatThread, V9Density, V9Layout, V9Prefs, V9Theme } from "./types";

export const V9_LAYOUT_KEY = "muse_workbench_v9_layout";
export const V9_CHAT_KEY = "muse_workbench_v9_chat";

const VALID_THEMES = new Set<V9Theme>(["light", "dark", "paper"]);
const VALID_DENSITIES = new Set<V9Density>(["comfortable", "compact"]);
const VALID_LAYOUTS = new Set<V9Layout>(["flow", "bento", "compact"]);

export function defaultV9Prefs(): V9Prefs {
  return {
    theme: "light",
    density: "comfortable",
    layout: {
      home: "flow",
      decisions: "flow",
      tasks: "flow",
      deliverables: "flow",
      global: "flow",
    },
  };
}

export function loadV9Prefs(): V9Prefs {
  const base = defaultV9Prefs();
  try {
    const raw = localStorage.getItem(V9_LAYOUT_KEY);
    if (!raw) return base;
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return base;
    const obj = parsed as Record<string, unknown>;
    if (typeof obj.theme === "string" && VALID_THEMES.has(obj.theme as V9Theme)) {
      base.theme = obj.theme as V9Theme;
    }
    if (typeof obj.density === "string" && VALID_DENSITIES.has(obj.density as V9Density)) {
      base.density = obj.density as V9Density;
    }
    if (obj.layout && typeof obj.layout === "object" && !Array.isArray(obj.layout)) {
      const lay = obj.layout as Record<string, unknown>;
      for (const k of ["home", "decisions", "tasks", "deliverables", "global"] as const) {
        const val = lay[k];
        if (typeof val === "string" && VALID_LAYOUTS.has(val as V9Layout)) {
          base.layout[k] = val as V9Layout;
        }
      }
    }
    return base;
  } catch {
    return base;
  }
}

export function saveV9Prefs(prefs: V9Prefs): void {
  try {
    localStorage.setItem(V9_LAYOUT_KEY, JSON.stringify(prefs));
  } catch {
    // Ignore storage quota or private-mode failures.
  }
}

export function loadV9ChatThreads(fallback: V9ChatThread[]): V9ChatThread[] {
  try {
    const raw = localStorage.getItem(V9_CHAT_KEY);
    if (!raw) return fallback;
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed) || parsed.length === 0) return fallback;
    const presetFake = new Set(["m-ai-1", "m-ai-2", "m-u-1"]);
    for (const t of parsed as V9ChatThread[]) {
      if (t && Array.isArray(t.messages)) {
        t.messages = t.messages.filter((m) => m && m.role === "user" && !presetFake.has(m.id));
      }
    }
    const clean = parsed.filter(
      (t): t is V9ChatThread =>
        Boolean(t) &&
        typeof t === "object" &&
        typeof (t as V9ChatThread).id === "string" &&
        Array.isArray((t as V9ChatThread).messages),
    );
    return clean.length > 0 ? clean : fallback;
  } catch {
    return fallback;
  }
}

export function saveV9ChatThreads(threads: V9ChatThread[]): boolean {
  try {
    localStorage.setItem(V9_CHAT_KEY, JSON.stringify(threads));
    return true;
  } catch {
    return false;
  }
}

/**
 * Postel's Law forgiving quick input parser.
 * Extracts casual Chinese relative time phrases into a quiet badge without format errors.
 */
export function parseQuickInput(raw: string): { title: string; timeBadge: string | null } {
  const collapsed = String(raw || "").trim().replace(/\s+/g, " ");
  if (!collapsed) return { title: "", timeBadge: null };

  const patterns: RegExp[] = [
    /(今天|明天|后天)(上午|早上|中午|下午|晚上)?/,
    /(下周[一二三四五六日天])(上午|早上|中午|下午|晚上)?/,
    /\b([01]?\d|2[0-3]):([0-5]\d)\b/,
    /([01]?\d|2[0-3])点(半|[0-5]\d分?)?/,
    /(上午|早上|中午|下午|晚上)/,
  ];

  const found: string[] = [];
  let cleaned = collapsed;
  for (const re of patterns) {
    const m = cleaned.match(re);
    if (m && m[0]) {
      found.push(m[0]);
      cleaned = cleaned.replace(m[0], " ").trim();
    }
  }
  cleaned = cleaned.replace(/\s+/g, " ").replace(/^[，,、。\s]+|[，,、。\s]+$/g, "");
  return {
    title: cleaned || collapsed,
    timeBadge: found.length > 0 ? found.slice(0, 2).join(" ") : null,
  };
}

/** Safe clipboard copy with hidden textarea fallback when Clipboard API is denied. */
export async function safeCopyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // Fall through to legacy fallback.
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    ta.style.pointerEvents = "none";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

export function formatNowTime(): string {
  const d = new Date();
  const h = d.getHours();
  const m = String(d.getMinutes()).padStart(2, "0");
  const period = h < 12 ? "上午" : "下午";
  const h12 = h % 12 || 12;
  return `${h12}:${m} ${period}`;
}

export const V9_LOCAL_KEY = "muse_workbench_v9_local_v1";

export interface V9QuickNote { id: string; title: string; timeBadge: string | null; createdAt: number }
export interface V9LocalState {
  heldIds: string[];
  selectedById: Record<string, string>;
  quickNotes: V9QuickNote[];
}

export function loadV9LocalState(): V9LocalState {
  const empty: V9LocalState = { heldIds: [], selectedById: {}, quickNotes: [] };
  try {
    const raw = localStorage.getItem(V9_LOCAL_KEY);
    if (!raw) return empty;
    const p: unknown = JSON.parse(raw);
    if (!p || typeof p !== "object" || Array.isArray(p)) return empty;
    const o = p as Record<string, unknown>;
    return {
      heldIds: Array.isArray(o.heldIds) ? o.heldIds.filter((x): x is string => typeof x === "string") : [],
      selectedById:
        o.selectedById && typeof o.selectedById === "object" && !Array.isArray(o.selectedById)
          ? Object.fromEntries(Object.entries(o.selectedById as Record<string, unknown>).filter(([, v]) => typeof v === "string")) as Record<string, string>
          : {},
      quickNotes: Array.isArray(o.quickNotes)
        ? (o.quickNotes as V9QuickNote[]).filter((n) => n && typeof n.id === "string" && typeof n.title === "string")
        : [],
    };
  } catch {
    return empty;
  }
}

/** 返回是否真写进去了；失败时调用方必须明说本机存储不可用，不得报已保存。 */
export function saveV9LocalState(state: V9LocalState): boolean {
  try {
    localStorage.setItem(V9_LOCAL_KEY, JSON.stringify(state));
    return true;
  } catch {
    return false;
  }
}
