import {
createContext,
useContext,
useDeferredValue,
useEffect,
useId,
lazy,
Suspense,
useMemo,
useRef,
useState,
type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, FIELDS as PLACEHOLDER_FIELDS, type ApiResponse } from "./api";
// DS Bot's original avatar system, copied verbatim (Apache-2.0) — see
// src/dsbot/README.md. Untyped upstream JS; the pieces used here are
// wrapped with local types below. LiveMark is upstream's lazy proxy: flat
// SVG paints first, the 3D live engine (dsbot/avatar/) loads on idle and
// takes over the same pose.
import {
MAIN_LOOK as DS_MAIN_LOOK,
MASK_ID as DS_MASK_ID,
characterMarkup as dsCharacterMarkup,
fnv1a as dsFnv1a,
lookOf as dsLookOf,
shapeId as dsShapeId,
shapeOf as dsShapeOf,
} from "./dsbot/characters.js";
import { LiveMark as DsLiveMark } from "./dsbot/avatar-live-lazy.js";
import { OneScreen } from "./onescreen";
import { MarkdownText } from "./markdown";
import { ICON_FILL, ICON_PATHS, TAB_PATHS } from "./icons";
import { PLATFORM_LOGO } from "./platformLogos";
import { plainApproval } from "./approvalPlain";
import { plainTaskStory, plainQueueStory } from "./plainEvent";
import { RecordSearch } from "./ui/RecordSearch";
import { BottomSheet } from "./ui/BottomSheet";
import { OverviewHome } from "./ui/OverviewHome";
import { WorkLens, WorkLensTabs, type LensMode } from "./ui/WorkLens";
import { WorkTabs, DecisionFrontHeader, type WorkFilter } from "./ui/WorkTabs";
import type { DashboardData } from "./dashboard";
// 架构优化（2026-12-15）：重面板按需加载，首屏不背仪表盘+虚拟列表代码，
// 点开「数据仪表盘」才下这一包（构建产物单独 chunk，可验）。
const DashboardPanel = lazy(() =>
  import("./dashboard").then((m) => ({ default: m.DashboardPanel })));

type DsLook = { shape: string; color: string };
type DsEngine = { pet: (on: boolean, dir?: number) => void; poke: () => void };
type DsLiveMarkInstance = {
  update: (next: Record<string, unknown>) => void;
  act: (fn: (engine: DsEngine) => void) => void;
  destroy: () => void;
};
const MAIN_LOOK = DS_MAIN_LOOK as DsLook;
const MASK_ID = DS_MASK_ID as string;
const characterMarkup = dsCharacterMarkup as (shape: string, color: string) => string;
const lookOf = dsLookOf as (bot: { id: string }) => DsLook;
const fnv1a = dsFnv1a as (text: string) => number;
const shapeId = dsShapeId as (id: string) => string;
const shapeOf = dsShapeOf as (id: string) => unknown;
const LiveMark = DsLiveMark as new (
  node: HTMLElement,
  opts: Record<string, unknown>,
) => DsLiveMarkInstance;

const FIELDS = PLACEHOLDER_FIELDS;

// DS-Bot layout, Codex/ChatGPT skin: every workstation is its own bot
// (long-lived identity, one continuous conversation), the chief is the
// pinned Main Bot, and the group chat is the real comms stream. Tasks /
// disputes / replay / budget live as quiet panels, not a tab wall.

type Live = ApiResponse<typeof api, "getLiveState">;
type Snapshot = NonNullable<Live["snapshot"]>;
type Task = Snapshot["tasks"][number];
type Status = Task["status"];
type Message = Snapshot["messages"][number];
type HistoryPoint = Live["history"][number];
type Routes = ApiResponse<typeof api, "getRoutes">;
type InboxData = ApiResponse<typeof api, "getInbox">;
type InboxMessage = InboxData["messages"][number];

type Panel = "events" | "memaudit" | "remote" | "honors" | "vision" | "platforms" | "disputes" | "replay" | "budget" | "templates" | "daily" | "search" | "feishu" | "archlog" | "memory" | "skills" | "eval" | "browser" | "acp" | "files" | "realtime" | "sansheng" | "dashboard";
const MORE_GROUPS = [
  { label: "看板", meta: "奖惩 · 愿景 · 平台 · 费用", icon: "chart", ids: ["honors", "vision", "platforms", "disputes", "replay", "budget"] },
  { label: "产出", meta: "模板 · 日报 · 搜索 · 日志", icon: "tmpl", ids: ["templates", "daily", "search", "archlog"] },
  { label: "记忆与技能", meta: "记忆 · 技能 · 评测", icon: "clock", ids: ["memory", "skills", "eval", "memaudit"] },
  { label: "接入与文件", meta: "飞书 · 浏览器 · 文件", icon: "folder", ids: ["feishu", "browser", "acp", "files", "events", "remote"] },
] as const;
type MoreGroup = (typeof MORE_GROUPS)[number]["label"];
type View =
  | { kind: "chat" }
  | { kind: "more" }
  | { kind: "more-group"; group: MoreGroup }
  | { kind: "settings" }
  | { kind: "sites" }
  | { kind: "agents" }
  | { kind: "tasks" }
  | { kind: "task"; id: string }
  | { kind: "orchestration" }
  | { kind: "decision" }
  | { kind: "group" }
  | { kind: "fleet" }
  | { kind: "bot"; name: string }
  | { kind: "profile"; name: string }
  | { kind: "room"; room: RoomRef }
  | { kind: "panel"; panel: Panel };

const ROUTE_OWNER_STATE_KEY = "__engineeringConsoleOwner";
const ROUTE_VIEW_STATE_KEY = "__engineeringConsoleView";
const routeViewKey = (route: View): string => {
  switch (route.kind) {
    case "panel": return `panel:${route.panel}`;
    case "more-group": return `more-group:${route.group}`;
    case "task": return `task:${route.id}`;
    case "bot": return `bot:${route.name}`;
    case "profile": return `profile:${route.name}`;
    case "room": return `room:${route.room.id}`;
    default: return route.kind;
  }
};

type Bot = {
  name: string;
  seat: number;
  fn: string;
  model: string;
  effort: string;
  count: number;
  latest: string;
  last: string;
  running: boolean;
  // 真状态按最后活动分三档（记录里标着在做的人）：10 分钟内有活动 =
  // running 在干；10–30 分钟没动静 = stale 可能卡住；超 30 分钟或没
  // 活动记录 = stopped 已停/旧记录，不算在干。
  stale: boolean;
  stopped: boolean;
  status: string;
  thinking: string;
  task: string;
};

// ---------- self-edit preferences （自动编辑） ----------
// The user edits the console herself: title, density, font size, and per-bot
// display name / note / pin / hide / order. Keyed by the bot's real name;
// autosaved to the server, so a refresh keeps everything.
type BotPref = {
  displayName: string;
  note: string;
  pinned: boolean;
  hidden: boolean;
  order: number | null;
};
type Prefs = {
  title: string;
  density: "compact" | "cozy";
  fontScale: "s" | "m" | "l";
  bots: Record<string, BotPref>;
};
const DEFAULT_PREFS: Prefs = { title: "", density: "cozy", fontScale: "m", bots: {} };
const EMPTY_BOT_PREF: BotPref = {
  displayName: "",
  note: "",
  pinned: false,
  hidden: false,
  order: null,
};

type PrefsCtx = {
  prefs: Prefs;
  displayName: (name: string) => string;
  noteOf: (name: string) => string;
};
const PrefsContext = createContext<PrefsCtx>({
  prefs: DEFAULT_PREFS,
  displayName: (name) => name,
  noteOf: () => "",
});
const usePrefsCtx = () => useContext(PrefsContext);

// 待我定 decisions she already tapped — every card kind (task gate,
// 等拍板待办， quota alert, Orca gate, index reminder) stores its
// choice server-side the moment she taps, under a stable key, so the
// card disappears at once and never comes back on return, reload, or
// snapshot refresh. `hidden` is every decided key (all counts use it,
// so choosing a card drops the count immediately); `cardHidden` is
// the same minus the card she just tapped, which lingers a few
// seconds showing 已定 + 撤销 before joining the hidden set.
type DecisionEntry = { option: string; decidedAt: string };
type DecideArgs = {
  key: string;
  title: string;
  option: string;
  messageText?: string;
};
type UndoArgs = DecideArgs & { altKeys?: string[] };
type DecisionsCtx = {
  hidden: ReadonlySet<string>;
  cardHidden: ReadonlySet<string>;
  decided: ReadonlyMap<string, DecisionEntry>;
  justDecided: Readonly<Record<string, string>>;
  decide: (args: DecideArgs) => Promise<void>;
  undo: (args: UndoArgs) => Promise<void>;
};
const DecisionsContext = createContext<DecisionsCtx>({
  hidden: new Set(),
  cardHidden: new Set(),
  decided: new Map(),
  justDecided: {},
  decide: async () => {},
  undo: async () => {},
});
const useDecisionsCtx = () => useContext(DecisionsContext);
const openGates = (tasks: Task[], hidden: ReadonlySet<string>) =>
  tasks.filter((t) => t.status === "待拍板" && !hidden.has(t.id));

// Stable decision keys per card kind (server stores them verbatim).
const infraDecisionKey = (title: string) => `infra:${title}`;
const quotaDecisionKey = (w: { key: string }) => `quota:${w.key}`;
const quotaAltKey = (providerLabel: string, windowLabel: string) =>
  `quota-label:${providerLabel} ${windowLabel}`;
const orcaDecisionKey = (id: string) => `orca:${id}`;
const orcaAltKey = (question: string) => `orca-q:${question.trim()}`;
const INDEX_DECISION_KEY = "index-reminder:example";

// A quota decision holds for its window only: once the window resets
// (reset time passed, or a full window length since she decided when
// no reset time is known) the alert may come back if still low.
function quotaDecisionActive(
  entry: DecisionEntry,
  windowLabel: string,
  resetAt: string,
  now: number,
): boolean {
  const decidedMs = parseTime(entry.decidedAt);
  if (decidedMs === null) return true;
  const resetMs = parseTime(resetAt);
  if (resetMs !== null && decidedMs < resetMs && now >= resetMs) return false;
  const windowMs = /5\s*小时|5h/.test(windowLabel)
    ? 5 * 60 * 60 * 1000
    : 7 * 24 * 60 * 60 * 1000;
  return now - decidedMs < windowMs;
}
function quotaWindowDecided(
  w: {
    key: string;
    providerLabel: string;
    windowLabel: string;
    resetAt: string;
  },
  decided: ReadonlyMap<string, DecisionEntry>,
  now: number,
): boolean {
  const entry =
    decided.get(quotaDecisionKey(w)) ??
    decided.get(quotaAltKey(w.providerLabel, w.windowLabel));
  return !!entry && quotaDecisionActive(entry, w.windowLabel, w.resetAt, now);
}
function orcaGateDecided(
  g: { id: string; question: string },
  hidden: ReadonlySet<string>,
): boolean {
  return hidden.has(orcaDecisionKey(g.id)) || hidden.has(orcaAltKey(g.question));
}

// The few-seconds 已定 + 撤销 state every 待我定 card shows after she
// taps, before the card disappears for good.
function DecidedRow({
  option,
  onUndo,
}: {
  option: string;
  onUndo: () => Promise<void>;
}) {
  const [undoing, setUndoing] = useState(false);
  const [error, setError] = useState("");
  return (
    <div className="mt-3 rounded-2xl bg-[var(--surface-alt)] px-4 py-3">
      <p className="text-[15px] font-medium text-[var(--text)]">
        已定：{option}。存好了，也发给总指挥了，这张卡马上消失。
      </p>
      <button
        type="button"
        aria-label={`撤销决定：${option}`}
        disabled={undoing}
        onClick={() => {
          if (undoing) return;
          setUndoing(true);
          setError("");
          void onUndo()
            .catch((e: unknown) =>
              setError(
                `撤销没成：${e instanceof Error ? e.message : "网络或服务异常"}。决定还在。`,
              ),
            )
            .finally(() => setUndoing(false));
        }}
        className="approve-act mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-60"
      >
        {undoing ? "撤销中…" : "点错了，撤销"}
      </button>
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </div>
  );
}

const STATUS_LABEL: Record<Status, string> = {
  BLOCKED: "等前面的事",
  READY: "准备好待派",
  RUNNING: "正在做",
  VERIFYING: "等验收",
  MERGING: "正在合并",
  DONE: "已做完",
  FAILED: "没做成",
  "待拍板": "等你拍板",
  "待补登记": "还差登记",
  "停滞/待输入": "停住等补充",
  CANCELLED: "已取消",
};
const BOARD_ORDER: Status[] = [
  "待拍板",
  "RUNNING",
  "VERIFYING",
  "MERGING",
  "READY",
  "停滞/待输入",
  "BLOCKED",
  "待补登记",
  "FAILED",
  "DONE",
  "CANCELLED",
];

const KIND_LABEL: Record<string, string> = {
  report: "汇报",
  "review-request": "请复核",
  start: "开工",
  done: "交活",
  progress: "进展",
  delegate: "委派",
  "task-ack": "接活",
  finding: "发现",
  directive: "指令",
  reply: "回复",
  dispatch: "派活",
  handoff: "交接",
  ruling: "裁决",
  review: "复核",
  "roster-change": "名单",
  "inventory-done": "清点",
  "trial-done": "试验",
};
// Unknown English record kinds read as plain Chinese, never as raw codes.
const kindLabel = (kind: string) =>
  KIND_LABEL[kind] ?? (/^[a-z0-9-]+$/i.test(kind) ? "记录" : kind);

// Tool/activity-style records fold into one quiet row, Codex-style.
const ACTIVITY_KINDS = new Set(["start", "progress", "task-ack", "roster-change"]);

const seatText = (seat: number) => (seat > 0 ? String(seat).padStart(2, "0") : "—");
const modelText = (model: string) => {
  const v = model.trim();
  return v && v !== "未记录" ? v : "模型未记录";
};
const shortModel = (model: string) =>
  modelText(model).split(/[（(]/)[0]?.trim() || modelText(model);
const effortText = (effort: string) => {
  const v = effort.trim().replace(/^思考/, "");
  return `思考${v || "未记录"}`;
};
// Which Agent platform a person runs on, read off their recorded model /
// workstation name. Unknown stays 平台未记录 — never guessed into a brand.
function platformOf(model: string, name = "", fn = ""): string {
  const t = `${name} ${model} ${fn}`;
  // Explicit recorded model wins over a workstation name that merely
  // mentions another platform (e.g. model "Claude Code" on a 总指挥-named
  // seat is Claude Code, not Muse).
  if (/claude code|sonnet/i.test(model)) return "Claude Code";
  if (/总指挥|Muse Spark/i.test(t)) return "Muse";
  if (/Muse 子代理/i.test(t)) return "Muse";
  if (/zcode/i.test(t)) return "ZCode";
  if (/minimax|mcode/i.test(t)) return "MiniMax Code";
  if (/kimi|today/i.test(t)) return "Today";
  if (/gemini/i.test(t)) return "Gemini CLI";
  if (/qoder|qwen/i.test(t)) return "Qoder";
  if (/orca/i.test(t)) return "Orca";
  if (/deepseek|subq|ember|opencode|免费模型/i.test(t)) return "OpenCode";
  if (/glm/i.test(t)) return "GLM API";
  if (/sonnet|claude code|claude/i.test(t)) return "Claude Code";
  if (/gpt|codex|astra|terra/i.test(t)) return "Codex CLI";
  return "平台未记录";
}
// Model tier per 工程制度第七节：高端 Astra/Spark/Sonnet/Opus/Kimi K3.1 Pro,
// 中端 MiniMax M4/GLM/DeepSeek/Gemini/Qwen/Kimi 常规/Terra, 有限 OpenCode
// 免费小模型与 Flash 轻量档. DeepSeek/Gemini Flash are 中端 by the table, so
// they match before the generic Flash rule; a mixed record naming a free
// small model reads 有限 (weakest link for dispatch). Unknown = no label.
function modelTier(model: string, _name = "", _fn = ""): string | null {
  // Tier reads the recorded model only — a workstation name mentioning a
  // platform never upgrades an unrecorded model.
  const t = model;
  if (/subq|ember|免费小模型|免费模型/i.test(t)) return "有限";
  if (/astra|6\.3|muse|spark|sonnet|opus|claude code|k3\.1/i.test(t)) return "高端";
  if (/terra|minimax|glm|deepseek|gemini|qwen|kimi/i.test(t)) return "中端";
  if (/flash/i.test(t)) return "有限";
  return null;
}
const platformTag = (model: string, effort: string, name = "", fn = "") => {
  const tier = modelTier(model, name, fn);
  return `${platformOf(model, name, fn)} · ${shortModel(model)} · ${effortText(effort)}${tier ? ` · ${tier}` : ""}`;
};
// List rows show the person's name without model/thinking suffixes
// baked into some workstation names; the detail page keeps the full name.
function shortBotName(name: string): string {
  let out = name
    .replace(/[(（][^)）]*(?:GPT|Claude|DeepSeek|Codex|Sonnet|Flash|Astra|GLM|Kimi|Qwen|免费模型)[^)）]*[)）]/gi, "")
    .replace(/^(?:GLM|GPT|Claude|DeepSeek|Kimi|Qwen)[-\d.]*\s*/i, "")
    .replace(/-(?:Astra|Claude|Codex|Sonnet|GLM|Kimi|Qwen)$/i, "")
    .trim();
  const parts = out.split("·");
  if (parts.length >= 2) {
    const tail = parts.slice(1).join("·");
    if (/思考|GPT|Claude|DeepSeek|Codex|Sonnet|Flash|Astra|GLM|Kimi|Qwen/i.test(tail))
      out = parts[0] ?? out;
  }
  return out || name;
}
const isChief = (name: string, fn: string) =>
  name.includes("总指挥") || fn === "总控调度";

// Cluster names she sees: internal codenames stay in the data, the
// screen reads plain Chinese.
const FN_LABEL: Record<string, string> = {
  "首席科学家·K3": "首席科学家·表达内核",
  "首席科学家·K3外": "首席科学家·其他方向",
  mind研究: "想法研究",
};
const fnLabel = (fn: string) => FN_LABEL[fn] ?? fn;

// ---------- Chinese display names （中文名，编号私底下用） ----------
// The user addresses people by a stable, pleasant Chinese name （小红/小明
// style); seat numbers and internal workstation names stay private and
// never render. Names are assigned deterministically over the roster in
// seat order (new people append, nobody's name changes), the chief is
// 小总， and a name she sets herself in edit mode always wins (persisted
// in prefs). Dispatch happens by Chinese name; the internal key rides
// along invisibly in room members / message context.
const CN_NAME_POOL: string[] = (() => {
  const single =
    "红明华强磊洋艳杰涛超雪晨阳涵桐欣怡浩宇墨诺妍馨泽轩睿然鸣天豪梓诗雨晴云月星辰风林泉山川海河湖江松竹梅兰菊荷莲蓉萍芳芬英秀珍玉珠玲珊瑛璐瑶琪琳琦璇玥玫瑰珍珠宝贝乐乐欢欢笑笑甜甜蜜蜜圆圆满满安安宁宁平平顺顺康康健健福福禄禄喜喜财财旺旺兴兴隆隆盛盛昌昌荣荣贵贵富富贵".split(
      "",
    );
  const two = [
    "子涵", "雨桐", "欣怡", "浩宇", "子墨", "一诺", "依诺", "欣妍", "可馨",
    "雨泽", "宇轩", "子睿", "浩然", "一鸣", "天宇", "子豪", "子轩", "雨欣",
    "梓涵", "诗涵", "梦瑶", "嘉怡", "佳怡", "思涵", "思远", "致远", "明轩",
    "明哲", "俊杰", "俊豪", "文博", "文轩", "子谦", "子瑜", "若溪", "若琳",
    "语嫣", "语桐", "晓彤", "晓雪", "晓梅", "春梅", "秋菊", "冬梅", "夏荷",
    "春兰", "秋实", "平安", "健康", "快乐", "幸福", "美满", "团圆", "吉祥",
    "如意", "顺心", "安康", "安宁", "宁静", "建国", "建军", "建华", "国强",
    "国庆", "志强", "志明", "志远", "秀英", "秀兰", "秀珍", "玉兰", "玉珍",
    "玉梅", "春花", "秋月", "冬雪", "夏雨", "春风", "秋风", "晨光", "晨曦",
    "朝阳", "晚晴", "晴天", "晴空", "星辰", "星光", "月光", "月华", "云飞",
    "云帆", "海涛", "海峰", "海燕", "江涛", "江河", "山峰", "松涛", "竹青",
    "梅香", "兰香", "菊香", "荷香", "莲心", "蓉蓉", "萍萍", "芳芳", "芬芬",
    "英英", "秀秀", "珍珍", "玉玉", "珠珠", "玲玲", "珊珊", "瑛瑛", "璐璐",
    "瑶瑶", "琪琪", "琳琳", "琦琦", "璇璇", "玥玥", "玫玫", "瑰瑰",
  ];
  const pool = [
    ...single.map((c) => `小${c}`),
    ...two,
    ...single.slice(0, 60).map((c) => `阿${c}`),
  ];
  return [...new Set(pool)];
})();
// Assign unique names over an ordered universe of internal keys. The
// stride keeps neighbouring seats from getting look-alike names.
function assignCnNames(keys: string[], chiefKey: string): Map<string, string> {
  const out = new Map<string, string>();
  const used = new Set<string>(["小总"]);
  if (chiefKey) out.set(chiefKey, "小总");
  // A key that already is a human-friendly Chinese name (灵光, 小总) is a
  // display name, not an internal workstation code: never rename it.
  // Placeholder names still get a friendly name.
  const isDisplayName = (s: string) =>
    /^[\u4e00-\u9fa5]{2,6}$/.test(s) ;
  let i = 0;
  for (const key of keys) {
    if (!key || key === "我" || out.has(key)) continue;
    if (isDisplayName(key)) { out.set(key, key); used.add(key); continue; }
    let idx = (i * 37 + 11) % CN_NAME_POOL.length;
    while (used.has(CN_NAME_POOL[idx] ?? "")) idx = (idx + 1) % CN_NAME_POOL.length;
    const name = CN_NAME_POOL[idx] ?? `小伙伴${i + 1}`;
    used.add(name);
    out.set(key, name);
    i += 1;
  }
  return out;
}
// A name outside the known universe (rare: a sender with no roster row)
// still gets a stable Chinese name from its hash — never the raw code.
function fallbackCnName(key: string): string {
  if (key === "我") return "我";
  if (key.includes("总指挥")) return "小总";
  let h = 2166136261;
  for (let i = 0; i < key.length; i++) {
    h ^= key.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return CN_NAME_POOL[Math.abs(h) % CN_NAME_POOL.length] ?? "小伙伴";
}

// Feed heartbeat is naive UTC ISO; treat missing tz as UTC.
function parseTime(value: string): number | null {
  if (!value) return null;
  const hasTz = /Z$|[+-]\d{2}:?\d{2}$/.test(value);
  const ms = Date.parse(hasTz ? value : `${value}Z`);
  return Number.isNaN(ms) ? null : ms;
}
// A message still waiting this long gets a 催一下 button (the server
// also re-wakes it on its own; this is her manual nudge).
function waitedLong(updatedAt: string): boolean {
  const t = parseTime(updatedAt);
  return t !== null && Date.now() - t > 2 * 60_000;
}
function ageText(ms: number): string {
  const sec = Math.max(0, Math.floor(ms / 1000));
  if (sec < 60) return `${sec} 秒前`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} 分钟前`;
  const hr = Math.floor(min / 60);
  if (hr < 48) return `${hr} 小时 ${min % 60} 分前`;
  return `${Math.floor(hr / 24)} 天前`;
}
function clockText(value: string): string {
  if (!value) return "";
  if (!value.includes("T")) return value;
  const ms = parseTime(value);
  if (ms === null) return "";
  const d = new Date(ms);
  const hm = d.toLocaleTimeString("zh-CN", {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  return d.toDateString() === new Date().toDateString()
    ? hm
    : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}
// Chat time规范：气泡流里居中分隔（昨天 20:35），列表右上角短时间
// （今天只显时分、昨天显昨天、一周内显星期、更早显月/日）。
function chatTimeLabel(value: string): string {
  const ms = parseTime(value);
  if (ms === null) return "";
  const d = new Date(ms);
  const hm = d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const day = new Date(d); day.setHours(0, 0, 0, 0);
  const diff = Math.round((today.getTime() - day.getTime()) / 86400000);
  if (diff === 0) return hm;
  if (diff === 1) return `昨天 ${hm}`;
  if (d.getFullYear() === today.getFullYear()) return `${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
  return `${d.getFullYear()}年${d.getMonth() + 1}月${d.getDate()}日 ${hm}`;
}
function listTimeLabel(value: string): string {
  const ms = parseTime(value);
  if (ms === null) return "";
  const d = new Date(ms);
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const day = new Date(d); day.setHours(0, 0, 0, 0);
  const diff = Math.round((today.getTime() - day.getTime()) / 86400000);
  if (diff === 0) return d.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false });
  if (diff === 1) return "昨天";
  if (diff > 1 && diff < 7) return `星期${"日一二三四五六"[d.getDay()]}`;
  return `${d.getMonth() + 1}/${d.getDate()}`;
}
// A centred time divider belongs before the first message and whenever
// half an hour (or a day) has passed since the previous one.
function showTimeDivider(prev: string, cur: string): boolean {
  const c = parseTime(cur);
  if (c === null) return false;
  const p = parseTime(prev);
  if (p === null) return true;
  return c - p > 30 * 60 * 1000 || new Date(c).toDateString() !== new Date(p).toDateString();
}
function useNow(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}

// ---------- small pieces ----------
function Icon({ d, size = 18 }: { d: string; size?: number }) {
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

function TabIcon({ name, size = 24 }: { name: string; size?: number }) {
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

const ICON = {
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
let dsMotionReady = false;
function ensureDsMotionSettings() {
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

function Avatar({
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

function KindChip({ kind }: { kind: string }) {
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

function StatusDot({ status, stale }: { status: Status; stale?: boolean }) {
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
function taskStale(t: Task, now: number): boolean {
  if (t.status !== "RUNNING" && t.status !== "MERGING") return false;
  const ms = parseTime(t.lastActivityAt);
  return ms === null || now - ms > 10 * 60 * 1000;
}
function activityText(t: Task, now: number): string {
  const ms = parseTime(t.lastActivityAt);
  if (ms === null) return "无活动记录";
  return `最后活动 ${ageText(now - ms)}`;
}

// Long messages never flood the feed: past ~240 chars the default is a
// short summary (the opening sentences, markdown stripped) with one big
// tap target to open the full text. Opening streams the text in like a
// chat reply arriving; tapping the text finishes it instantly. The full
// original is always one tap away, never truncated away.
function summaryOf(text: string, max = 90): string {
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

const prefersReducedMotion = () =>
  typeof window !== "undefined" &&
  window.matchMedia("(prefers-reduced-motion: reduce)").matches;

// Reveal text progressively (streaming显字）. Used when a long message is
// opened and when a fresh chief reply lands. Instant under reduced
// motion; `done` flips when the whole text is on screen.
function useStreamedText(text: string, active: boolean): { shown: string; done: boolean; finish: () => void } {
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

function ExpandableText({
  text,
  limit = 120,
  dim,
  tone = "plain",
  streamOnMount = false,
}: {
  text: string;
  limit?: number;
  dim?: boolean;
  // Inside her blue bubble the fold controls turn white; in a gray
  // bubble they take the chat blue. Plain keeps the console accent.
  tone?: "plain" | "me" | "other";
  // Fresh reply just landed: stream it in without waiting for a tap,
  // but still collapse to summary once it has been read (next mount).
  streamOnMount?: boolean;
}) {
  const [open, setOpen] = useState(streamOnMount);
  const long = text.length > limit;
  const [reader, setReader] = useState(false);
  const [animate, setAnimate] = useState(streamOnMount);
  const streamed = useStreamedText(text, open && long && animate);
  const full = !animate || streamed.done;
  if (!long) {
    return (
      <div className="min-w-0">
        <MarkdownText text={text} dim={dim} />
      </div>
    );
  }
  if (!open) {
    return (
      <div className="min-w-0">
        <p className={`line-clamp-4 text-[16px] leading-[1.55] ${tone === "me" ? "text-white" : dim ? "text-[var(--dim)]" : "text-[var(--text)]"}`}>
          {summaryOf(text, 220)}
        </p>
        <button
          type="button"
          aria-expanded={false}
          aria-label={`点开看全文，共 ${text.length} 字`}
          onClick={() => {setAnimate(false);setOpen(true);}}
          className={`mt-0.5 flex min-h-[40px] items-center gap-1.5 py-1 text-left text-sm font-medium ${tone === "me" ? "text-white/90 underline underline-offset-2" : tone === "other" ? "text-[var(--bubble-me)]" : "text-[var(--accent)]"}`}
        >
          <span>展开全文</span>
          <span className={`shrink-0 tabular-nums text-[13px] font-normal ${tone === "me" ? "text-white/70" : "text-[var(--faint)]"}`}>
            共 {text.length} 字 ▾
          </span>
        </button>
        <button type="button" className="min-h-[44px] text-sm underline" onClick={()=>setReader(true)}>独立阅读 ›</button>
        {reader&&<HomeSubpage title="全文阅读" nested onClose={()=>setReader(false)}><section className="grp p-4"><MarkdownText text={text}/></section></HomeSubpage>}
      </div>
    );
  }
  return (
    <div className="min-w-0">
      <div onClick={full ? undefined : streamed.finish}>
        <MarkdownText text={full ? text : streamed.shown} dim={dim} />
        {!full && (
          <span aria-hidden="true" className="think-cursor text-[var(--faint)]">▍</span>
        )}
      </div>
      <button
        type="button"
        aria-expanded={true}
        aria-label="收起这条长消息"
        onClick={() => {setAnimate(false);setOpen(false);}}
        className="mt-0.5 flex min-h-[44px] items-center gap-1.5 py-1 text-left text-sm font-medium text-[var(--accent)]"
      >
        <span>收起</span>
        <span className="shrink-0 tabular-nums text-[13px] font-normal text-[var(--faint)]">
          共 {text.length} 字 ▴
        </span>
      </button>
      <button type="button" className="min-h-[44px] text-sm underline" onClick={()=>setReader(true)}>独立阅读 ›</button>
      {reader&&<HomeSubpage title="全文阅读" nested onClose={()=>setReader(false)}><section className="grp p-4"><MarkdownText text={text}/></section></HomeSubpage>}
    </div>
  );
}


// ---------- chat规范：气泡 / 文件卡 / 时间分隔 ----------
// One bubble language everywhere she chats (single, group, chief,
// records): the other side sits left in a light-gray bubble, her own
// words sit right in blue. 16px/1.55, padding 10x14, radius 20,
// at most 78% wide on the phone. A file mentioned as an attachment
// (standalone line, 下载…, or with a size) lifts out of the text into
// its own card, like the reference screenshot; a code filename inside
// a sentence stays inline text and never becomes a fake attachment.
type FileMention = { name: string; ext: string; size: string; url: string };
const FILE_EXTS =
  "md|markdown|zip|rar|7z|tar|gz|pdf|docx?|xlsx?|pptx?|txt|csv|json|jsonl|tsx?|jsx?|css|html?|png|jpe?g|gif|webp|svg|mp3|mp4|mov|wav";
const FILE_TYPE_LABEL: Record<string, string> = {
  md: "Markdown 文件", markdown: "Markdown 文件", zip: "压缩包", rar: "压缩包",
  "7z": "压缩包", tar: "压缩包", gz: "压缩包", pdf: "PDF 文件",
  doc: "Word 文件", docx: "Word 文件", xls: "表格文件", xlsx: "表格文件",
  ppt: "幻灯片文件", pptx: "幻灯片文件", txt: "文本文件", csv: "表格文件",
  json: "数据文件", jsonl: "数据文件", ts: "代码文件", tsx: "代码文件",
  js: "代码文件", jsx: "代码文件", css: "样式文件", html: "网页文件",
  htm: "网页文件", png: "图片", jpg: "图片", jpeg: "图片", gif: "图片",
  webp: "图片", svg: "图片", mp3: "音频", wav: "音频", mp4: "视频", mov: "视频",
};
const FILE_TILE_COLOR: Record<string, string> = {
  md: "#5b8def", markdown: "#5b8def", zip: "#7c5cd6", rar: "#7c5cd6",
  "7z": "#7c5cd6", tar: "#7c5cd6", gz: "#7c5cd6", pdf: "#d64545",
  doc: "#9a4b27", docx: "#9a4b27", xls: "#1f9d66", xlsx: "#1f9d66",
  ppt: "#e07b39", pptx: "#e07b39", png: "#0e9f6e", jpg: "#0e9f6e",
  jpeg: "#0e9f6e", gif: "#0e9f6e", webp: "#0e9f6e", svg: "#0e9f6e",
};
function extractFiles(text: string): { rest: string; files: FileMention[] } {
  const files: FileMention[] = [];
  const seen = new Set<string>();
  const kept: string[] = [];
  const nameRe = new RegExp(
    `(https?:\\/\\/[^\\s)]+?\\.(${FILE_EXTS})\\b[^\\s)]*)|([^\\s，。；：、（）【】\\[\\]"'<>|/\\\\]{1,60}(?: [^\\s，。；：、（）【】\\[\\]"'<>|/\\\\]{1,40})?\\.(${FILE_EXTS}))\\b`,
    "gi",
  );
  // Screenshot shape: filename on one line, its size on the next.
  const joined = text.replace(
    new RegExp(`(\\.(?:${FILE_EXTS}))\\s*\\n\\s*(\\d+(?:\\.\\d+)?\\s*(?:KB|MB|GB|B|字节))`, "gi"),
    "$1 $2",
  );
  for (const line of joined.split("\n")) {
    let rest = line;
    for (const match of [...line.matchAll(nameRe)]) {
      const url = match[1] ?? "";
      let name = url
        ? decodeURIComponent(url.split("/").pop() ?? url)
        : (match[3] ?? "");
      const ext = (match[2] ?? match[4] ?? "").toLowerCase();
      name = name.replace(/^(下载|附件|文件)[:：]?\s*/, "").trim();
      if (!name || !ext) continue;
      const after = line.slice((match.index ?? 0) + match[0].length, (match.index ?? 0) + match[0].length + 24);
      const size = after.match(/^\s*[（(]?\s*(\d+(?:\.\d+)?\s*(?:KB|MB|GB|B|字节))/i)?.[1] ?? "";
      const bare = line.trim().replace(/[。.]$/, "");
      const standalone =
        bare === match[0].trim() ||
        bare === `${match[0].trim()} ${size}`.trim() ||
        new RegExp(`^下载\\s*${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`).test(bare);
      // A card means an attachment: it needs a size or a real link as
      // evidence. A bare filename mention stays in the text bubble.
      const attachmentLike =
        (Boolean(size) || Boolean(url)) &&
        (standalone || Boolean(size) || /下载|附件|发给你|发给我/.test(line));
      if (!attachmentLike) continue;
      if (!seen.has(name)) {
        seen.add(name);
        files.push({ name, ext, size: size.replace(/\s+/g, " ").toUpperCase(), url });
      }
      // Only a standalone file line leaves the text; a sentence that
      // mentions the file keeps its words whole, card underneath.
      if (standalone) rest = rest.replace(match[0], "").replace(size, "");
    }
    rest = rest.replace(/^\s*下载\s*$/, "").trim();
    if (rest && !/^[，。；：、·\-—（）()【】\s]+$/.test(rest)) kept.push(rest);
    else if (!files.length && line.trim()) kept.push(line);
  }
  return { rest: kept.join("\n").trim(), files };
}

function FileCard({ file }: { file: FileMention }) {
  const [details,setDetails]=useState(false); const [feedback,setFeedback]=useState("");
  const inner = (
    <>
      <span
        aria-hidden="true"
        className="grid h-12 w-10 shrink-0 place-items-center rounded-[10px] text-[11px] font-bold uppercase tracking-wide text-white"
        style={{ background: FILE_TILE_COLOR[file.ext] ?? "#8a7a5c" }}
      >
        {file.ext}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block break-all text-[16px] font-medium leading-6 text-[var(--text)]">
          {file.name}
        </span>
        <span className="block text-[13px] leading-5 text-[var(--chat-meta)]">
          {file.size || FILE_TYPE_LABEL[file.ext] || "文件"}
          {file.url ? "" : " · 没有附件，点不开"}
        </span>
      </span>
    </>
  );
  const cls =
    "flex w-[min(320px,78vw)] items-center gap-3 rounded-[18px] border border-[var(--chat-line)] bg-[var(--chat-bg)] px-3.5 py-3 text-left";
  return <div className="max-w-full">{file.url ? (
    <a href={file.url} target="_blank" rel="noreferrer" className={cls} aria-label={`打开文件 ${file.name}`}>
      {inner}
    </a>
  ) : (
    <div className={cls} role="group" aria-label={`文件 ${file.name}${file.size ? `，${file.size}` : ""}，没有附件，点不开`}>
      {inner}
    </div>
  )}<button type="button" className="min-h-[44px] text-sm text-[var(--dim)]" onClick={()=>setDetails(v=>!v)} aria-expanded={details}>文件详情 {details?"▴":"›"}</button>{details&&<div className="grp p-3 break-all"><p className="text-sm">{file.name}</p><p className="wx3-meta">{file.url?"已登记附件地址，是否可访问以打开结果为准":"未登记附件地址，暂不能下载"}</p><button type="button" className="min-h-[44px] text-sm" onClick={async()=>{try{await navigator.clipboard.writeText(file.name);setFeedback("已复制文件名")}catch{setFeedback("复制失败，请手动选择文件名")}}}>复制文件名</button>{feedback&&<p role="status" className="wx3-meta">{feedback}</p>}</div>}</div>;
}

// Long-press message actions （照截图）: reaction bar + 回复/复制/选择文本.
// Reactions persist server-side (message_key -> emoji); the reply target
// depends on the surface — a room quotes into its own composer, every
// other surface quotes into the chief composer. RoomView overrides
// onReply through this same context.
type MsgActions = {
  reactions: Record<string, string>;
  toggleReaction: (key: string, emoji: string) => void;
  onReply: ((who: string, text: string) => void) | null;
};
const MsgActionsContext = createContext<MsgActions>({
  reactions: {},
  toggleReaction: () => {},
  onReply: null,
});
const REACTION_BAR = ["❤️", "👍", "👎", "‼️", "😂", "✅"];
const REACTION_MORE = ["🔥", "👏", "🙏", "😮", "😢", "🎉", "💯", "👀"];
const msgHashKey = (who: string, text: string) => {
  let h = 5381;
  const src = `${who}\n${text}`;
  for (let i = 0; i < src.length; i++) h = ((h << 5) + h + src.charCodeAt(i)) | 0;
  return `h:${(h >>> 0).toString(36)}:${text.length}`;
};

function LongPressMenu({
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
  useEffect(() => {
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); closeRef.current(); } };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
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
      className="wx-message-menu wx5-message-menu fixed inset-0 z-50"
      role="dialog"
      aria-modal="true"
      aria-label={`消息菜单：${who}的话`}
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
            onClick={() => setMore((v) => !v)}
            className={`grid h-12 w-12 shrink-0 place-items-center rounded-full ${
              more ? "bg-[var(--hover)] text-[var(--text)]" : "text-[var(--dim)]"
            }`}
          >
            <Icon d={ICON.smile} size={26} />
          </button>
        </div>
        {more && (
          <div className="obs-item flex max-w-full items-center gap-0.5 overflow-x-auto rounded-full bg-[var(--surface)] px-2 py-1.5 shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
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
function ChatBubble({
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

function ChatTimeDivider({ value }: { value: string }) {
  const label = chatTimeLabel(value);
  if (!label) return null;
  return (
    <p aria-hidden="true" className="py-3 text-center text-[12px] leading-4 tabular-nums text-[var(--chat-meta)]">
      {label}
    </p>
  );
}

function CapBar({ shown, total, label }: { shown: number; total: number; label: string }) {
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

function Plaque({ value, label, danger }: { value: string; label: string; danger?: boolean }) {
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

// ---------- conversation rows ----------

function ActivityRow({
  label,
  time,
  text,
}: {
  label: ReactNode;
  time: string;
  text: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="obs-item">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-[48px] w-full min-w-0 items-center gap-2 rounded-lg px-2 py-2 text-left text-[15px] leading-6 text-[var(--dim)] hover:bg-[var(--surface-alt)]"
      >
        <span aria-hidden="true" className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--faint)]" />
        <span className="min-w-0 flex-1 truncate">{label}</span>
        <span className="shrink-0 tabular-nums text-[var(--faint)]">{clockText(time)}</span>
        <span aria-hidden="true" className={`chevron shrink-0 ${open ? "open" : ""}`}>▾</span>
      </button>
      <div className={`obs-collapse ${open ? "open" : ""}`}>
        <div>
          <div className="px-2 pb-3 pl-6">
            <ExpandableText text={text} />
          </div>
        </div>
      </div>
    </div>
  );
}

function MessageRow({
  m,
  onBot,
  continued = false,
  runEnd = true,
  conversationView = false,
}: {
  m: Message;
  onBot: (name: string) => void;
  // Same sender as the message above: no repeated avatar/name, tight
  // 6px spacing; a new sender gets 18px of air. runEnd carries the
  // quiet meta line (kind / who it was for / time) under the bubble.
  continued?: boolean;
  runEnd?: boolean;
  conversationView?: boolean;
}) {
  const { displayName } = usePrefsCtx();
  if (ACTIVITY_KINDS.has(m.kind)) {
    return (
      <ActivityRow
        time={m.time}
        text={m.text}
        label={
          <>
            <span className="font-medium text-[var(--text)]">
              {displayName(m.from)}
            </span>{" "}
            {m.to ? <span className="text-[var(--faint)]"> 对 </span> : null}
            {m.to ? <span className="font-medium text-[var(--text)]">{displayName(m.to)}</span> : null}
            <span className="text-[var(--faint)]">：</span>
            {cleanRecordText(m.text).slice(0, 40)}
          </>
        }
      />
    );
  }
  const mine = m.from === "我";
  // AI 之间互发的话不当聊天气泡：缩成一行旁白「谁 对 谁：一句话」，点开看原文。
  if (!conversationView && !mine && m.to && m.to !== "我") {
    const body = cleanRecordText(m.text);
    const first = (body.split(/(?<=[。！？!?\n])/)[0] ?? body).trim();
    const gist = first.length > 36 ? `${first.slice(0, 36)}…` : first;
    const full = [body, m.causedBy ? `因：${m.causedBy}` : "", m.evidence ? `证据：${m.evidence}` : ""]
      .filter(Boolean)
      .join("\n");
    return (
      <ActivityRow
        time={m.time}
        text={full}
        label={
          <>
            <span className="font-medium text-[var(--text)]">{displayName(m.from)}</span>
            <span className="text-[var(--faint)]"> 对 </span>
            <span className="font-medium text-[var(--text)]">{displayName(m.to)}</span>
            <span className="text-[var(--faint)]">：</span>
            {gist}
          </>
        }
      />
    );
  }
  const meta = (
    <p className={`mt-1 flex flex-wrap items-center gap-x-1.5 px-1 text-[12px] leading-4 text-[var(--chat-meta)] ${mine ? "justify-end" : ""}`}>
      <span className="tabular-nums">{clockText(m.time)}</span>
    </p>
  );
  if (mine) {
    return (
      <div className={`obs-item flex flex-col items-end ${continued ? "mt-1.5" : "mt-[18px]"}`}>
        <div className="max-w-[78%] sm:max-w-[68%]">
          <ChatBubble text={cleanRecordText(m.text)} mine msgKey={`rec:${m.id}`} who="我" />
        </div>
        {runEnd && meta}
      </div>
    );
  }
  return (
    <div className={`obs-item flex items-start gap-2.5 ${continued ? "mt-1.5" : "mt-[18px]"}`}>
      {continued ? (
        <span aria-hidden="true" className="w-9 shrink-0" />
      ) : (
        <button
          type="button"
          aria-label={`打开 ${displayName(m.from)} 的对话`}
          onClick={() => onBot(m.from)}
          className="grp-avatar-btn grid min-h-[44px] min-w-[44px] shrink-0 place-items-start justify-items-start"
        >
          <Avatar name={m.from} chief={isChief(m.from, m.fn)} size={36} />
        </button>
      )}
      <div className="min-w-0 max-w-[78%] sm:max-w-[68%]">
        {!continued && (
          <p className="mb-1 px-1 text-[13px] font-medium leading-4 text-[var(--dim)]">
            <button type="button" onClick={() => onBot(m.from)} className="grp-name-btn min-h-0 hover:underline">
              {displayName(m.from)}
            </button>
          </p>
        )}
        {conversationView && m.to && m.to !== "我" && <p className="wx3-message-to">发给 {displayName(m.to)}</p>}
        <ChatBubble text={cleanRecordText(m.text)} mine={false} msgKey={`rec:${m.id}`} who={displayName(m.from)} />
        {(m.causedBy || m.evidence) && (
          <div className="mt-2 space-y-1 border-l-2 border-[var(--chat-line)] pl-3 text-[13px] leading-5 text-[var(--dim)]">
            {m.causedBy && (
              <p className="break-words">
                <span className="text-[var(--faint)]">因 </span>
                {m.causedBy}
              </p>
            )}
            {m.evidence && (
              <p className="break-words">
                <span className="text-[var(--faint)]">证据 </span>
                {m.evidence}
              </p>
            )}
          </div>
        )}
        {runEnd && meta}
      </div>
    </div>
  );
}

function LoadEarlier({shown,total,label,onMore,loading=false,error=false,onRetry,limitReached=false}: {shown:number;total:number;label:string;onMore:()=>void;loading?:boolean;error?:boolean;onRetry?:()=>void;limitReached?:boolean}) {
  if(total<=shown&&!error)return null;
  return <div className="flex items-center gap-2 py-2" aria-busy={loading}><span className="h-px flex-1 bg-[var(--border)]"/><button type="button" disabled={loading||limitReached&&!error} onClick={error&&onRetry?onRetry:onMore} className="min-h-[44px] text-sm text-[var(--dim)] disabled:opacity-60">{loading?"读取历史中…":error?"读取失败 · 重试":limitReached?"已达到当前查询上限":"看更早的"} · {shown} / {total} {label}</button><span className="h-px flex-1 bg-[var(--border)]"/></div>;
}
// ---------- console ↔ chief thread （传话） ----------
// The user talks to the chief (the scheduling lead); the chief answers
// here or delegates to a workstation and reports back. Status is real:
// pending = stored, delivered = chief woken, replied = chief wrote back,
// failed = reason shown, resend available. No fake replies.

// Replies already on screen this session don't re-stream on re-render;
// a reply that lands while watching streams in like a chat answer.
const seenReplyIds = new Set<string>();

function InboxThread({
  messages,
  chiefName,
  onResend,
  resendingId,
  emptyText,
}: {
  messages: InboxMessage[];
  chiefName: string;
  onResend: (id: string) => void;
  resendingId: string;
  emptyText?: string;
}) {
  const { displayName } = usePrefsCtx();
  useEffect(() => {
    for (const m of messages) if (m.reply) seenReplyIds.add(m.id);
  }, [messages]);
  if (messages.length === 0) {
    return emptyText ? (
      <div className="flex flex-col items-center px-6 pb-4 pt-10 text-center">
        <Avatar name={chiefName} chief size={64} />
        <p className="mt-3 text-[17px] font-semibold leading-6 text-[var(--text)]">
          {displayName(chiefName)}
        </p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">{emptyText}</p>
      </div>
    ) : null;
  }
  // Flatten to one bubble stream: her message, then his reply, each
  // with its own time. Status sits quietly under her bubble, the way
  // 已读 sits under the blue bubble in the reference.
  type Entry =
    | { kind: "me"; m: InboxMessage; at: string }
    | { kind: "chief"; m: InboxMessage; at: string };
  const entries: Entry[] = [];
  for (const m of messages) {
    entries.push({ kind: "me", m, at: m.createdAt });
    if (m.reply) entries.push({ kind: "chief", m, at: m.repliedAt ?? m.createdAt });
  }
  return (
    <div>
      {entries.map((e, i) => {
        const prev = entries[i - 1];
        const next = entries[i + 1];
        const continued = Boolean(prev && prev.kind === e.kind);
        const runEnd = !next || next.kind !== e.kind;
        const divider = showTimeDivider(prev?.at ?? "", e.at);
        if (e.kind === "chief") {
          return (
            <div key={`${e.m.id}-reply`}>
              {divider && <ChatTimeDivider value={e.at} />}
              <div className={`obs-item flex flex-col items-start ${continued ? "mt-1.5" : divider ? "" : "mt-[18px]"}`}>
                <div className="max-w-[78%] sm:max-w-[68%]">
                  <ChatBubble
                    msgKey={`inbox:${e.m.id}:reply`}
                    who={displayName(chiefName)}
                    text={e.m.reply}
                    mine={false}
                    streamOnMount={Boolean(
                      e.m.repliedAt &&
                        !seenReplyIds.has(e.m.id) &&
                        Date.now() - (parseTime(e.m.repliedAt) ?? 0) < 5 * 60 * 1000,
                    )}
                  />
                </div>
              </div>
            </div>
          );
        }
        const m = e.m;
        return (
          <div key={m.id}>
            {divider && <ChatTimeDivider value={e.at} />}
            <div className={`obs-item flex flex-col items-end ${continued ? "mt-1.5" : divider ? "" : "mt-[18px]"}`}>
              {m.contextName && (
                <p className="mb-1 px-1 text-[12px] leading-4 text-[var(--chat-meta)]">
                  关于{displayName(m.contextName)}
                  {m.contextFn ? `（做${fnLabel(m.contextFn)}这块）` : ""}
                </p>
              )}
              <div className="max-w-[78%] sm:max-w-[68%]">
                <ChatBubble text={m.text} mine msgKey={`inbox:${m.id}`} who="我" />
              </div>
              {(runEnd || m.status === "failed") && (
                <p className="mt-1 flex flex-wrap items-center justify-end gap-x-2 px-1 text-[12px] leading-4 text-[var(--chat-meta)]">
                  {m.status === "failed" ? (
                    <>
                      <span className="font-medium text-[var(--red)]">{m.error || "没发出去"}</span>
                      <button
                        type="button"
                        disabled={resendingId === m.id}
                        onClick={() => onResend(m.id)}
                        className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                      >
                        {resendingId === m.id ? "重发中…" : "重发"}
                      </button>
                    </>
                  ) : (
                    <>
                      <span>
                        {m.status === "replied"
                          ? "已读"
                          : m.status === "delivered"
                            ? "已送到总指挥，等回复"
                            : "送到未确认（Not confirmed）"}
                      </span>
                      {m.status !== "replied" && waitedLong(m.updatedAt) && (
                        <button
                          type="button"
                          aria-label="催一下总指挥回复这条"
                          disabled={resendingId === m.id}
                          onClick={() => onResend(m.id)}
                          className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                        >
                          {resendingId === m.id ? "催中…" : "催一下"}
                        </button>
                      )}
                    </>
                  )}
                </p>
              )}
            </div>
          </div>
        );
      })}
      {(() => {
        const last = messages[messages.length - 1];
        if (!last || (last.status !== "pending" && last.status !== "delivered"))
          return null;
        return (
          <div className="obs-item mt-[18px] flex" role="status" aria-label="等总指挥回复中">
            <p className="flex items-center gap-2 rounded-[20px] bg-[var(--bubble-other)] px-3.5 py-2.5 text-[14px] leading-6 text-[var(--dim)]">
              <span aria-hidden="true" className="live-dot h-2 w-2 rounded-full bg-[var(--green)]" />
              {last.status === "delivered"
                ? "总指挥已收到，正在处理，回复会直接出现在这里…"
                : "正在送到总指挥…"}
            </p>
          </div>
        );
      })()}
    </div>
  );
}

// ---------- group chat ----------

function GroupChat({
  queryText,
  kind,
  onResetFilters,
  auto,
  chiefName,
  onBot,
  onKinds,
  onResend,
  resendingId,
  scrollRef,
}: {
  queryText: string;
  kind: string;
  onResetFilters: () => void;
  auto: boolean;
  chiefName: string;
  onBot: (name: string) => void;
  onKinds: (kinds: { name: string; count: number }[], total: number, source: string) => void;
  onResend: (id: string) => void;
  resendingId: string;
  scrollRef: React.RefObject<HTMLDivElement | null>;
}) {
  const [limit, setLimit] = useState(60);
  // 微信式记录（2026-12-15 绽令）：顶部「查找聊天记录」入口，点开是
  // 搜索框+搜索指定内容分类，结果微信式行，点行跳回上下文高亮。
  const [searchOpen, setSearchOpen] = useState(false);
  const [focusId, setFocusId] = useState("");
  const pendingRecordJump = useRef("");
  const { displayName } = usePrefsCtx();
  const searchQ = useQuery({
    queryKey: ["messages", "record-search"],
    queryFn: () => api.getMessages({ offset: 0, limit: 200, query: "", kind: "", agent: "" }),
    enabled: searchOpen,
    refetchInterval: false,
  });
  const deferred = useDeferredValue(queryText);
  const q = useQuery({
    queryKey: ["messages", "group", deferred, kind, limit],
    placeholderData: (previous, query) => query && JSON.stringify(query.queryKey.slice(0,-1))===JSON.stringify(["messages", "group", deferred, kind, limit].slice(0,-1)) ? previous : undefined,
    queryFn: () =>
      api.getMessages({ offset: 0, limit, query: deferred, kind, agent: "" }),
    refetchInterval: auto ? 8000 : false,
    refetchIntervalInBackground: false,
  });
  const lastGroupData=useRef<{key:string;data:typeof q.data}|null>(null); const groupKey=JSON.stringify([deferred,kind]);
  if(q.data)lastGroupData.current={key:groupKey,data:q.data};
  const data=q.data??(lastGroupData.current?.key===groupKey?lastGroupData.current.data:undefined);
  useEffect(() => {
    if (data) onKinds(data.kinds, data.total, data.source);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data?.total, data?.source]);
  const messages = useMemo(
    () => [...(data?.messages ?? [])].reverse(),
    [data?.messages],
  );
  const inboxQ = useQuery({
    queryKey: ["inbox"],
    queryFn: () => api.getInbox({ limit: 100 }),
    refetchInterval: auto ? 5000 : false,
    refetchIntervalInBackground: false,
  });
  const inboxMessages = inboxQ.data?.messages ?? [];
  const showInbox = !deferred && !kind && inboxMessages.length > 0;
  useStickToBottom(
    scrollRef,
    messages.length + (showInbox ? inboxMessages.length : 0),
    `group-${kind}-${deferred}`,
  );

  useEffect(()=>{const id=pendingRecordJump.current;if(!id)return;const el=scrollRef.current?.querySelector(`[data-record-id="${CSS.escape(id)}"]`);if(el){pendingRecordJump.current="";el.scrollIntoView({block:"center",behavior:"auto"});}},[focusId,messages,searchOpen]);
  if (q.isPending && !data && !searchOpen) return <p className="py-16 text-center text-sm text-[var(--dim)]">读取群聊…</p>;

  const pickRecord = (id: string) => {
    setSearchOpen(false);
    pendingRecordJump.current=id;
    setFocusId(id);
    onResetFilters();
    if (!messages.some(m=>m.id===id)) setLimit(200);
  };
  return (
    <div>
      <div className="flex items-center justify-between gap-2 pb-2 pt-1">
        <p className="text-[13px] text-[var(--dim)]">大家的往来记录</p>
        <button
          type="button"
          aria-expanded={searchOpen}
          onClick={() => setSearchOpen((v) => !v)}
          className="wx3-text-button shrink-0"
        >
          {searchOpen ? "收起查找" : "查找聊天记录"}
        </button>
      </div>
      {searchOpen && (
        <section aria-label="查找聊天记录" className="mb-3 rounded-[20px] bg-[var(--surface)] p-3 ring-1 ring-[var(--border)]">
          {searchQ.isPending ? (
            <p className="py-6 text-center text-sm text-[var(--dim)]">读取记录…</p>
          ) : (
            <RecordSearch
              items={[...(searchQ.data?.messages ?? [])]
                .sort((a: Message, b: Message) => String(b.time).localeCompare(String(a.time)))
                .map((m: Message) => ({ id: m.id, from: m.from, to: m.to, time: m.time, kind: m.kind, text: m.text }))}
              kinds={searchQ.data?.kinds ?? data?.kinds ?? []}
              onPick={pickRecord}
              renderAvatar={(name) => <Avatar name={name} size={44} />}
              displayName={displayName}
              cleanText={cleanRecordText}
              kindLabel={kindLabel}
            />
          )}
          <p className="px-1 pt-2 text-[12px] leading-5 text-[var(--faint)]">
            先搜最近 200 条；更早的用下面的类型筛选翻。
          </p>
        </section>
      )}
      {!searchOpen && !messages.length && !showInbox && <p className="py-12 text-center text-sm text-[var(--dim)]">{q.isError ? "记录读取失败，请刷新重试。" : deferred || kind ? "没有符合的消息，换个词试试。" : "还没有通信记录。"}</p>}
      {data && messages.length > 0 && (
        <>
          <LoadEarlier
            shown={messages.length} loading={q.isFetching} error={q.isError} onRetry={()=>void q.refetch()} limitReached={limit>=200}
            total={data.matched}
            label="条"
            onMore={() => {
              keepScrollAnchor(scrollRef);
              setLimit((v) => Math.min(200, v + 60));
            }}
          />
          {messages.map((m, i) => {
            const prev = messages[i - 1];
            const next = messages[i + 1];
            const continued = Boolean(
              prev &&
                prev.from === m.from &&
                !ACTIVITY_KINDS.has(m.kind) &&
                !ACTIVITY_KINDS.has(prev.kind),
            );
            const runEnd = !next || next.from !== m.from || ACTIVITY_KINDS.has(next.kind);
            return (
              <div
                key={m.id}
                data-record-id={m.id}
                className={focusId === m.id ? "rounded-[20px] ring-2 ring-[var(--accent)]" : ""}
              >
                {showTimeDivider(prev?.time ?? "", m.time) && <ChatTimeDivider value={m.time} />}
                <MessageRow m={m} onBot={onBot} continued={continued} runEnd={runEnd} conversationView />
              </div>
            );
          })}
        </>
      )}
      {showInbox && (
        <>
          <div className="mt-4 flex items-center gap-3" aria-hidden="true">
            <span className="h-px flex-1 bg-[var(--border)]" />
            <span className="text-[12px] font-medium text-[var(--chat-meta)]">与总指挥的传话</span>
            <span className="h-px flex-1 bg-[var(--border)]" />
          </div>
          <InboxThread
            messages={inboxMessages}
            chiefName={chiefName}
            onResend={onResend}
            resendingId={resendingId}
          />
        </>
      )}
    </div>
  );
}

// Keep the reading position when older messages prepend, and stick to the
// newest message while the reader is already at the bottom.
const anchorStore = new WeakMap<object, number>();
function keepScrollAnchor(ref: React.RefObject<HTMLDivElement | null>) {
  const el = ref.current;
  if (el) anchorStore.set(el, el.scrollHeight - el.scrollTop);
}
function useStickToBottom(
  ref: React.RefObject<HTMLDivElement | null>,
  count: number,
  viewKey: string,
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
  }, [ref, count, viewKey]);
}

// ---------- one bot's continuous conversation ----------

function BotChat({
  bot,
  sameModel,
  queryText,
  auto,
  chiefBot,
  tabRequest,
  onBot,
  onSingle,
  onProfile,
  onResend,
  resendingId,
  scrollRef,
}: {
  bot: Bot;
  sameModel: { index: number; total: number } | null;
  queryText: string;
  auto: boolean;
  chiefBot: boolean;
  tabRequest: { tab: "inbox" | "route" | "traffic"; nonce: number } | null;
  onBot: (name: string) => void;
  onSingle: (bot: Bot) => void;
  onProfile: (bot: Bot) => void;
  onResend: (id: string) => void;
  resendingId: string;
  scrollRef: React.RefObject<HTMLDivElement | null>;
}) {
  const { displayName, noteOf } = usePrefsCtx();
  // The chief's conversation opens on the 传话 thread — that's where the
  // user talks to the scheduling lead and reads replies.
  const [tab, setTab] = useState<"inbox" | "route" | "traffic">(
    chiefBot ? "inbox" : "route",
  );
  useEffect(() => {
    if (tabRequest && (tabRequest.tab !== "inbox" || chiefBot)) {
      setTab(tabRequest.tab);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tabRequest?.nonce]);
  const [limit, setLimit] = useState(60);
  const deferred = useDeferredValue(queryText);
  const route = useQuery({
    queryKey: ["agent-route", bot.name, deferred, limit],
    placeholderData: (previous, query) => query && JSON.stringify(query.queryKey.slice(0,-1))===JSON.stringify(["agent-route", bot.name, deferred, limit].slice(0,-1)) ? previous : undefined,
    queryFn: () => api.getAgentRoute({ name: bot.name, query: deferred, limit }),
    refetchInterval: auto ? 10000 : false,
    refetchIntervalInBackground: false,
    enabled: tab === "route",
  });
  const traffic = useQuery({
    queryKey: ["messages", "bot", bot.name, deferred, limit],
    placeholderData: (previous, query) => query && JSON.stringify(query.queryKey.slice(0,-1))===JSON.stringify(["messages", "bot", bot.name, deferred, limit].slice(0,-1)) ? previous : undefined,
    queryFn: () =>
      api.getMessages({ offset: 0, limit, query: deferred, kind: "", agent: bot.name }),
    refetchInterval: auto ? 10000 : false,
    refetchIntervalInBackground: false,
    enabled: tab === "traffic",
  });
  const routeLast=useRef<{key:string;data:typeof route.data}|null>(null), trafficLast=useRef<{key:string;data:typeof traffic.data}|null>(null);const historyKey=JSON.stringify([bot.name,deferred]);
  if(route.data)routeLast.current={key:historyKey,data:route.data}; if(traffic.data)trafficLast.current={key:historyKey,data:traffic.data};
  const routeData=route.data??(routeLast.current?.key===historyKey?routeLast.current.data:undefined),trafficData=traffic.data??(trafficLast.current?.key===historyKey?trafficLast.current.data:undefined);
  const nodes = routeData?.nodes ?? [];
  const trafficMsgs = useMemo(()=>[...(trafficData?.messages??[])].reverse(),[trafficData?.messages]);
  const inboxQ = useQuery({
    queryKey: ["inbox"],
    queryFn: () => api.getInbox({ limit: 100 }),
    refetchInterval: auto ? 5000 : false,
    refetchIntervalInBackground: false,
    enabled: chiefBot,
  });
  const inboxMessages = inboxQ.data?.messages ?? [];
  useStickToBottom(
    scrollRef,
    tab === "route"
      ? nodes.length
      : tab === "traffic"
        ? trafficMsgs.length
        : inboxMessages.length,
    `bot-${bot.name}-${tab}-${deferred}`,
  );

  // The chief's page IS the chat: bubbles full-screen, nothing else.
  // His records live one tap away behind 记录, not as tabs over the talk.
  if (chiefBot && tab === "inbox") {
    return (
      <div>
        <div className="flex justify-center pb-1 pt-1">
          <button
            type="button"
            aria-label="看总指挥说过的话和往来记录"
            onClick={() => setTab("route")}
            className="flex min-h-[44px] items-center rounded-full bg-[var(--bubble-other)] px-4 py-1.5 text-[13px] font-medium text-[var(--dim)]"
          >
            记录
          </button>
        </div>
        {inboxQ.isPending ? (
          <p className="py-16 text-center text-[15px] text-[var(--dim)]">正在打开…</p>
        ) : (
          <InboxThread
            messages={inboxMessages}
            chiefName={bot.name}
            onResend={onResend}
            resendingId={resendingId}
            emptyText="有事在下面打字发给他就行，他会回复，或者转给干活的人。"
          />
        )}
      </div>
    );
  }
  return (
    <div>
      {chiefBot ? (
        <div className="flex justify-center pb-2 pt-1">
          <button
            type="button"
            aria-label="回到跟总指挥的聊天"
            onClick={() => setTab("inbox")}
            className="flex min-h-[44px] items-center gap-1 rounded-full bg-[var(--bubble-me)] px-4 py-1.5 text-[13px] font-medium text-white"
          >
            <Icon d={ICON.back} size={14} />
            回到聊天
          </button>
        </div>
      ) : (
        <>
          <div className="flex items-center gap-3 pb-3 pt-1">
            <Avatar name={bot.name} running={bot.running} chief={isChief(bot.name, bot.fn)} size={52} />
            <div className="min-w-0 flex-1">
              <p className="truncate text-[17px] font-semibold leading-6 text-[var(--text)]">
                {displayName(bot.name)}
              </p>
              <p className="one-line text-[13px] leading-5 text-[var(--dim)]">
                {noteOf(bot.name) || `做${fnLabel(bot.fn)}这块`}
                {bot.running ? " · 正在干活" : bot.stale ? " · 可能卡住了" : ""}
                {bot.last ? ` · 最近 ${clockText(bot.last)}` : ""}
              </p>
              <p className="one-line hidden text-[12px] leading-4 text-[var(--faint)] md:block">
                {modelText(bot.model)} · {effortText(bot.effort)} · 共 {bot.count} 条记录
                {sameModel && sameModel.total > 1
                  ? ` · 同模型还有 ${sameModel.total - 1} 个人，各聊各的互不通`
                  : ""}
              </p>
            </div>
          </div>
          <div className="compact-profile-actions">
            <button
              type="button"
              aria-label={`跟${displayName(bot.name)}单聊派活`}
              onClick={() => onSingle(bot)}
              className="compact-profile-main"
            >
              <Icon d={ICON.chat} size={18} />
              发消息 / 派活
            </button>
            <button
              type="button"
              aria-label={`看${displayName(bot.name)}的档案`}
              onClick={() => onProfile(bot)}
              className="compact-action"
            >
              档案
            </button>
          </div>
        </>
      )}
      <div className="sticky top-0 z-10 -mt-1 bg-[var(--chat-bg)] py-2">
        <div className="compact-profile-tabs" role="tablist" aria-label="看他的哪部分">
          {(
            [
              ["route", "发言记录"],
              ["traffic", "协作记录"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              onClick={() => {
                setTab(id);
                setLimit(60);
              }}
              className={`flex min-h-[44px] flex-1 items-center justify-center whitespace-nowrap rounded-full px-3.5 py-2 text-[15px] font-medium sm:flex-none ${
                tab === id
                  ? "bg-[var(--surface)] text-[var(--text)] shadow-sm"
                  : "text-[var(--dim)]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>

      {(bot.running || bot.stale) && bot.thinking && (
        <div className="mt-4 max-w-[78%] rounded-[20px] bg-[var(--bubble-other)] px-3.5 py-2.5 sm:max-w-[68%]">
          <p className="text-sm font-medium text-[var(--dim)]">
            {bot.running ? "正在想" : "最后记录的想法"}<span className="think-cursor">▍</span>
          </p>
          <div className="mt-1.5">
            <ExpandableText text={cleanRecordText(bot.thinking)} dim />
          </div>
        </div>
      )}

      {tab === "route" || tab === "inbox" ? (
        route.isPending && !routeData ? (
          <p className="py-16 text-center text-sm text-[var(--dim)]">读取对话…</p>
        ) : nodes.length === 0 ? (
          <p className="py-16 text-center text-sm text-[var(--dim)]">
            {deferred ? "没有找到这样的话。" : "他还没有留下记录。"}
          </p>
        ) : (
          <div>
            <LoadEarlier
              shown={nodes.length} loading={route.isFetching} error={route.isError} onRetry={()=>void route.refetch()} limitReached={limit>=1000}
              total={routeData?.matched ?? nodes.length}
              label="条"
              onMore={() => {
                keepScrollAnchor(scrollRef);
                setLimit((v) => Math.min(1000, v + 120));
              }}
            />
            {nodes.map((n, i) => {
              if (ACTIVITY_KINDS.has(n.kind)) {
                return (
                  <ActivityRow
                    key={`${n.time}-${i}`}
                    time={n.time}
                    text={n.text}
                    label={
                      <>
                        {kindLabel(n.kind)}
                        {n.to ? ` → ${displayName(n.to)}` : ""} · {cleanRecordText(n.text).slice(0, 60)}
                      </>
                    }
                  />
                );
              }
              const prev = nodes[i - 1];
              const next = nodes[i + 1];
              const continued = Boolean(prev && !ACTIVITY_KINDS.has(prev.kind));
              const runEnd = !next || ACTIVITY_KINDS.has(next.kind);
              return (
                <div key={`${n.time}-${i}`}>
                  {showTimeDivider(prev?.time ?? "", n.time) && <ChatTimeDivider value={n.time} />}
                  <div className={`obs-item flex flex-col items-start ${continued ? "mt-1.5" : "mt-[18px]"}`}>
                    <div className="max-w-[78%] sm:max-w-[68%]">
                      <ChatBubble text={cleanRecordText(n.text)} mine={false} msgKey={`route:${bot.name}:${n.time}`} who={displayName(bot.name)} />
                    </div>
                    {(n.causedBy || n.evidence) && (
                      <div className="mt-2 max-w-[78%] space-y-1 border-l-2 border-[var(--chat-line)] pl-3 text-[13px] leading-5 text-[var(--dim)]">
                        {n.causedBy && (
                          <p className="break-words">
                            <span className="text-[var(--faint)]">因 </span>
                            {n.causedBy}
                          </p>
                        )}
                        {n.evidence && (
                          <p className="break-words">
                            <span className="text-[var(--faint)]">证据 </span>
                            {n.evidence}
                          </p>
                        )}
                      </div>
                    )}
                    {runEnd && (
                      <p className="mt-1 flex flex-wrap items-center gap-x-1.5 px-1 text-[12px] leading-4 text-[var(--chat-meta)]">
                        <span>{kindLabel(n.kind)}</span>
                        {n.to && (
                          <button type="button" onClick={() => onBot(n.to)} className="min-h-0 hover:underline">
                            说给{displayName(n.to)}
                          </button>
                        )}
                        <span className="tabular-nums">{clockText(n.time)}</span>
                      </p>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )
      ) : traffic.isPending && !trafficData ? (
        <p className="py-16 text-center text-[15px] text-[var(--dim)]">正在打开…</p>
      ) : trafficMsgs.length === 0 ? (
        <p className="py-16 text-center text-sm text-[var(--dim)]">没有他跟别人的往来记录。</p>
      ) : (
        <div>
          <LoadEarlier
            shown={trafficMsgs.length} loading={traffic.isFetching} error={traffic.isError} onRetry={()=>void traffic.refetch()} limitReached={limit>=200}
            total={trafficData?.matched ?? trafficMsgs.length}
            label="条"
            onMore={() => {
              keepScrollAnchor(scrollRef);
              setLimit((v) => Math.min(200, v + 60));
            }}
          />
          {trafficMsgs.map((m, i) => {
            const prev = trafficMsgs[i - 1];
            const next = trafficMsgs[i + 1];
            const continued = Boolean(
              prev && prev.from === m.from && !ACTIVITY_KINDS.has(m.kind) && !ACTIVITY_KINDS.has(prev.kind),
            );
            const runEnd = !next || next.from !== m.from || ACTIVITY_KINDS.has(next.kind);
            return (
              <div key={m.id}>
                {showTimeDivider(prev?.time ?? "", m.time) && <ChatTimeDivider value={m.time} />}
                <MessageRow m={m} onBot={onBot} continued={continued} runEnd={runEnd} />
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ---------- quiet panels: tasks / disputes / replay / budget ----------

// Orca-style task board: state-machine status + last real activity per
// task, decision gates pinned on top, parallel tasks compared side by
// side, and per-task branch / worktree / filesModified / diff. Fields the
// data source has not provided read 数据源未接 — never invented.
function TaskFields({ t, now }: { t: Task; now: number }) {
  const [selected,setSelected]=useState("");
  const rows: { label: string; value: string; mono?: boolean }[] = [
    { label: "现在怎样", value: plainTaskSentence(t, now) },
    {
      label: "最后动静",
      value: t.lastActivityAt
        ? `${clockText(t.lastActivityAt)} · ${activityText(t, now)}`
        : "无活动记录",
    },
    { label: "分支", value: t.branch || "暂无", mono: !!t.branch },
    { label: "单独的工作间", value: t.worktree || "暂无", mono: !!t.worktree },
    {
      label: "改过的文件",
      value:
        t.filesModified.length > 0
          ? `${t.filesModified.length} 个文件`
          : "暂无",
    },
    { label: "改动大概", value: t.diffSummary || "暂无" },
    { label: "预览", value: t.previewUrl || "暂无", mono: !!t.previewUrl },
  ];
  return (
    <div className="space-y-1.5">
      {rows.slice(0,2).map(r=><DetailLine key={r.label} label={r.label} value={r.value}/>)}
      <div className="grp p-3 space-y-2" aria-label="任务详情"><div className="flex justify-between"><b>详情</b><span className="wx3-meta">{rows.slice(2).filter(r=>r.value!=="暂无").length}/5 项有记录</span></div><div className="grid grid-cols-2 gap-2">{rows.slice(2).map(r=><button type="button" key={r.label} aria-pressed={selected===r.label} onClick={()=>setSelected(r.label)} className="min-h-[48px] border border-[var(--border)] rounded-lg p-2 text-left text-sm"><span style={{color:r.value==="暂无"?"var(--dim)":"var(--accent)"}}>{r.value==="暂无"?"○":"●"}</span> {r.label}</button>)}</div></div><BottomSheet open={!!selected} title={selected||"技术证据"} onClose={()=>setSelected("")}><div className="space-y-3"><p className="break-all">{rows.find(r=>r.label===selected)?.value}</p>{selected==="改过的文件"&&t.filesModified.map((f,i)=><CopyPathRow key={`${f}-${i}`} path={f}/>)}{rows.find(r=>r.label===selected)?.mono&&<CopyPathRow path={rows.find(r=>r.label===selected)!.value}/>}</div></BottomSheet>
      {taskStale(t, now) && (
        <p className="text-sm font-medium text-[var(--amber)]">
          记着在做，但{t.lastActivityAt ? "最后动静已超过半小时" : "一直没有动静记录"}
          ，可能卡住，我没把它算成正在做。
        </p>
      )}
      {t.statusNote && (
        <div>
          <p className="text-[15px] font-medium text-[var(--text)]">备注</p>
          <ExpandableText text={t.statusNote} />
        </div>
      )}
    </div>
  );
}

// ---------- Orca composition (≥60%): worktree cards, pane tabs, ----------
// ---------- orchestration, decision gates ----------
// Layout language follows Orca (worktree sidebar + status dots, pane tabs
// for terminal/diff/browser, orchestration Run/Task/decision gates,
// pinned + waiting-on-you). On a phone the split panes become single-
// column tab switches. Fields Orca has not fed yet （分支/worktree/diff/
// 预览） read 数据源未接 — never invented. Retained own 35%: budget,
// thinking routes, two-way 传话， rice-yellow + white.

const waitingLabel = (t: Task, now: number): string =>
  taskStale(t, now)
    ? "可能卡住"
    : t.status === "待拍板"
      ? "等你拍板"
      : t.status === "VERIFYING"
        ? "等验收"
        : t.status === "停滞/待输入"
          ? "停住等补充"
          : STATUS_LABEL[t.status];

function OrcaSourceLine({ snap }: { snap: Snapshot }) {
  const now = useNow(60000);
  const readMs = parseTime(snap.orca.readAt);
  const age = readMs !== null ? now - readMs : null;
  const expired = age !== null && age > 30 * 60 * 1000;
  const live = snap.orca.connected && !expired && snap.orca.serverRunning === true;
  return (
    <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-[var(--dim)]">
      <span
        aria-hidden="true"
        className="h-2 w-2 shrink-0 rounded-full"
        style={{ background: live ? "var(--green)" : "var(--faint)" }}
      />
      <span className={expired ? "text-[var(--faint)]" : ""}>
        
        {!snap.orca.connected
          ? " · 分支、工作间、改动、预览暂无"
          : expired
            ? ` · 数据已过期（停在 ${clockText(snap.orca.readAt)}，${ageText(age ?? 0)}），暂未运行`
            : ` · Orca 已连接，里面有 ${snap.orca.tasks.length} 件活（聊天页能看）${age !== null ? ` · 数据 ${ageText(age)}` : ""}`}
      </span>
    </p>
  );
}

function TaskCard({
  snap,
  t,
  now,
  pinned,
  decided,
  onOpen,
  onPin,
}: {
  snap: Snapshot;
  t: Task;
  now: number;
  pinned: boolean;
  decided?: boolean;
  onOpen: (t: Task) => void;
  onPin: (t: Task) => void;
}) {
  const stale = taskStale(t, now);
  const waiting = (t.status === "待拍板" && !decided) || t.status === "VERIFYING" || stale;
  const lastMs = parseTime(t.lastActivityAt);
  void snap;
  return (
    <div className="obs-item flex items-stretch gap-1 rounded-[24px] bg-[var(--surface)] px-2">
      <button
        type="button"
        aria-label={`打开任务 ${plainTaskTitle(t)}`}
        onClick={() => onOpen(t)}
        className="flex min-h-[56px] min-w-0 flex-1 items-center gap-2.5 rounded-xl px-2 py-2 text-left hover:bg-[var(--surface-alt)]"
      >
        <StatusDot status={t.status} stale={stale} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[16px] font-semibold leading-6 text-[var(--text)]">
            {plainTaskTitle(t)}
          </span>
          <span className="block truncate text-sm leading-5 text-[var(--dim)]">
            {decided
              ? "你已经定了，等总指挥往下派。"
              : plainTaskSentence(t, now)}
          </span>
        </span>
        <span className="shrink-0 text-right">
          <span
            className={`block rounded-full px-2 py-0.5 text-xs font-medium ${
              waiting
                ? "bg-[var(--accent)] text-[var(--on-accent)]"
                : "bg-[var(--surface-alt)] text-[var(--dim)]"
            }`}
          >
            {decided ? "已定" : waitingLabel(t, now)}
          </span>
          {lastMs !== null && (
            <span className="mt-0.5 block text-xs tabular-nums text-[var(--faint)]">
              {ageText(now - lastMs)}
            </span>
          )}
        </span>
      </button>
      <button
        type="button"
        aria-label={pinned ? `取消置顶任务 ${plainTaskTitle(t)}` : `置顶任务 ${plainTaskTitle(t)}`}
        aria-pressed={pinned}
        onClick={() => onPin(t)}
        className={`grid w-11 shrink-0 place-items-center rounded-xl ${
          pinned ? "bg-[var(--accent)] text-[var(--on-accent)]" : "text-[var(--faint)] hover:bg-[var(--surface-alt)]"
        }`}
      >
        <Icon d={ICON.pin} size={17} />
      </button>
    </div>
  );
}

const PINNED_TASKS_KEY = "u05-pinned-tasks";
function usePinnedTasks(): [Set<string>, (t: Task) => void] {
  const [pinned, setPinned] = useState<Set<string>>(() => {
    try {
      const raw = localStorage.getItem(PINNED_TASKS_KEY);
      const list = raw ? (JSON.parse(raw) as unknown) : [];
      return new Set(Array.isArray(list) ? list.filter((x): x is string => typeof x === "string") : []);
    } catch {
      return new Set();
    }
  });
  const toggle = (t: Task) =>
    setPinned((cur) => {
      const next = new Set(cur);
      if (next.has(t.id)) next.delete(t.id);
      else next.add(t.id);
      try {
        localStorage.setItem(PINNED_TASKS_KEY, JSON.stringify([...next]));
      } catch {
        // storage unavailable: pin still holds for this session
      }
      return next;
    });
  return [pinned, toggle];
}

function TasksPage({
  snap,
  bots,
  chiefName,
  onOpenTask,
  onDecision,
}: {
  snap: Snapshot;
  bots: Bot[];
  chiefName: string;
  onOpenTask: (t: Task) => void;
  onDecision: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const [filter, setFilter] = useState<Status | "">("");
  const [query, setQuery] = useState("");
  const [showDone, setShowDone] = useState(false);
  const [pinned, togglePin] = usePinnedTasks();
  const counts = useMemo(() => {
    const c = new Map<Status, number>();
    for (const t of snap.tasks) c.set(t.status, (c.get(t.status) ?? 0) + 1);
    return c;
  }, [snap.tasks]);
  const done = counts.get("DONE") ?? 0;
  const { hidden: decidedHidden, decided } = useDecisionsCtx();
  const gates = waitingDecisionCount(snap, decidedHidden, decided, now);
  const running = snap.tasks.filter((t) => t.status === "RUNNING" && !taskStale(t, now)).length;
  const stuck =
    (counts.get("停滞/待输入") ?? 0) +
    (counts.get("BLOCKED") ?? 0) +
    (counts.get("FAILED") ?? 0) +
    snap.tasks.filter((t) => taskStale(t, now)).length;
  const q = query.trim().toLowerCase();
  const hasActiveFilter = filter !== "" || q !== "";
  const matches = (t: Task) =>
    (!filter ||
      (filter === "待拍板"
        ? t.status === "待拍板" && !decidedHidden.has(t.id)
        : t.status === filter)) &&
    (!q || `${t.id} ${t.title} ${t.owner} ${t.branch} ${t.worktree}`.toLowerCase().includes(q));
  const sortTasks = (list: Task[]) =>
    [...list].sort((a, b) => {
      const pa = pinned.has(a.id) ? 0 : 1;
      const pb = pinned.has(b.id) ? 0 : 1;
      if (pa !== pb) return pa - pb;
      const sa = BOARD_ORDER.indexOf(a.status);
      const sb = BOARD_ORDER.indexOf(b.status);
      if (sa !== sb) return sa - sb;
      return (parseTime(b.lastActivityAt) ?? 0) - (parseTime(a.lastActivityAt) ?? 0);
    });
  const pinnedList = sortTasks(snap.tasks.filter((t) => pinned.has(t.id) && matches(t)));
  const rest = sortTasks(snap.tasks.filter((t) => !pinned.has(t.id) && matches(t)));
  const activeList = rest.filter((t) => t.status !== "DONE");
  const doneList = rest.filter((t) => t.status === "DONE");
  const card = (t: Task) => (
    <TaskCard
      key={t.id}
      snap={snap}
      t={t}
      now={now}
      pinned={pinned.has(t.id)}
      decided={decidedHidden.has(t.id)}
      onOpen={onOpenTask}
      onPin={togglePin}
    />
  );

  return (
    <div>
      <div className="mb-3">
        <OrcaStatusCard snap={snap} />
      </div>
      <p className="flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-[15px] leading-6 text-[var(--text)]">
        <span className="tabular-nums">
          共 {snap.tasks.length} 件 · 做完 {done} 件
        </span>
        <span
          className="h-1 min-w-16 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"
          role="img"
          aria-label={`做完 ${done} 件，一共 ${snap.tasks.length} 件`}
        >
          <span
            className="bar-fill block h-full rounded-full bg-[var(--accent)]"
            style={{
              width: `${snap.tasks.length > 0 ? Math.round((done / snap.tasks.length) * 100) : 0}%`,
            }}
          />
        </span>
        <button
          type="button"
          onClick={onDecision}
          aria-label="打开待我定"
          className="flex min-h-[48px] items-center rounded-full px-2 font-medium text-[var(--accent)] hover:bg-[var(--surface-alt)]"
        >
          {gates} 件等你拍板
        </button>
        <span className="text-sm text-[var(--dim)]">
          {running} 件正在做 · {stuck} 件停滞或等前置
        </span>
      </p>
      <div className="mt-2"><DispositionCards snap={snap} bots={bots} chiefCn={displayName(chiefName)} /></div>
      <section aria-label="任务树" className="grp mb-3 mt-2 px-2 py-2.5">
        <TaskTree snap={snap} onOpenTask={onOpenTask} />
      </section>
      <div className="relative mt-1.5">
        <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--faint)]">
          <Icon d={ICON.search} size={16} />
        </span>
        <input
          type="search"
          aria-label="找任务"
          placeholder="找任务，或找负责的人"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="w-full rounded-[20px] bg-[var(--surface)] py-2.5 pl-9 pr-3 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)] md:text-sm"
        />
      </div>
      <div className="sticky top-0 z-10 mt-1.5 flex flex-wrap gap-1.5 bg-[var(--bg)] py-1.5">
        <button
          type="button"
          aria-pressed={filter === ""}
          onClick={() => setFilter("")}
          className={`min-h-[44px] shrink-0 whitespace-nowrap rounded-full px-3.5 py-1.5 text-sm font-medium ${
            filter === "" ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"
          }`}
        >
          未做完 {snap.tasks.length - done}
        </button>
        {BOARD_ORDER.filter((s) => (s === "待拍板" ? gates : counts.get(s) ?? 0) > 0).map((s) => (
          <button
            key={s}
            type="button"
            aria-pressed={filter === s}
            onClick={() => setFilter(filter === s ? "" : s)}
            className={`flex min-h-[44px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-3.5 py-1.5 text-sm font-medium ${
              filter === s ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"
            }`}
          >
            <StatusDot status={s} />
            {STATUS_LABEL[s]} {s === "待拍板" ? gates : counts.get(s)}
          </button>
        ))}
      </div>

      {pinnedList.length > 0 && (
        <section aria-label="置顶任务" className="mt-2">
          <h3 className="text-sm font-semibold text-[var(--dim)]">
            置顶 <span className="font-normal tabular-nums text-[var(--faint)]">{pinnedList.length}</span>
          </h3>
          <div className="mt-2 space-y-1.5">{pinnedList.map(card)}</div>
        </section>
      )}
      <section aria-label="任务列表" className="mt-3">
        <div className="space-y-1.5">{activeList.map(card)}</div>
        {activeList.length === 0 && pinnedList.length === 0 && doneList.length === 0 && (
          <div className="py-12 text-center">
            <p role="status" className="text-sm text-[var(--dim)]">
              {hasActiveFilter ? "当前筛选没有符合的任务。" : "没有符合的任务。"}
            </p>
            {hasActiveFilter && (
              <button
                type="button"
                aria-label="清除任务搜索和状态筛选"
                onClick={() => { setQuery(""); setFilter(""); }}
                className="mt-2 min-h-[44px] rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
              >
                清除筛选
              </button>
            )}
          </div>
        )}
        {doneList.length > 0 &&
          (filter === "DONE" || showDone ? (
            <div className="mt-2 space-y-1.5">{doneList.map(card)}</div>
          ) : (
            <button
              type="button"
              aria-expanded={false}
              onClick={() => setShowDone(true)}
              className="mt-3 flex min-h-[44px] w-full items-center justify-center gap-2 rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-sm font-medium text-[var(--dim)]"
            >
              已完成 {doneList.length} 个，展开
              <span aria-hidden="true">▾</span>
            </button>
          ))}
        {showDone && filter !== "DONE" && doneList.length > 0 && (
          <button
            type="button"
            aria-expanded={true}
            onClick={() => setShowDone(false)}
            className="mt-3 flex min-h-[44px] w-full items-center justify-center gap-2 rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-sm font-medium text-[var(--dim)]"
          >
            收起已完成
            <span aria-hidden="true">▴</span>
          </button>
        )}
      </section>
    </div>
  );
}

function TaskDetail({
  snap,
  task,
  onBot,
  onOpenTask,
  onBack,
  onDecide,
  onAnnotate,
  onTalk,
}: {
  snap: Snapshot;
  task: Task;
  onBot: (name: string) => void;
  onOpenTask: (t: Task) => void;
  onBack: () => void;
  onDecide: (t: Task) => void;
  onAnnotate: (t: Task, file: string, text: string) => void;
  onTalk: (t: Task) => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const [annotateFile, setAnnotateFile] = useState("");
  const [annotateText, setAnnotateText] = useState("");
  const [annotateError, setAnnotateError] = useState("");
  const t = task;
  const stale = taskStale(t, now);
  const related = useMemo(
    () => snap.messages.filter((m) => m.taskId === t.id),
    [snap.messages, t.id],
  );
  const ownerAgent = snap.agents.find((a) => a.legion === t.owner);
  const sendAnnotate = () => {
    const text = annotateText.trim();
    if (!text) {
      setAnnotateError("先写要改的地方再发。");
      return;
    }
    setAnnotateError("");
    onAnnotate(t, annotateFile, text);
  };

  const waitingYou = t.status === "待拍板";
  const fileBtn = (f: string) => (
    <button
      type="button"
      aria-pressed={annotateFile === f}
      onClick={() => setAnnotateFile(annotateFile === f ? "" : f)}
      className={`shrink-0 rounded-full px-3 py-1 text-[13px] ${
        annotateFile === f ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"
      }`}
    >
      {annotateFile === f ? "已选" : "说这个"}
    </button>
  );
  return (
    <div className="moment">
      <button
        type="button"
        onClick={onBack}
        className="max-md:hidden flex min-h-[44px] items-center gap-1 rounded-full px-2 text-[15px] text-[var(--dim)]"
      >
        <Icon d={ICON.back} size={18} />
        任务
      </button>

      {/* 帖子：谁、什么事、要你做什么 */}
      <article className="moment-post">
        <div className="flex items-start gap-3">
          <button type="button" aria-label={`打开 ${displayName(t.owner || "总指挥")} 的对话`} onClick={() => t.owner && onBot(t.owner)} className="shrink-0">
            <Avatar name={t.owner || "总指挥"} size={42} />
          </button>
          <div className="min-w-0 flex-1">
            <p className="flex items-baseline gap-2">
              <button type="button" onClick={() => t.owner && onBot(t.owner)} className="text-[15px] font-semibold text-[var(--text)]">
                {t.owner ? displayName(t.owner) : "还没人负责"}
              </button>
              <span className="text-[12px] text-[var(--faint)]">{activityText(t, now)}</span>
            </p>
            <h2 className="mt-1 break-words text-[17px] font-semibold leading-6 text-[var(--text)]">{plainTaskTitle(t)}</h2>
            <p className={`mt-1 text-[14px] leading-6 ${waitingYou || stale ? "text-[var(--text)]" : "text-[var(--dim)]"}`}>
              {waitingYou ? "要你拍板：同意就按这个做，不同意就先停。" : plainTaskSentence(t, now)}
            </p>
            {t.acceptance && (
              <div className="mt-1.5 text-[14px]">
                <ExpandableText text={cleanRecordText(t.acceptance)} />
              </div>
            )}
            {t.previewUrl && (
              <a href={t.previewUrl} target="_blank" rel="noreferrer" className="moment-link">
                <Icon d={ICON.chevRight} size={16} />
                打开预览看效果
              </a>
            )}
            {t.dependsOn.length > 0 && (
              <p className="mt-2 flex flex-wrap items-center gap-1.5 text-[13px] text-[var(--dim)]">
                先等：
                {t.dependsOn.map((d) => {
                  const dep = snap.tasks.find((x) => x.id === d);
                  return (
                    <button
                      key={d}
                      type="button"
                      disabled={!dep}
                      onClick={() => dep && onOpenTask(dep)}
                      className="rounded-full bg-[var(--surface-alt)] px-2.5 py-1 text-[13px] text-[var(--text)]"
                    >
                      {dep ? `${plainTaskTitle(dep)} · ${STATUS_LABEL[dep.status]}` : "还没登记的事"}
                    </button>
                  );
                })}
              </p>
            )}
            <div className="mt-3 flex gap-2">
              {waitingYou && (
                <button
                  type="button"
                  onClick={() => onDecide(t)}
                  className="flex min-h-[44px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 text-[15px] font-semibold text-[var(--on-accent)]"
                >
                  我来定
                </button>
              )}
              <button
                type="button"
                onClick={() => onTalk(t)}
                className="flex min-h-[44px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 text-[15px] font-medium text-[var(--text)]"
              >
                问总指挥
              </button>
            </div>
          </div>
        </div>

        {/* 评论区：进展一条条往下排 */}
        <div className="moment-comments">
          {t.evidence && (
            <div className="moment-c">
              <span className="moment-who">{t.owner ? displayName(t.owner) : "负责的人"}</span>
              <span className="text-[var(--faint)]">交了：</span>
              <ExpandableText text={cleanRecordText(t.evidence)} />
            </div>
          )}
          {related.map((m) => (
            <div key={m.id} className="moment-c">
              <button type="button" onClick={() => onBot(m.from)} className="moment-who">
                {displayName(m.from)}
              </button>
              {m.to && m.to !== m.from && (
                <>
                  <span className="text-[var(--faint)]"> 回复 </span>
                  <button type="button" onClick={() => onBot(m.to)} className="moment-who">
                    {displayName(m.to)}
                  </button>
                </>
              )}
              <span className="text-[var(--faint)]">：</span>
              <ExpandableText text={cleanRecordText(m.text)} />
              <span className="moment-time">{clockText(m.time)}</span>
            </div>
          ))}
          {ownerAgent?.thinking && (
            <div className="moment-c">
              <span className="moment-who">{displayName(t.owner)}</span>
              <span className="text-[var(--faint)]"> 正在想：</span>
              <ExpandableText text={ownerAgent.thinking} dim />
            </div>
          )}
          {!t.evidence && related.length === 0 && !ownerAgent?.thinking && (
            <p className="moment-c text-[var(--faint)]">还没有进展。</p>
          )}
          <form
            className="moment-reply"
            onSubmit={(e) => {
              e.preventDefault();
              sendAnnotate();
            }}
          >
            <input
              aria-label="对这件事说点什么"
              value={annotateText}
              onChange={(e) => {
                setAnnotateText(e.target.value);
                setAnnotateError("");
              }}
              placeholder={annotateFile ? `说说 ${annotateFile.split("/").pop()}…` : "说点什么，转给负责的人…"}
            />
            <button type="submit" disabled={!annotateText.trim()}>发送</button>
          </form>
          {annotateError && (
            <p role="alert" className="px-1 text-[13px] text-[var(--red)]">{annotateError}</p>
          )}
        </div>
      </article>

      {/* 技术细节：分支、工作间、文件、检查办法，平时收起 */}
      <details className="fold grp mt-3">
        <summary className="fold-head">技术细节</summary>
        <div className="space-y-3 px-4 pb-4 text-[13px]">
          <TaskFields t={t} now={now} />
          {t.testCommands.length > 0 && (
            <p className="break-all text-[var(--dim)]">检查办法：{t.testCommands.join("  ")}</p>
          )}
          {t.diffSummary && <ExpandableText text={t.diffSummary} dim />}
          {t.filesModified.length > 0 && (
            <div className="divide-y divide-[var(--border)]">
              {t.filesModified.map((f) => (
                <div key={f} className="flex items-center gap-2 py-1.5">
                  <span className="min-w-0 flex-1 break-all font-mono text-[12px] text-[var(--text)]">{f}</span>
                  {fileBtn(f)}
                </div>
              ))}
            </div>
          )}
          {t.writePaths.length > 0 && (
            <p className="break-all font-mono text-[12px] text-[var(--dim)]">能改的地方：{t.writePaths.join("  ")}</p>
          )}
        </div>
      </details>
    </div>
  );
}

function OrchestrationPage({
  snap,
  onBot,
  onOpenTask,
  onDecision,
  onFleet,
}: {
  snap: Snapshot;
  onBot: (name: string) => void;
  onOpenTask: (t: Task) => void;
  onDecision: () => void;
  onFleet: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const [compare, setCompare] = useState<string[]>([]);
  const done = snap.tasks.filter((t) => t.status === "DONE").length;
  const { hidden: decidedHidden } = useDecisionsCtx();
  const gates = openGates(snap.tasks, decidedHidden);
  const active = snap.tasks.filter((t) =>
    ["RUNNING", "VERIFYING", "MERGING", "READY", "停滞/待输入"].includes(t.status),
  );
  const withDeps = snap.tasks
    .filter((t) => t.dependsOn.length > 0)
    .sort((a, b) => {
      const da = a.status === "DONE" ? 1 : 0;
      const db = b.status === "DONE" ? 1 : 0;
      return da - db || BOARD_ORDER.indexOf(a.status) - BOARD_ORDER.indexOf(b.status);
    });
  const byId = new Map<string, Task>(snap.tasks.map((t) => [t.id, t]));
  const resolved = withDeps.filter(t => t.status === "DONE" || t.dependsOn.every(id => byId.get(id)?.status === "DONE"));
  const waiting = withDeps.filter(t => !resolved.includes(t));
  const compared = compare
    .map((id) => byId.get(id))
    .filter((t): t is Task => !!t);
  const toggleCompare = (id: string) =>
    setCompare((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id].slice(-4)));

  const dependencyRows = (items: Task[]) => (<div className="wx4-dep-list">
            {items.map((t) => {
              const deps = t.dependsOn.map((d) => byId.get(d)).filter((d): d is Task => !!d);
              const blockers = deps.filter((d) => d.status !== "DONE");
              const doneDeps = deps.filter((d) => d.status === "DONE");
              return (
                <div key={t.id} className={t.status === "DONE" ? "opacity-55" : ""}>
                  <p className="dep-up">先做完这些{doneDeps.length > 0 ? `（已解除 ${doneDeps.length} 条）` : ""}</p>
                  <div className="mt-1.5 space-y-2">
                    {deps.map((dep) => (
                      <button key={dep.id} type="button" onClick={() => onOpenTask(dep)}
                        aria-label={`前置任务 ${plainTaskTitle(dep)}，${STATUS_LABEL[dep.status]}`}
                        className={`dep-node flex min-h-[56px] w-full items-center gap-2.5 text-left ${dep.status === "DONE" ? "done" : "waiting"}`}>
                        <StatusDot status={dep.status} stale={taskStale(dep, now)} />
                        <span className="min-w-0 flex-1 text-[15px] font-semibold leading-5 text-[var(--text)]">{plainTaskTitle(dep)}</span>
                        <span className={`status-word ${dep.status === "DONE" ? "done" : "wait"}`}>{dep.status === "DONE" ? "已解除" : STATUS_LABEL[dep.status]}</span>
                      </button>
                    ))}
                    {deps.length === 0 && <p className="dep-node text-[14px] text-[var(--dim)]">前置还没登记</p>}
                  </div>
                  <div aria-hidden="true" className="dep-link" />
                  <div className="dep-down">
                    <p className="dep-up">等它的</p>
                    <button type="button" onClick={() => onOpenTask(t)}
                      aria-label={`等待中的任务 ${plainTaskTitle(t)}`}
                      className="dep-node mt-1.5 flex min-h-[60px] w-full items-center gap-2.5 text-left">
                      <StatusDot status={t.status} stale={taskStale(t, now)} />
                      <span className="min-w-0 flex-1">
                        <span className="block text-[16px] font-bold leading-6 text-[var(--text)]">{plainTaskTitle(t)}</span>
                        <span className="block text-[13px] leading-5 text-[var(--dim)]">
                          {waitingLabel(t, now)}{blockers.length > 0 && t.status !== "DONE" ? ` · 还差 ${blockers.length} 条线` : t.status === "DONE" ? " · 已做完" : " · 前置已齐"}
                        </span>
                      </span>
                      <span aria-hidden="true" className="text-[var(--faint)]">›</span>
                    </button>
                  </div>
                </div>
              );
            })}
</div>);

  return (
    <div>
      <OrcaSourceLine snap={snap} />
      <div className="wx4-dep-stats">
        <Plaque value={String(snap.tasks.length)} label="全部任务" />
        <Plaque value={String(active.length)} label="进行中" />
        <button type="button" onClick={onDecision} aria-label="打开决策页" className="text-left">
          <Plaque value={String(gates.length)} label="等你拍板" danger={gates.length > 0} />
        </button>
        <Plaque value={`${done}/${snap.tasks.length}`} label="任务完成" />
      </div>
      <div className="mt-3">
        <CapBar shown={done} total={snap.tasks.length} label="个任务已完成" />
      </div>
      <button
        type="button"
        onClick={onFleet}
        className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
      >
        所有人全景（所有人 · 任务 · 往来）
      </button>

      <section aria-label="依赖关系" className="mt-5">
        <h3 className="text-base font-semibold text-[var(--text)]">
          谁在等谁{" "}
          <span className="font-normal tabular-nums text-[var(--faint)]">{waiting.length} 件正在等待</span>
        </h3>
        {withDeps.length === 0 ? (
          <p className="py-3 text-sm text-[var(--dim)]">现在没有谁在等谁。</p>
        ) : (
          <div className="space-y-3 mt-3">
            {waiting.length ? dependencyRows(waiting) : <p className="text-sm text-[var(--dim)]">目前没有未解除的依赖。</p>}
            {resolved.length > 0 && <details className="grp wx4-disclosure"><summary className="px-3">已解除或完成的依赖（{resolved.length}）<span aria-hidden="true">›</span></summary><div className="px-3 pb-3">{dependencyRows(resolved)}</div></details>}

          </div>
        )}
      </section>

      <details className="fold grp mt-5" aria-label="对比几件在做的事">
        <summary className="fold-head">对比几件在做的事</summary>
        <div className="px-4 pb-4">
        <h3 className="text-base font-semibold text-[var(--text)]">
          
          <span className="font-normal tabular-nums text-[var(--faint)]">
            进行中 {active.length} · 已选 {compared.length}/4
          </span>
        </h3>
        {active.length === 0 ? (
          <p className="py-3 text-sm text-[var(--dim)]">现在没有进行中的任务。</p>
        ) : (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {active.map((t) => (
              <button
                key={t.id}
                type="button"
                aria-pressed={compare.includes(t.id)}
                aria-label={`对照 ${plainTaskTitle(t)}`}
                onClick={() => toggleCompare(t.id)}
                className={`flex min-h-[48px] max-w-full items-center gap-1.5 rounded-full px-3 py-1.5 text-left text-sm font-medium leading-5 ${
                  compare.includes(t.id)
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--dim)]"
                }`}
              >
                <StatusDot status={t.status} stale={taskStale(t, now)} />
                <span className="min-w-0 break-words">{plainTaskTitle(t)}</span>
                {waitingLabel(t, now)}
              </button>
            ))}
          </div>
        )}
        {compared.length >= 2 ? (
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            {compared.map((t) => (
              <div key={t.id} className="rounded-2xl bg-[var(--surface-alt)] p-3.5">
                <p className="flex flex-wrap items-center gap-2">
                  <StatusDot status={t.status} stale={taskStale(t, now)} />
                  <button
                    type="button"
                    onClick={() => onOpenTask(t)}
                    className="text-left text-[15px] font-semibold text-[var(--text)] hover:underline"
                  >
                    {plainTaskTitle(t)}
                  </button>
                  <span className="text-[13px] text-[var(--dim)]">{waitingLabel(t, now)}</span>
                </p>
                {t.owner && (
                  <p className="mt-1 text-[13px] text-[var(--dim)]">
                    负责{" "}
                    <button type="button" onClick={() => onBot(t.owner)} className="font-medium text-[var(--text)] hover:underline">
                      {displayName(t.owner)}
                    </button>
                  </p>
                )}
                <div className="mt-2">
                  <TaskFields t={t} now={now} />
                </div>
                {t.evidence && (
                  <div className="mt-2">
                    <p className="text-[15px] font-medium text-[var(--text)]">已经交出的</p>
                    <ExpandableText text={t.evidence} />
                  </div>
                )}
              </div>
            ))}
          </div>
        ) : (
          active.length > 0 && <p className="py-2 text-sm text-[var(--faint)]">选两个以上任务并排对照。</p>
        )}
        </div>
      </details>
    </div>
  );
}

function DecisionPage({
  snap,
  chiefName,
  unreplied,
  onBot,
  onOpenTask,
  onDecide,
  onChiefInbox,
}: {
  snap: Snapshot;
  chiefName: string;
  unreplied: number;
  onBot: (name: string) => void;
  onOpenTask: (t: Task) => void;
  onDecide: (t: Task) => void;
  onChiefInbox: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const now = useNow(30000);
  const { hidden: decidedHidden, decided } = useDecisionsCtx();
  const gates = openGates(snap.tasks, decidedHidden);
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  const orcaGates = snap.orca.gates.filter((g) => g.status !== "resolved");
  const verifying = snap.tasks.filter((t) => t.status === "VERIFYING");
  const stalled = snap.tasks.filter(
    (t) => t.status === "停滞/待输入" || taskStale(t, now),
  );
  const row = (t: Task, action?: ReactNode) => (
    <div key={t.id} className="obs-item py-3">
      <p className="flex flex-wrap items-center gap-2">
        <StatusDot status={t.status} stale={taskStale(t, now)} />
        <button
          type="button"
          onClick={() => onOpenTask(t)}
          className="min-w-0 text-left text-base font-medium text-[var(--text)] hover:underline"
        >
          {plainTaskTitle(t)}
        </button>
        <span className="rounded-full bg-[var(--accent)] px-2 py-0.5 text-xs font-medium text-[var(--on-accent)]">
          {waitingLabel(t, now)}
        </span>
        <span className="text-[13px] text-[var(--faint)]">{activityText(t, now)}</span>
        {t.owner && (
          <button type="button" onClick={() => onBot(t.owner)} className="text-[13px] text-[var(--dim)] hover:underline">
            {displayName(t.owner)}
          </button>
        )}
      </p>
      {t.acceptance && (
        <div className="mt-1.5">
          <ExpandableText text={t.acceptance} />
        </div>
      )}
      {t.evidence && (
        <div className="mt-1.5">
          <ExpandableText text={t.evidence} dim />
        </div>
      )}
      {action}
    </div>
  );

  return (
    <div>
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        <Plaque value={String(waiting)} label="等你拍板" danger={waiting > 0} />
        <Plaque value={String(verifying.length)} label="待验收" danger={verifying.length > 0} />
        <Plaque value={String(stalled.length)} label="停滞 / 可能卡住" danger={stalled.length > 0} />
        <button type="button" onClick={onChiefInbox} aria-label="打开传话" className="text-left">
          <Plaque value={String(unreplied)} label="传话待回复" danger={unreplied > 0} />
        </button>
      </div>

      <div className="mt-5 space-y-3">
        <ContextApprovalCards snap={snap} />
        <ApprovalCards snap={snap} chiefCn={chiefName} />
        <InfraDecisionCard snap={snap} />
        <QuotaAlertCards snap={snap} />
        {orcaGates.map((g) => (
          <OrcaGateCard key={g.id} gate={g} />
        ))}
      </div>

      <section aria-label="决策门" className="mt-5">
        <h3 className="text-base font-semibold text-[var(--text)]">
          决策门 <span className="font-normal tabular-nums text-[var(--faint)]">{gates.length}</span>
        </h3>
        {gates.length === 0 ? (
          <p className="py-3 text-sm text-[var(--dim)]">没有等你拍板的任务。</p>
        ) : (
          <div className="mt-1 divide-y divide-[var(--border)]">
            {gates.map((t) =>
              row(
                t,
                <div className="mt-2 flex flex-wrap gap-2">
                  <button
                    type="button"
                    onClick={() => onDecide(t)}
                    className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-base font-semibold text-[var(--on-accent)] sm:flex-none sm:px-6"
                  >
                    传话拍板
                  </button>
                  <button
                    type="button"
                    onClick={() => onOpenTask(t)}
                    className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-3 text-base font-medium text-[var(--text)] sm:flex-none sm:px-6"
                  >
                    看详情
                  </button>
                </div>,
              ),
            )}
          </div>
        )}
      </section>

      {verifying.length > 0 && (
        <section aria-label="待验收" className="mt-5">
          <h3 className="text-base font-semibold text-[var(--text)]">
            待验收 <span className="font-normal tabular-nums text-[var(--faint)]">{verifying.length}</span>
          </h3>
          <div className="mt-1 divide-y divide-[var(--border)]">{verifying.map((t) => row(t))}</div>
        </section>
      )}

      {stalled.length > 0 && (
        <section aria-label="停滞与可能卡住" className="mt-5">
          <h3 className="text-base font-semibold text-[var(--text)]">
            停滞 / 可能卡住{" "}
            <span className="font-normal tabular-nums text-[var(--faint)]">{stalled.length}</span>
          </h3>
          <p className="mt-0.5 text-[13px] text-[var(--dim)]">
            记着在做、但超过 10 分钟没动静的，按可能卡住算；超 30 分钟是旧记录。
          </p>
          <div className="mt-1 divide-y divide-[var(--border)]">{stalled.map((t) => row(t))}</div>
        </section>
      )}
    </div>
  );
}


// ---------- phone-first chat surfaces ----------
// On a phone the console reads like a chat: one plain sentence per task,
// decisions as tappable options in the feed, big touch targets, and the
// Orca details (branch / worktree / diff / preview) folded inside each
// card until tapped. Desktop keeps the complex views above.

function plainTaskSentence(t: Task, now: number): string {
  const ms = parseTime(t.lastActivityAt);
  const ago = ms !== null ? ageText(now - ms) : "";
  if (taskStale(t, now))
    return ms !== null
      ? `记着在做，但最后动静是${ago}，可能卡住了。`
      : "记着在做，但一直没有动静记录，可能卡住了。";
  switch (t.status) {
    case "DONE":
      return "已经做完了。";
    case "RUNNING":
      return ago ? `正在做，最后动静是${ago}。` : "正在做。";
    case "MERGING":
      return "正在把做好的部分合到一起。";
    case "待拍板":
      return "停在这里，等你拍板才能往下走，不算卡住。";
    case "VERIFYING":
      return "做完了，等验收过关。";
    case "BLOCKED":
      return "等汇合，要等前面的事做完，不算卡住。";
    case "READY":
      return "准备好了，还没派出去。";
    case "FAILED":
      return "没做成，需要看看怎么办。";
    case "待补登记":
      return "还差登记，没正式排上。";
    case "停滞/待输入":
      return "停住了，等补充信息。";
    case "CANCELLED":
      return "已经取消了，不再推进。";
  }
}

// Record text is full of codes and file paths. The phone feed shows a
// cleaned reading; the original stays in the detail views.
function cleanRecordText(text: string): string {
  return text
    // Numbers stay private: seat numbers, record codes and internal
    // workstation codes never reach her screen.
    .replace(/工位\s*\d+/g, "他")
    .replace(/编号\s*[A-Za-z0-9][A-Za-z0-9-]*/g, "这件事")
    .replace(/\b[A-Z]\d{2}[A-Z]\b/g, "这件事")
    .replace(/\b(?:U05|P1|K3)-[A-Za-z0-9-]+\b/g, "这件事")
    .replace(/\bK3\b/g, "表达内核")
    .replace(/\bU05\b/g, "工程")
    .replace(/\bEGI\b/g, "表达智能")
    .replace(/\bFAST\b/g, "")
    .replace(/\s{2,}/g, " ")
    .replace(/^\s*Done[:：]\s*/gim, "已做完：")
    .replace(/\d{4}-\d{2}-\d{2}T[\d:.]+Z?/g, "")
    .replace(/\bstatusNote\b/g, "备注")
    .replace(/\bpending\b/gi, "等待中")
    .replace(/\bworker_done\b/g, "交活")
    .replace(/\bfilesModified\b/g, "改过的文件")
    .replace(/[\w@./-]+\.(?:md|json|tsx?|jsx?|css|html|jsonl)\b/g, "一份记录文件")
    .replace(/\b[\w-]+(?:\/[\w.-]+)+\/?/g, "记录文件")
    .replace(/\bwork\/[\w./-]+/g, "记录文件")
    .replace(/\bDONE\b/g, "已做完")
    .replace(/\bREADY\b/g, "准备好待派")
    .replace(/\bBLOCKED\b/g, "等前面的事")
    .replace(/\bRUNNING\b/g, "正在做")
    .replace(/\bVERIFYING\b/g, "等验收")
    .replace(/\bMERGING\b/g, "正在合并")
    .replace(/\bFAILED\b/g, "没做成")
    .replace(/\bfeed\b/gi, "记录")
    .replace(/\bAgent\b/g, "干活的人")
    .replace(/\bdiff\b/gi, "改动")
    .replace(/\bworktree\b/gi, "工作间")
    .replace(/\bbranch\b/gi, "分支");
}
function plainTaskTitle(t: Task): string {
  // 施工09：不许大量「一件事」——标题无信息时从验收/备注/证据真实内容提取，
  // 还没有就「未命名任务」带编号，不虚构。原始名称编号在详情完整保留。
  const cleaned = /[\u4e00-\u9fff]/.test(t.title)
    ? cleanRecordText(t.title)
        .replace(/^[A-Za-z]{1,4}-?\d+[A-Za-z]?\s*[·:：-]\s*/, "")
        .replace(/\b[A-Z]\d{2}[A-Z]\b/g, "")
        .replace(/\bV\d+\b/g, "新版")
        .replace(/^这件事\s+/, "")
        .replace(/\bcomms\b/gi, "通信记录")
        .replace(/\bmodel\b/gi, "模型")
        .trim()
    : "";
  if (cleaned && !/^(一件事|这件事|任务|未命名)$/.test(cleaned)) return cleaned;
  for (const src of [t.acceptance, t.statusNote, t.evidence]) {
    const first = cleanRecordText(src ?? "").split(/[；。\n]/)[0]?.trim();
    if (first && /[\u4e00-\u9fff]/.test(first) && first.length >= 4)
      return first.length > 42 ? `${first.slice(0, 42)}…` : first;
  }
  return `未命名任务${t.id ? ` · ${String(t.id).slice(0, 8)}` : ""}`;
}

type TaskGroup = "gate" | "running" | "stuck" | "verify" | "waiting" | "done";
function taskGroup(t: Task, now: number): TaskGroup {
  if (t.status === "待拍板") return "gate";
  if (t.status === "DONE" || t.status === "CANCELLED") return "done";
  if (t.status === "VERIFYING") return "verify";
  if (taskStale(t, now) || t.status === "停滞/待输入" || t.status === "FAILED")
    return "stuck";
  if (t.status === "RUNNING" || t.status === "MERGING") return "running";
  return "waiting";
}

function DecisionOptionCard({
  t,
  now,
  chiefName,
  onChoose,
  onUndo,
  onWriteOwn,
  onOpen,
}: {
  t: Task;
  now: number;
  chiefName: string;
  onChoose: (t: Task, option: string) => Promise<void>;
  onUndo: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpen: (t: Task) => void;
}) {
  const { displayName } = usePrefsCtx();
  const { justDecided } = useDecisionsCtx();
  const [sending, setSending] = useState("");
  const [pendingChoice,setPendingChoice]=useState("");
  const [sent, setSent] = useState(justDecided[t.id] ?? "");
  const [undoing, setUndoing] = useState(false);
  const [error, setError] = useState("");
  const [showDetail, setShowDetail] = useState(false);
  // One tap decides and saves; no second 发送 button to miss.
  const choose = async (option: string) => {
    if (sending || sent) return false;
    setSending(option);
    setError("");
    try {
      await onChoose(t, option);
      setSent(option);
      return true;
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。再点一次。`,
      );
      return false;
    } finally {
      setSending("");
    }
  };
  const undo = async () => {
    if (!sent || undoing) return;
    setUndoing(true);
    setError("");
    try {
      await onUndo(t, sent);
      setSent("");
    } catch (e) {
      setError(
        `撤销没成：${e instanceof Error ? e.message : "网络或服务异常"}。决定还在。`,
      );
    } finally {
      setUndoing(false);
    }
  };
  // Approval/question card (Agent HUD design): approve / reject / hold,
  // answer the question inline, or jump back into the conversation.
  // Stored option values stay the recorded ones the refresh reads.
  const options = [
    { value: "就按这个做", label: "批准 · 就按这个做" },
    { value: "先别做", label: "拒绝 · 先别做" },
    { value: "先放着，我再想想", label: "先放着，我再想想" },
  ];
  const [answer, setAnswer] = useState("");
  const [more, setMore] = useState(false);
  // 后果预览：手指碰到/聚焦选项先展开「点了会怎样」，不改变点选流程。
  const [preview, setPreview] = useState("");
  const effectOf = (v: string) =>
    v === "就按这个做"
      ? "点了会怎样：先核对一次，确认后存好并发给总指挥，他按这个接着干。"
      : v === "先别做"
        ? "点了会怎样：先核对一次，确认后这件事停下，他换办法或等指示。"
        : "点了会怎样：先核对一次，确认后先搁置，其他活不受影响，你想好了再定。";
  const quick = options.slice(0, 2);
  const rest = options.slice(2);
  return (
    <div className="decision-card approve-card obs-item bg-[var(--surface)] ring-1 ring-[var(--accent)]">
      <div className="flex items-center gap-2.5">
        <Avatar name={chiefName} chief size={36} />
        <p className="min-w-0 flex-1 text-[15px] font-semibold text-[var(--text)]">
          {t.owner ? `${displayName(t.owner)}在等你定` : "有件事等你定"}
        </p>
        <span className="shrink-0 text-[13px] tabular-nums text-[var(--faint)]">
          {activityText(t, now)}
        </span>
      </div>
      <p className="decision-kicker mt-3">{STATUS_LABEL[t.status] ?? t.status}</p>
      <p className="decision-title mt-1 text-[var(--text)]">
        {plainTaskTitle(t)}
      </p>
      {t.acceptance && plainTaskTitle(t) !== cleanRecordText(t.acceptance).split(/[；。]/)[0]?.trim() && (
        <div className="decision-advice mt-3">
          <p className="text-[12px] font-bold tracking-wide text-[var(--accent)]">建议依据 · 要做到什么样</p>
          <div className="mt-1"><ExpandableText text={cleanRecordText(t.acceptance)} /></div>
        </div>
      )}
      {sent ? (
        <div className="mt-3 rounded-2xl bg-[var(--surface-alt)] px-4 py-3">
          <p className="text-[15px] font-medium text-[var(--text)]">
            已定：{sent}。存好了，也发给总指挥了，这张卡马上消失。
          </p>
          <button
            type="button"
            aria-label={`撤销决定：${sent}（${plainTaskTitle(t)}）`}
            disabled={undoing}
            onClick={() => void undo()}
            className="approve-act mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-60"
          >
            {undoing ? "撤销中…" : "点错了，撤销"}
          </button>
          {error && (
            <p role="alert" className="mt-2 text-sm text-[var(--red)]">
              {error}
            </p>
          )}
        </div>
      ) : (
        <>
          <div className="mt-3 flex gap-2">
            {quick.map((option) => (
              <button
                key={option.value}
                type="button"
                aria-label={`决定：${option.label}（${plainTaskTitle(t)}）`}
                disabled={!!sending}
                onClick={() => setPendingChoice(option.value)}
                onFocus={() => setPreview(effectOf(option.value))}
                onMouseEnter={() => setPreview(effectOf(option.value))}
                onTouchStart={() => setPreview(effectOf(option.value))}
                className={`approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full px-5 py-3 text-center text-[16px] font-medium disabled:opacity-60 ${
                  sending === option.value
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : option.value === "就按这个做"
                      ? "bg-[var(--accent)] text-[var(--on-accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}
              >
                {sending === option.value ? "保存中…" : option.value === "就按这个做" ? "批准" : "先别做"}
              </button>
            ))}
          </div>
          <div className={`approve-consequence ${preview ? "open" : ""}`} aria-live="polite">
            <div className="approve-consequence-inner">
              <p className="text-[13px] leading-5 text-[var(--dim)]">{preview}</p>
            </div>
          </div>
          <button
            type="button"
            aria-expanded={more}
            onClick={() => setMore((v) => !v)}
            className="mt-1 flex min-h-[48px] w-full items-center justify-start gap-1 text-[14px] font-medium text-[var(--dim)]"
          >
            {more ? "收起" : "其他回答"}
            <span aria-hidden="true" className={`chevron ${more ? "open" : ""}`}>▾</span>
          </button>
          <div className={`approve-expand ${more ? "open" : ""}`} aria-hidden={!more} inert={!more}>
          <div className="approve-expand-inner obs-item space-y-2">
            {rest.map((option) => (
              <button
                key={option.value}
                type="button"
                aria-label={`决定：${option.label}（${plainTaskTitle(t)}）`}
                disabled={!!sending}
                onClick={() => setPendingChoice(option.value)}
                onFocus={() => setPreview(effectOf(option.value))}
                onMouseEnter={() => setPreview(effectOf(option.value))}
                onTouchStart={() => setPreview(effectOf(option.value))}
                className={`approve-act flex min-h-[56px] w-full items-center justify-center rounded-full px-5 py-3 text-center text-[16px] font-medium disabled:opacity-60 ${
                  sending === option.value
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : option.value === "就按这个做"
                      ? "bg-[var(--accent)] text-[var(--on-accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}
              >
                {sending === option.value ? `${option.label}（保存中…）` : option.label}
              </button>
            ))}
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const v = answer.trim();
                if (!v) return;
                setPendingChoice(`我的回答：${v}`);
              }}
              className="flex gap-1.5"
            >
              <input
                type="text"
                aria-label={`回答提问（${plainTaskTitle(t)}）`}
                placeholder="直接回答这个问题…"
                value={answer}
                onChange={(e) => setAnswer(e.target.value)}
                className="min-h-[52px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
              />
              <button
                type="submit"
                aria-label={`提交回答（${plainTaskTitle(t)}）`}
                disabled={!!sending || !answer.trim()}
                className="approve-act flex min-h-[52px] shrink-0 items-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
              >
                回答
              </button>
            </form>
            <button
              type="button"
              aria-label={`回会话里聊这件事（${plainTaskTitle(t)}）`}
              disabled={!!sending}
              onClick={() => onWriteOwn(t)}
              className="approve-act flex min-h-[56px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-5 py-3 text-center text-[16px] font-medium text-[var(--dim)] ring-1 ring-[var(--border)] disabled:opacity-60"
            >
              回会话里聊这件事…
            </button>
          </div>
          </div>
          {error && (
            <p role="alert" className="mt-2 text-sm text-[var(--red)]">
              {error}
            </p>
          )}
        </>
      )}
      <button
        type="button"
        aria-expanded={showDetail}
        aria-label={`${showDetail ? "收起" : "看看"}这件事的细节：${plainTaskTitle(t)}`}
        onClick={() => setShowDetail((v) => !v)}
        className="mt-1 flex min-h-[48px] w-full items-center px-1 text-[15px] font-medium text-[var(--dim)] underline-offset-2 hover:underline"
      >
        {showDetail ? "收起细节" : "看细节"}
      </button>
      {pendingChoice && <HomeSubpage title="核对任务决定" nested onClose={()=>{if(!sending)setPendingChoice("")}}><section className="grp p-4 space-y-3"><p className="font-semibold">{plainTaskTitle(t)}</p><p>拟提交：{pendingChoice}</p><p className="wx3-meta">{t.owner?`负责人：${displayName(t.owner)}`:"负责人未记录"}</p>{t.acceptance&&<MarkdownText text={cleanRecordText(t.acceptance)}/>}{t.evidence&&<MarkdownText text={cleanRecordText(t.evidence)}/>}<button type="button" disabled={!!sending||!!sent} className="approve-act min-h-[48px] w-full rounded-xl bg-[var(--accent)] text-[var(--on-accent)]" onClick={async()=>{if(await choose(pendingChoice))setPendingChoice("")}}>确认提交决定</button>{error&&<p role="alert">{error}</p>}</section></HomeSubpage>}
      <div className={`approve-expand ${showDetail ? "open" : ""}`} aria-hidden={!showDetail} inert={!showDetail}>
          <div className="approve-expand-inner obs-item space-y-2 border-t border-[var(--border)] pt-3 text-[15px] leading-6 text-[var(--dim)]">
            {t.acceptance && <p>要定的是：{cleanRecordText(t.acceptance)}</p>}
            {t.evidence && <p>已经做到哪了：{cleanRecordText(t.evidence)}</p>}
            <button
              type="button"
              aria-label={`打开完整页：${plainTaskTitle(t)}`}
              onClick={() => onOpen(t)}
              className="approve-act flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
            >
              打开完整页
            </button>
          </div>
      </div>
    </div>
  );
}

function TaskChatCard({
  snap,
  t,
  now,
  decided,
  onOpen,
  onTalk,
}: {
  snap: Snapshot;
  t: Task;
  now: number;
  decided?: boolean;
  onOpen: (t: Task) => void;
  onTalk: (t: Task) => void;
}) {
  const [open, setOpen] = useState(false);
  const stale = taskStale(t, now);
  const notConnected = "暂无";
  const detailRows: { label: string; value: string }[] = [
    { label: "谁在做", value: t.owner || "还没定" },
    ...(t.dependsOn.length > 0
      ? [
          {
            label: "等谁先做完",
            value: t.dependsOn
              .map((id) => snap.tasks.find((x) => x.id === id)?.title || id)
              .join("、"),
          },
        ]
      : []),
    ...(t.acceptance ? [{ label: "要做到什么样", value: cleanRecordText(t.acceptance) }] : []),
    ...(t.evidence ? [{ label: "已经交出的", value: cleanRecordText(t.evidence) }] : []),
    ...(t.statusNote ? [{ label: "备注", value: cleanRecordText(t.statusNote) }] : []),
    { label: "代码分支", value: t.branch || notConnected },
    { label: "单独的工作间", value: t.worktree || notConnected },
    {
      label: "改过的文件",
      value:
        t.filesModified.length > 0
          ? t.filesModified.join("、")
          : notConnected,
    },
    { label: "改动大概", value: t.diffSummary || notConnected },
    { label: "预览", value: t.previewUrl || notConnected },
    {
      label: "哪条线",
      value:
        LINES.find((l) => l.id === t.line)?.name ??
        "还没按线路登记",
    },
  ].filter((r) => r.value !== notConnected);
  // Compact row: title + one plain sentence + last activity. Owner,
  // branch, worktree, notes and the raw record live in the tap-open
  // detail, so a screen holds ten-plus tasks.
  const lastMs = parseTime(t.lastActivityAt);
  return (
    <div className="obs-item px-5">
      <button
        type="button"
        aria-expanded={open}
        aria-label={`${open ? "收起" : "看看"}细节：${plainTaskTitle(t)}`}
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-[68px] w-full items-center gap-3 py-3 text-left"
      >
        <StatusDot status={t.status} stale={stale} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[16px] font-semibold leading-6 text-[var(--text)]">
            {plainTaskTitle(t)}
          </span>
          <span className="block truncate text-sm leading-5 text-[var(--dim)]">
            {decided
              ? "你已经定了，等总指挥往下派。"
              : plainTaskSentence(t, now)}
          </span>
        </span>
        <span className="shrink-0 text-right">
          <span
            className={`block rounded-full px-2 py-0.5 text-xs font-medium ${
              (t.status === "待拍板" && !decided) || stale
                ? "bg-[var(--accent)] text-[var(--on-accent)]"
                : "bg-[var(--surface-alt)] text-[var(--dim)]"
            }`}
          >
            {decided ? "已定" : stale ? "可能卡住" : STATUS_LABEL[t.status]}
          </span>
          {lastMs !== null && (
            <span className="mt-0.5 block text-xs tabular-nums text-[var(--faint)]">
              {ageText(now - lastMs)}
            </span>
          )}
        </span>
        <span aria-hidden="true" className={`chevron shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}>
          ▾
        </span>
      </button>
      {open && (
        <div className="obs-item space-y-2 border-t border-[var(--border)] pb-4 pt-3">
          {detailRows.map((r) => (
            <p key={r.label} className="text-[15px] leading-6">
              <span className="text-[var(--faint)]">{r.label}：</span>
              <span className="break-words text-[var(--text)]">{r.value}</span>
            </p>
          ))}
          {!snap.orca.connected && (
            <p className="text-sm leading-6 text-[var(--dim)]">
              分支、工作间、改动暂无记录。
            </p>
          )}
          <div className="flex gap-2 pt-1">
            <button
              type="button"
              aria-label={`问总指挥这件事：${plainTaskTitle(t)}`}
              onClick={() => onTalk(t)}
              className="flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-3 py-2 text-sm font-semibold text-[var(--accent)]"
            >
              问总指挥
            </button>
            <button
              type="button"
              aria-label={`打开完整页：${plainTaskTitle(t)}`}
              onClick={() => onOpen(t)}
              className="flex min-h-[48px] flex-1 items-center justify-center rounded-xl bg-[var(--surface-alt)] px-3 py-2 text-sm font-medium text-[var(--text)]"
            >
              打开完整页
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

// ---------- Orca in the chat feed ----------
// Orca's own tasks as chat cards: status in plain words, branch and
// worktree, files it changed, and its report folded to a summary.
// Values are Orca's recorded ones; absent stays absent.
type OrcaTask = Snapshot["orca"]["tasks"][number];
type OrcaGate = Snapshot["orca"]["gates"][number];

const ORCA_STATUS_LABEL: Record<string, string> = {
  completed: "已做完",
  succeeded: "已做完",
  running: "正在做",
  dispatched: "已派出去",
  pending: "还没开始",
  queued: "排队等着",
  failed: "没做成",
  cancelled: "已取消",
  blocked: "卡住了",
};
const orcaStatusLabel = (s: string) =>
  ORCA_STATUS_LABEL[s] ??
  (s ? `状态没认出来（Orca 记的是 ${s}）` : "状态未记录");

function OrcaTaskCard({ t }: { t: OrcaTask }) {
  const [open, setOpen] = useState(false); const [tab,setTab]=useState("task"); const [filter,setFilter]=useState("");
  const done = t.status === "completed" || t.outcome === "succeeded";
  return (
    <div className="obs-item rounded-[24px] bg-[var(--surface)] px-4 py-3">
      <div className="flex items-start gap-2.5">
        <span className="mt-2">
          <span
            aria-hidden="true"
            className={`block h-2 w-2 rounded-full ${done ? "" : "live-dot"}`}
            style={{ background: done ? "var(--faint)" : "var(--green)" }}
          />
        </span>
        <div className="min-w-0 flex-1">
          <p className="line-clamp-2 text-[15px] font-semibold leading-5 text-[var(--text)]">
            {t.title || "Orca 里的活"}
          </p>
          <p className="mt-0.5 text-sm leading-5 text-[var(--dim)]">
            {orcaStatusLabel(t.outcome || t.status)}
            {t.completedAt ? ` · ${clockText(t.completedAt)} 交的活` : ""}
            {t.updatedAt && !t.completedAt ? ` · 最后动静 ${clockText(t.updatedAt)}` : ""}
          </p>
        </div>
        <span className="shrink-0 rounded-full bg-[var(--surface-alt)] px-2.5 py-1 text-[13px] font-medium text-[var(--dim)]">
          Orca
        </span>
      </div>
      {(t.subject || t.branch || t.worktree || t.spec || t.body || t.diffText || t.filesModified.length > 0) && (
        <>
          <button
            type="button"
            aria-expanded={open}
            aria-label={`${open ? "收起" : "看看"} Orca 这件活的细节：${t.title}`}
            onClick={() => setOpen((v) => !v)}
            className="mt-2 flex min-h-[44px] w-full items-center justify-center rounded-xl bg-[var(--surface-alt)] px-3 py-2 text-sm font-medium text-[var(--text)]"
          >
            {open ? "收起细节" : "看看细节（派的活和回报）"}
          </button>
          {open && (
            <HomeSubpage title={t.title||"Orca 任务详情"} nested onClose={()=>setOpen(false)}><ApprovedTabs label="Orca 任务详情分类" value={tab} onChange={setTab} items={[{id:"task",label:"任务"},{id:"files",label:"文件"},{id:"diff",label:"差异"}]}/><div className="grp p-4 space-y-3">{tab==="task"&&<>
      {t.subject && (
        <div className="mt-2.5">
          <ExpandableText text={cleanRecordText(t.subject)} />
        </div>
      )}
      {(t.branch || t.worktree) && (
        <p className="mt-2 break-words text-sm leading-6 text-[var(--dim)]">
          {t.branch && (
            <>
              分支 <span className="font-medium text-[var(--text)]">{t.branch}</span>
            </>
          )}
          {t.branch && t.worktree ? " · " : ""}
          {t.worktree && <>单独的工作间 {t.worktree}</>}
        </p>
      )}
      </>}{tab==="files"&&<>
      <input aria-label="筛选改动文件" placeholder="搜索文件名" value={filter} onChange={e=>setFilter(e.target.value)} className="w-full min-h-[44px] bg-[var(--surface-alt)] rounded-lg px-3"/>
      <p className="wx3-meta">{t.filesModified.filter(f=>f.toLowerCase().includes(filter.toLowerCase())).length} / {t.filesModified.length} 个文件</p>
      {t.filesModified.length > 0 && (
        <div className="mt-2.5">
          <p className="text-sm font-medium text-[var(--dim)]">
            改过的文件（{t.filesModified.length}）
          </p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {t.filesModified.filter(f=>f.toLowerCase().includes(filter.toLowerCase())).map((f) => (
              <span
                key={f}
                className="max-w-full break-all rounded-lg bg-[var(--surface-alt)] px-2.5 py-1.5 text-[13px] leading-5 text-[var(--text)]"
              >
                {f}
              </span>
            ))}
            {!open && t.filesModified.length > 6 && (
              <span className="rounded-lg px-1 py-1.5 text-[13px] text-[var(--faint)]">
                还有 {t.filesModified.length - 6} 个
              </span>
            )}
          </div>
        </div>
      )}
              </>}{tab==="task"&&<>{t.spec && (
                <div>
                  <p className="text-sm font-medium text-[var(--faint)]">派给它的活</p>
                  <ExpandableText text={cleanRecordText(t.spec)} />
                </div>
              )}
              {t.body && (
                <div>
                  <p className="text-sm font-medium text-[var(--faint)]">它的回报</p>
                  <ExpandableText text={cleanRecordText(t.body)} />
                </div>
              )}
              </>}{tab==="diff"&&<div>
                <p className="text-sm font-medium text-[var(--faint)]">
                  改动（diff）
                </p>
                {t.diffText ? (
                  <pre className="thin-scroll mt-1.5 overflow-auto rounded-xl bg-[var(--surface-alt)] p-3 text-[13px] leading-5 text-[var(--text)]">
                    {t.diffText}
                  </pre>
                ) : (
                  <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
                    工作间里现在没有没提交的改动，或者改动读不到。
                  </p>
                )}
              </div>}</div></HomeSubpage>
          )}
        </>
      )}
    </div>
  );
}

function OrcaGateCard({ gate }: { gate: OrcaGate }) {
  const { hidden, justDecided, decide, undo } = useDecisionsCtx();
  const key = orcaDecisionKey(gate.id);
  const [sending, setSending] = useState("");
  const [error, setError] = useState("");
  const chosen = justDecided[key] ?? "";
  if (!chosen && orcaGateDecided(gate, hidden)) return null;
  const choose = async (option: string) => {
    if (sending || chosen) return;
    setSending(option);
    setError("");
    try {
      await decide({
        key,
        title: gate.question.slice(0, 200),
        option,
        messageText: `【Orca 等我定的事】${gate.question} 我的决定：${option}`,
      });
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。卡还在，再点一次。`,
      );
    } finally {
      setSending("");
    }
  };
  return (
    <div className="obs-item rounded-[24px] bg-[var(--surface)] ring-1 ring-[var(--accent)] px-4 py-3">
      <p className="text-[15px] font-semibold text-[var(--text)]">
        Orca 里有件事等你定
      </p>
      <div className="mt-1.5">
        <ExpandableText text={gate.question} />
      </div>
      {chosen ? (
        <DecidedRow
          option={chosen}
          onUndo={() =>
            undo({
              key,
              altKeys: [orcaAltKey(gate.question)],
              title: gate.question.slice(0, 200),
              option: chosen,
              messageText: `【Orca 等我定的事】${gate.question} 刚才点的「${chosen}」作废，我撤销了，等我重新定。`,
            })
          }
        />
      ) : (
        <div className="mt-3 space-y-2">
          {(gate.options.length > 0 ? gate.options : ["就按这个做", "先别做"]).map(
            (option) => (
              <button
                key={option}
                type="button"
                aria-label={`决定：${option}`}
                disabled={!!sending}
                onClick={() => void choose(option)}
                className="flex min-h-[52px] w-full items-center rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-left text-base font-medium text-[var(--text)] disabled:opacity-60"
              >
                {sending === option ? `${option}（保存中…）` : option}
              </button>
            ),
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </div>
  );
}

// ---------- sessions-live / cost-live 真数据上屏 ----------
// 直读数据目录的 sessions-live.json 与 cost-live.json（服务端合并
// 进快照）。没读到就明说还没读到，不显假数；数据时刻常显，超 30
// 分钟明标已过期。编号（sessionId 等）服务端已丢弃，不露给我。
const SESSION_AGENT_LABEL: Record<string, string> = {
  "claude-code": "Claude Code",
  qoder: "Qoder",
  "qoder-cn": "Qoder CN",
  codex: "Codex",
  opencode: "OpenCode",
  zcode: "ZCode",
};
const sessionAgentLabel = (a: string) => SESSION_AGENT_LABEL[a] ?? a;
const sessionStateLabel = (s: string) =>
  s === "running"
    ? "在干"
    : s === "waiting"
      ? "等你"
      : s === "idle"
        ? "闲着"
        : s === "error"
          ? "出错了"
          : s || "状态未记录";

function LiveFreshLine({ iso, label }: { iso: string; label: string }) {
  const now = useNow(30000);
  const ms = parseTime(iso);
  if (ms === null)
    return (
      <p className="text-[13px] leading-5 text-[var(--dim)]">
        {label}时刻未记录
      </p>
    );
  const age = now - ms;
  return (
    <p className="text-[13px] leading-5 tabular-nums text-[var(--dim)]">
      {label} {clockText(iso)} · {ageText(age)}
      {age > 30 * 60 * 1000 ? " · 已过期，下面的数可能不准" : ""}
    </p>
  );
}

// 谁在干页顶部：会话实时态 + 真上下文水位。有 context-live 就按
// 真水位一行一条（已归档折叠不占首屏，闲着的折叠靠后）；只有
// sessions-live 时明标水位未连接，只显示累计用量不冒充上下文。
function SessionsLiveCard({ snap }: { snap: Snapshot }) {
  const live = snap.sessionsLive;
  const ctx = snap.contextLive;
  const [sessionTab,setSessionTab]=useState("all"); const [sessionDetail,setSessionDetail]=useState<ReactNode>(null);
  if (!live.generatedAt && !ctx.generatedAt) {
    return (
      <section aria-label="会话实时态" className="grp px-5 py-4">
        <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
          暂无会话数据
        </p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          下面按活动记录统计人数。
        </p>
      </section>
    );
  }
  const stateSpan = (state: string) => (
    <span
      className={
        state === "running"
          ? "shrink-0 font-semibold text-[var(--green)]"
          : state === "waiting"
            ? "shrink-0 font-semibold text-[var(--amber)]"
            : state === "error"
              ? "shrink-0 font-semibold text-[var(--red)]"
              : "shrink-0 text-[var(--dim)]"
      }
    >
      {sessionStateLabel(state)}
    </span>
  );
  if (ctx.generatedAt) {
    const archived = ctx.sessions.filter((s) => s.action === "archived");
    const current = ctx.sessions.filter((s) => s.action !== "archived");
    const primary = current.filter(
      (s) =>
        s.state !== "idle" ||
        s.overLine ||
        s.action === "queued" ||
        s.action === "compact-pending" ||
        s.action === "compacting" ||
        s.action === "approval" ||
        s.action === "awaiting-approval",
    );
    const idle = current.filter((s) => !primary.includes(s));
    const running = current.filter((s) => s.state === "running").length;
    const over = current.filter((s) => s.overLine).length;
    const row = (s: ContextSession, i: number) => (
      <li
        key={`${s.agent}-${s.sessionId || s.title}-${i}`}
        className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 py-2 text-[14px] leading-5"
      >
        <span className="shrink-0 font-semibold text-[var(--text)]">
          {sessionAgentLabel(s.agent)}
        </span>
        <span className="min-w-0 flex-1 text-[var(--text)]">
          {s.title || "（没标题）"}
          {s.model ? (
            <span className="text-[var(--dim)]"> · {s.model}</span>
          ) : null}
        </span>
        {stateSpan(s.state)}
        {s.lastActivityAt && (
          <span className="shrink-0 tabular-nums text-[12px] text-[var(--dim)]">
            {listTimeLabel(s.lastActivityAt)}
          </span>
        )}
        <span className="w-full">
          <ContextWaterLine s={s} autoCompact={ctx.policy.autoCompact} /><button type="button" className="min-h-[44px] text-[var(--accent)] text-sm" onClick={()=>setSessionDetail(<><p>{sessionAgentLabel(s.agent)} · {s.title}</p><DetailLine label="状态" value={sessionStateLabel(s.state)}/><ContextWaterLine s={s} autoCompact={ctx.policy.autoCompact}/></>)}>会话详情 ›</button>
        </span>
      </li>
    );
    return (
      <section aria-label="会话实时态" className="grp px-5 py-4">
        <p className="text-[17px] font-bold leading-6 text-[var(--text)]">
          {current.length} 个会话 · {running} 在干
          {over > 0 ? ` · ${over} 过提醒线` : ""}
          {archived.length > 0 ? ` · ${archived.length} 已归档` : ""}
        </p>
        <div className="mt-1">
          <LiveFreshLine iso={ctx.generatedAt} label="水位数据" />
        </div>
        <ApprovedTabs label="会话状态" value={sessionTab} onChange={setSessionTab} items={[{id:"all",label:`全部 ${current.length+archived.length}`},{id:"running",label:`运行 ${running}`},{id:"waiting",label:`等待 ${current.filter(s=>s.state==="waiting").length}`},{id:"idle",label:`空闲 ${current.filter(s=>s.state==="idle").length}`},{id:"archived",label:`归档 ${archived.length}`},{id:"other",label:"其他"}]}/><ul className="grp-divide">{(sessionTab==="all"?[...primary,...idle,...archived]:sessionTab==="archived"?archived:current.filter(s=>sessionTab==="other"?!["running","waiting","idle"].includes(s.state):s.state===sessionTab)).map(row)}</ul><BottomSheet open={!!sessionDetail} title="会话详情" onClose={()=>setSessionDetail(null)}>{sessionDetail}</BottomSheet>
      </section>
    );
  }
  const active = live.sessions.filter((s) => s.state !== "idle");
  const idle = live.sessions.filter((s) => s.state === "idle");
  const row = (s: Snapshot["sessionsLive"]["sessions"][number], i: number) => (
    <li
      key={`${s.agent}-${s.title}-${i}`}
      className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 py-2 text-[14px] leading-5"
    >
      <span className="shrink-0 font-semibold text-[var(--text)]">
        {sessionAgentLabel(s.agent)}
      </span>
      <span className="min-w-0 flex-1 text-[var(--text)]">
        {s.title || "（没标题）"}
        {s.model ? (
          <span className="text-[var(--dim)]"> · {s.model}</span>
        ) : null}
      </span>
      {stateSpan(s.state)}
      {s.lastActivityAt && (
        <span className="shrink-0 tabular-nums text-[12px] text-[var(--dim)]">
          {listTimeLabel(s.lastActivityAt)}
        </span>
      )}
      <span className="w-full">
        <WaterLine total={s.tokens.total} /><button type="button" className="min-h-[44px] text-[var(--accent)] text-sm" onClick={()=>setSessionDetail(<><p>{sessionAgentLabel(s.agent)} · {s.title}</p><DetailLine label="状态" value={sessionStateLabel(s.state)}/><WaterLine total={s.tokens.total}/></>)}>会话详情 ›</button>
      </span>
    </li>
  );
  return (
    <section aria-label="会话实时态" className="grp px-5 py-4">
      <p className="text-[17px] font-bold leading-6 text-[var(--text)]">
        {live.counts.sessions} 个会话 · {live.counts.running} 在干 ·{" "}
        {live.counts.waiting} 等你
      </p>
      {live.byAgent.length > 0 && (
        <p className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
          {live.byAgent.map((b) => (
            <span key={b.agent}>
              {sessionAgentLabel(b.agent)} {b.count}
            </span>
          ))}
        </p>
      )}
      <div className="mt-1">
        <LiveFreshLine iso={live.generatedAt} label="会话数据" />
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--amber)]">
        上下文水位暂无数据，下面是会话累计用量。
      </p>
      <ApprovedTabs label="会话状态" value={sessionTab} onChange={setSessionTab} items={[{id:"all",label:`全部 ${live.sessions.length}`},{id:"running",label:`运行 ${live.sessions.filter(s=>s.state==="running").length}`},{id:"waiting",label:`等待 ${live.sessions.filter(s=>s.state==="waiting").length}`},{id:"idle",label:`空闲 ${idle.length}`},{id:"other",label:"其他"}]}/><ul className="grp-divide">{live.sessions.filter(s=>sessionTab==="all"||(sessionTab==="other"?!["running","waiting","idle"].includes(s.state):s.state===sessionTab)).map(row)}</ul><BottomSheet open={!!sessionDetail} title="会话详情" onClose={()=>setSessionDetail(null)}>{sessionDetail}</BottomSheet>
    </section>
  );
}

// 费用页：cost-live 按人真口径。真账有数按人列金额；真账为空如实
// 说按人费用还没账 + verdict 人话 + 活动量（明标活动量不等于
// 费用），不把活动量算成钱、不显假 0 元。
function CostLiveCard({ snap }: { snap: Snapshot }) {
  const live = snap.costLive;
  if (!live.generatedAt) {
    return (
      <section aria-label="按人费用" className="grp px-5 py-4">
        <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">
          按人费用
        </h3>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          暂无按人费用，下面是按模型费用。
        </p>
      </section>
    );
  }
  const topActivity = live.activity.byPerson.slice(0, 8);
  return (
    <section aria-label="按人费用" className="grp px-5 py-4">
      <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">
        "按人费用"
      </h3>
      <div className="mt-1">
        <LiveFreshLine iso={live.generatedAt} label="费用数据" />
      </div>
      {live.byPerson.length > 0 ? (
        <ul className="grp-divide mt-2 border-t border-[var(--border)]">
          {live.byPerson.map((p) => (
            <li
              key={p.name}
              className="flex items-baseline gap-x-2 py-2 text-[15px] leading-6"
            >
              <span className="min-w-0 flex-1 font-medium text-[var(--text)]">
                {p.name}
              </span>
              <span className="shrink-0 tabular-nums text-[var(--text)]">
                ${p.usd.toFixed(2)}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <>
          {live.verdict && (
            <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
              {live.verdict}
            </p>
          )}
          <p className="mt-1 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
            共 {live.ledgerRows} 笔 · 活动量共 {live.activity.totalMessages}{" "}
            条消息
          </p>
          {topActivity.length > 0 && (
            <ul className="grp-divide mt-2 border-t border-[var(--border)]">
              {topActivity.map((p) => (
                <li
                  key={p.name}
                  className="flex items-baseline gap-x-2 py-2 text-[15px] leading-6"
                >
                  <span className="min-w-0 flex-1 font-medium text-[var(--text)]">
                    {p.name}
                  </span>
                  <span className="shrink-0 tabular-nums text-[var(--dim)]">
                    {p.messages} 条消息
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </section>
  );
}

// Orca 状态卡（谁在干/任务页首屏）：六线真派活一行一线，中文名 +
// 状态 + 完成时刻，标读取时刻，过期明标。编号不露。
function OrcaStatusCard({ snap }: { snap: Snapshot }) {
  const now = useNow(30000);
  const orca = snap.orca;
  if (!orca.connected) return null;
  // 六线优先用 orca-live.json 的 sixLines 原样（名字/状态/完成时刻
  // 都是文件里的真值）；文件没读到才退回按任务推导。
  const liveRows = orca.sixLines.map((l) => ({
    id: l.line || l.name,
    name: l.name || l.line,
    done: l.status === "completed" || l.status === "succeeded",
    status: orcaStatusLabel(l.status),
    at: l.completedAt,
  }));
  const rows = liveRows.length > 0 ? liveRows : LINES.map((line) => {
    const lineTasks = orca.tasks.filter((t) => t.line === line.id);
    const done = lineTasks
      .filter((t) => t.status === "completed" || t.status === "succeeded")
      .sort(
        (a, b) =>
          (parseTime(b.completedAt) ?? 0) - (parseTime(a.completedAt) ?? 0),
      )[0];
    const latest = done ?? lineTasks[0];
    return {
      id: line.id,
      name: latest?.lineName || line.name,
      done: !!done,
      status: latest ? orcaStatusLabel(latest.status) : "还没派过活",
      at: done?.completedAt ?? "",
    };
  });
  const doneCount = rows.filter((r) => r.done).length;
  // 卡上的时刻/服务状态以 orca-live.json 为准（liveReadAt /
  // liveServerRunning），文件没读到才退回直读记录。
  const cardReadAt = orca.liveReadAt || orca.readAt;
  const cardServerRunning = orca.liveServerRunning ?? orca.serverRunning;
  const readMs = parseTime(cardReadAt);
  const stale = readMs !== null && now - readMs > 30 * 60 * 1000;
  const serverText =
    cardServerRunning === true
      ? "服务在跑"
      : cardServerRunning === false
        ? "服务没在跑，按需启停"
        : "服务状态未记录";
  const headline =
    doneCount === rows.length
      ? `派活通道六条线都通 · ${serverText}`
      : `派活通道 ${doneCount}/${rows.length} 条线已通 · ${serverText}`;
  const timeText = (iso: string) => {
    const ms = parseTime(iso);
    if (ms === null) return "";
    return new Date(ms).toLocaleTimeString("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false,
    });
  };
  return (
    <section aria-label="Orca 状态" className="grp px-5 py-4">
      <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span
          aria-hidden="true"
          className={`h-2.5 w-2.5 shrink-0 rounded-full ${cardServerRunning ? "bg-[var(--green)] live-dot" : "bg-[var(--faint)]"}`}
        />
        <span className="text-[16px] font-semibold leading-6 text-[var(--text)]">
          {headline}
        </span>
      </p>
      <ul className="mt-2 space-y-1">
        {rows.map((r) => (
          <li
            key={r.id}
            className="flex flex-wrap items-baseline gap-x-2 text-[15px] leading-6"
          >
            <span className="min-w-0 flex-1 font-medium text-[var(--text)]">
              {r.name}
            </span>
            <span className={r.done ? "text-[var(--green)]" : "text-[var(--dim)]"}>
              {r.done ? "已完成" : r.status}
            </span>
            {r.at && (
              <span className="tabular-nums text-[var(--dim)]">{timeText(r.at)}</span>
            )}
          </li>
        ))}
      </ul>
      <p className="mt-2 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
        {readMs !== null
          ? `通道状态读于 ${clockText(cardReadAt)} · ${ageText(now - readMs)}${stale ? " · 已过期，下面的状态可能不准" : ""}`
          : "通道状态读取时刻未记录"}
        {" · 这是统筹的派活通道, 不用你管"}
      </p>
    </section>
  );
}

// ---------- 多集群线路 / Orca 功能 / Git 标准 / 工程制度 ----------
// Institution (工程制度.md, 2026-12-14): six fixed lines, Orca as the
// execution layer, git standards visible, everything inside the chat
// feed as folded cards. Every number here is a real reading (task pool,
// Orca's own db, git itself); anything not connected says 未连接.
type GitRepo = Snapshot["git"]["repos"][number];

const LINES: {
  id: string;
  name: string;
  desc: string;
  gitKey: string;
  gitNote: string;
}[] = [
  {
    id: "main-project",
    name: "主线",
    desc: "游戏本体",
    gitKey: "main-project-copy",
    gitNote: "工作副本还不是 git 仓，建仓前按制度用文件租约加备份，建仓后再迁 Orca 的单独工作间。",
  },
  { id: "egi", name: "表达智能", desc: "模型自己创造交互", gitKey: "", gitNote: "" },
  { id: "k3", name: "表达内核", desc: "生成和传输的内核", gitKey: "", gitNote: "" },
  {
    id: "stream",
    name: "流式界面编译器",
    desc: "边生成边出界面，两边同时研发",
    gitKey: "",
    gitNote: "",
  },
  {
    id: "console",
    name: "工程控制台",
    desc: "你现在看的这个",
    gitKey: "console",
    gitNote: "控制台目录还不是 git 仓，改动靠构建和存档留底。",
  },
  {
    id: "infra",
    name: "基础设施",
    desc: "Orca、工具和通道",
    gitKey: "infra",
    gitNote: "",
  },
];

function FoldRow({
  title,
  badge,
  summary,
  children,
  page = false,
}: {
  title: string;
  badge?: string;
  summary: string;
  children: ReactNode;
  page?: boolean;
}) {
  const [open, setOpen] = useState(false);
  return (
    <div className="border-t border-[var(--border)] first:border-t-0">
      <button
        type="button"
        aria-expanded={open}
        aria-label={`${open ? "收起" : "点开看"}：${title}`}
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-[48px] w-full items-center gap-2 py-2 text-left"
      >
        <span className="min-w-0 flex-1">
          <span className="flex flex-wrap items-baseline gap-x-2">
            <span className="text-[15px] font-semibold leading-5 text-[var(--text)]">
              {title}
            </span>
            {badge && (
              <span className="rounded-full bg-[var(--surface-alt)] px-1.5 py-px text-xs font-medium text-[var(--dim)]">
                {badge}
              </span>
            )}
          </span>
          <span className="mt-0.5 block text-sm leading-5 text-[var(--dim)]">
            {summary}
          </span>
        </span>
        <span aria-hidden="true" className="shrink-0 text-[var(--faint)]">
          {page?"›":open ? "▴" : "▾"}
        </span>
      </button>
      {open && (page?<HomeSubpage title={title} nested onClose={()=>setOpen(false)}>{children}</HomeSubpage>:<div className="obs-item pb-3">{children}</div>)}
    </div>
  );
}

function DetailLine({ label, value }: { label: string; value: string }) {
  return (
    <p className="text-sm leading-5">
      <span className="text-[var(--faint)]">{label}：</span>
      <span className="break-words text-[var(--text)]">{value}</span>
    </p>
  );
}

function gitShort(repo: GitRepo | undefined): string {
  if (!repo) return "暂无";
  if (!repo.exists) return "目录读不到";
  if (!repo.isRepo) return "还不是 git 仓";
  const dirty =
    repo.dirty < 0
      ? "改动数读不到"
      : repo.dirty === 0
        ? "没有没提交的改动"
        : `${repo.dirty} 个文件改了还没提交`;
  return `git 仓，分支 ${repo.branch || "未记录"}，${dirty}`;
}

function LinesSection({
  snap,
  now,
  onOpenTask,
  onGoTasks,
}: {
  snap: Snapshot;
  now: number;
  onOpenTask: (t: Task) => void;
  onGoTasks: () => void;
}) {
  const [selected,setSelected]=useState("");
  const { hidden: decidedHidden } = useDecisionsCtx();
  const unassigned = snap.tasks.filter(
    (t) => !LINES.some((l) => l.id === t.line),
  );
  return (
    <section
      aria-label="六条线路"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">六条线路</h2>
      <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
        按工程制度，一条线一个集群：任务、分支、单独的工作间都归到线里。点开一条看它的任务和
        Git 状态。
      </p>
      <div className="mt-2">
        {LINES.map((line) => {
          const tasks = snap.tasks.filter((t) => t.line === line.id);
          const done = tasks.filter((t) => t.status === "DONE").length;
          const gates = openGates(tasks, decidedHidden).length;
          const running = tasks.filter(
            (t) => taskGroup(t, now) === "running",
          ).length;
          const repo = line.gitKey
            ? snap.git.repos.find((r) => r.key === line.gitKey)
            : undefined;
          const summary =
            tasks.length === 0
              ? `还没任务登记到这条线。${line.gitKey ? gitShort(repo) + "。" : "还没登记 git 仓。"}`
              : `${tasks.length} 件任务，做完 ${done} 件${running > 0 ? `，正在做 ${running} 件` : ""}${gates > 0 ? `，${gates} 件等你拍板` : ""}。${line.gitKey ? gitShort(repo) + "。" : ""}`;
          return (
            <div key={line.id} className="border-b border-[var(--border)] py-2"><button type="button" aria-label={`查看线路 ${line.name}`} onClick={()=>setSelected(line.id)} className="w-full min-h-[48px] text-left"><div className="flex items-center gap-2"><b className="min-w-0 flex-1">{line.name}</b><span className="tabular-nums text-sm">{done}/{tasks.length} · {tasks.length?Math.round(done/tasks.length*100)+"%":"无任务"}</span><span>›</span></div><div style={{height:7,margin:"6px 0",borderRadius:4,background:"var(--surface-alt)",overflow:"hidden"}}><div style={{height:"100%",width:`${tasks.length?done/tasks.length*100:0}%`,background:"var(--accent)",transition:"width .2s"}}/></div><p className="wx3-meta">{summary}</p></button>{selected===line.id&&<HomeSubpage title={line.name} onClose={()=>setSelected("")} nested><p>{line.desc}</p>
              <div className="space-y-1.5">
                <DetailLine
                  label="任务怎么起名"
                  value="按「线路-序号-短名」起名，编号只在内部用"
                />
                <DetailLine
                  label="分支怎么起名"
                  value="分支按「task/线路/序号-短名」起名，单独的工作间同名；做完合回主干或本线分支"
                />
                <DetailLine
                  label="Orca 里"
                  value="一条线一个 Run，Run 里任务带先后依赖，依赖没做完不派活"
                />
                {line.gitKey ? (
                  <>
                    <DetailLine
                      label="Git 状态"
                      value={
                        repo
                          ? `${repo.name}（${repo.pathLabel}）：${gitShort(repo)}`
                          : "暂无"
                      }
                    />
                    {repo?.isRepo && repo.lastCommit && (
                      <DetailLine label="最近一次提交" value={repo.lastCommit} />
                    )}
                    {line.gitNote && (
                      <DetailLine label="说明" value={line.gitNote} />
                    )}
                  </>
                ) : (
                  <DetailLine
                    label="Git 状态"
                    value="暂无仓库记录"
                  />
                )}
              </div>
              {tasks.length > 0 ? (
                <div className="mt-3 space-y-2">
                  {tasks.map((t) => (
                    <button
                      key={t.id}
                      type="button"
                      aria-label={`打开任务：${plainTaskTitle(t)}`}
                      onClick={() => onOpenTask(t)}
                      className="flex min-h-[48px] w-full items-center gap-2 rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-left"
                    >
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[15px] font-medium text-[var(--text)]">
                          {plainTaskTitle(t)}
                        </span>
                        <span className="block text-sm text-[var(--dim)]">
                          {plainTaskSentence(t, now)}
                        </span>
                      </span>
                      <span className="shrink-0 text-sm text-[var(--faint)]">
                        {STATUS_LABEL[t.status]}
                      </span>
                    </button>
                  ))}

                </div>
              ) : (
                <p className="mt-2 text-[15px] leading-6 text-[var(--dim)]">
                  暂无任务。
                </p>
              )}
            </HomeSubpage>}</div>
          );
        })}
        {unassigned.length > 0 && (
          <FoldRow
            title="还没分线的旧任务"
            badge={`${unassigned.length} 件`}
            summary={`${unassigned.length} 件任务还没分线。`}
          >
            <p className="text-[15px] leading-6 text-[var(--dim)]">
              这些任务都在任务页里，状态照常看。以后新派的活会登记到线，旧的由总指挥逐步补登记。
            </p>
            <button
              type="button"
              onClick={onGoTasks}
              className="mt-3 flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
            >
              看全部任务
            </button>
          </FoldRow>
        )}
      </div>
    </section>
  );
}

function ApprovedOrcaDetail({active,title,badge,summary,children}:{active:boolean;title:string;badge?:string;summary:string;children:ReactNode}){return <div hidden={!active} className="space-y-2 border-t border-[var(--border)] pt-3"><div className="flex items-center justify-between gap-2"><strong>{title}</strong><span className="text-xs text-[var(--dim)]">{badge}</span></div><p className="text-sm text-[var(--dim)]">{summary}</p>{children}</div>}
function OrcaFeaturesSection({
  snap,
  onCompose,
}: {
  snap: Snapshot;
  onCompose: (text: string) => void;
}) {
  const [section,setSection]=useState("0"); const [diffId,setDiffId]=useState("");
  const { hidden: decidedHidden } = useDecisionsCtx();
  const orca = snap.orca;
  const openGates = orca.gates.filter(
    (g) => g.status !== "resolved" && !orcaGateDecided(g, decidedHidden),
  ).length;
  const gitWorktrees = snap.git.repos.flatMap((r) =>
    r.worktrees.map((w) => ({ repo: r.name, ...w })),
  );
  // Orca's own task records carry their worktree even when the git
  // reading is older/absent; merge both, dedupe by path.
  const worktrees = [...gitWorktrees];
  for (const t of orca.tasks) {
    if (
      t.worktree &&
      !worktrees.some(
        (w) => w.pathLabel === t.worktree || t.worktree.endsWith(w.pathLabel.replace(/^~/, "")),
      )
    ) {
      worktrees.push({
        repo: "Orca",
        pathLabel: t.worktree,
        branch: t.branch,
        head: "",
        dirty: t.filesModified.length > 0 ? t.filesModified.length : -1,
      });
    }
  }
  const withDiff = orca.tasks.filter((t) => t.diffText);
  const previews = snap.tasks.filter((t) => t.previewUrl);
  const serverText =
    orca.serverRunning === true
      ? "Orca 服务现在开着"
      : orca.serverRunning === false
        ? "Orca 服务现在没开，这是正常的：按需启停，派活前才起，闲时不占内存"
        : "未连接";
  return (
    <section
      aria-label="Orca 功能"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">Orca 功能</h2>
      <p className="mt-1 text-sm leading-5 text-[var(--dim)]">
        {orca.connected
          ? `已连接${orca.readAt ? `，数据读于 ${clockText(orca.readAt)}` : ""}。${serverText}。`
          : "Orca 是干活的执行层，控制台是给你看的这一层。"}
      </p>
      <div className="mt-2 space-y-3"><ApprovedTabs label="Orca 工作视图" items={[{"id": "0", "label": "编排"}, {"id": "1", "label": "工作间"}, {"id": "2", "label": "差异"}, {"id": "3", "label": "终端"}, {"id": "4", "label": "预览"}, {"id": "5", "label": "状态"}]} value={section} onChange={setSection}/><div className="grid grid-cols-3 gap-2 text-center text-sm"><button className="min-h-[48px]" onClick={()=>setSection("1")}><b className="block text-lg">{worktrees.length||(!orca.connected?"—":0)}</b>工作间</button><button className="min-h-[48px]" onClick={()=>setSection("2")}><b className="block text-lg">{withDiff.length||(!orca.connected?"—":0)}</b>有差异任务</button><button className="min-h-[48px]" onClick={()=>setSection("4")}><b className="block text-lg">{previews.length}</b>预览</button></div>
        <ApprovedOrcaDetail active={section==="0"}
          title="编排派活"
          badge={orca.connected ? "已连接" : "未连接"}
          summary={
            orca.connected
              ? `${orca.runCount >= 0 ? `${orca.runCount} 个 Run，` : ""}${orca.tasks.length} 件活${openGates > 0 ? `，${openGates} 件等你定` : "，没有等你定的"}。`
              : "Orca 的编排记录还读不到，派活状态暂时看不到。"
          }
        >
          <div className="space-y-1.5">
            <DetailLine
              label="怎么派"
              value="一条线一个任务组，任务带先后依赖；做完回报结论和改动。"
            />
            <DetailLine
              label="决策门"
              value="产品决定、花钱、不可逆的事停下来等你拍板，选项就在聊天里点"
            />
            {orca.messageCount >= 0 && (
              <DetailLine
                label="Orca 里的往来记录"
                value={`${orca.messageCount} 条`}
              />
            )}
            {!orca.connected && orca.note && (
              <DetailLine label="现在" value={orca.note} />
            )}
          </div>
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="1"}
          title="单独的工作间（worktree）"
          badge={worktrees.length > 0 ? `${worktrees.length} 个` : "暂无"}
          summary={
            worktrees.length > 0
              ? `现在有 ${worktrees.length} 个工作间${worktrees.some((w) => w.branch) ? `（${worktrees.map((w) => w.branch).filter(Boolean).join("、")}）` : ""}，每件活在自己的工作间里改。`
              : "暂时没有工作间记录。"
          }
        >
          <div className="space-y-1.5">
            {worktrees.map((w) => (
              <DetailLine
                key={`${w.repo}-${w.pathLabel}`}
                label={w.branch || "没分支名"}
                value={`${w.pathLabel}，${
                  w.dirty < 0
                    ? "改动数读不到"
                    : w.dirty === 0
                      ? "没有没提交的改动"
                      : `${w.dirty} 个文件改了还没提交`
                }`}
              />
            ))}
            <DetailLine
              label="规矩"
              value="每件活一个工作间加一条分支，不许多路改同一个目录；活完就删工作间和已合并的分支"
            />
          </div>
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="2"}
          title="改动审查和批注（diff）"
          badge={withDiff.length > 0 ? "能看能批" : "现在没改动可看"}
          summary={
            withDiff.length > 0
              ? `${withDiff.length} 件活有改动（${withDiff.flatMap((t) => t.filesModified).slice(0, 3).join("、") || "见卡片"}），点开上面的 Orca 卡片看 diff。`
              : "现在没有没提交的改动可看；有改动时会在 Orca 卡片里出现。"
          }
        >
          <div className="space-y-1.5">
            <DetailLine
              label="怎么批"
              value="批注经总指挥转给干活的人，处理完回复回到聊天里"
            />
            {orca.tasks
              .filter((t) => t.filesModified.length > 0)
              .map((t) => (
                <DetailLine
                  key={t.id}
                  label={t.title || "Orca 里的活"}
                  value={`改过 ${t.filesModified.join("、")}`}
                />
              ))}
          </div>
          <div className="grp-divide">{withDiff.map(t=><button key={t.id} className="min-h-[48px] w-full text-left text-[var(--accent)]" onClick={()=>setDiffId(t.id)}>{t.title||t.id} · 查看差异 ›</button>)}</div><BottomSheet open={!!diffId} title="文件差异" onClose={()=>setDiffId("")}><pre className="whitespace-pre-wrap break-all text-xs leading-5">{withDiff.find(t=>t.id===diffId)?.diffText||"无差异记录"}</pre></BottomSheet>
          <button
            type="button"
            aria-label="给 Orca 的改动写批注"
            onClick={() =>
              onCompose(
                `【Orca 改动批注${orca.tasks[0] ? ` · ${orca.tasks[0].title}` : ""}】我的意见：`,
              )
            }
            className="mt-3 flex min-h-[48px] w-full items-center justify-center rounded-2xl ring-1 ring-[var(--accent)] px-4 py-3 text-[15px] font-semibold text-[var(--accent)]"
          >
            写批注给总指挥转派
          </button>
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="3"}
          title="终端"
          badge={orca.terminalCount >= 0 ? `${orca.terminalCount} 条记录` : "暂无记录"}
          summary={
            orca.terminalCount >= 0
              ? `Orca 里有 ${orca.terminalCount} 条终端记录。服务版没有实时画面，干活的人说什么看聊天回报。`
              : "暂时没有终端记录；服务版没有实时画面，干活的人说什么看聊天回报。"
          }
        >
          <DetailLine
            label="为什么"
            value="这台机器上装的是 Orca 服务版，没有图形窗格；干活的人在说什么，看聊天里的消息和回报。视觉验收走截图。"
          />
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="4"}
          title="预览"
          badge={previews.length > 0 ? `${previews.length} 个能看` : "暂无预览"}
          summary={
            previews.length > 0
              ? `${previews.length} 件任务带预览地址，点开任务就能看。`
              : "暂无预览。"
          }
        >
          {previews.length > 0 ? (
            <div className="space-y-2">
              {previews.map((t) => (
                <a
                  key={t.id}
                  href={t.previewUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="flex min-h-[48px] items-center rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-[15px] font-medium text-[var(--text)]"
                >
                  {plainTaskTitle(t)} 的预览
                </a>
              ))}
            </div>
          ) : (
            <DetailLine
              label="以后"
              value="有预览地址的任务会出现在这里"
            />
          )}
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="5"}
          title="状态出口"
          badge={orca.connected ? "已连接" : "未连接"}
          summary={`${serverText}。`}
        >
          <div className="space-y-1.5">
            <DetailLine
              label="数据从哪来"
              value={
                orca.connected
                  ? `直接读 Orca 自己的编排记录${orca.readAt ? `，这次读于 ${clockText(orca.readAt)}` : ""}；不靠谁自述在跑`
                  : "Orca 记录还读不到，分支和改动暂时看不到"
              }
            />
            <DetailLine
              label="版本和规矩"
              value="制度钉 v1.4.309 服务版，只绑本机、不开公网、限堆 256MB；启动约 45 秒，适合批量派活"
            />
            <DetailLine
              label="卡住怎么算"
              value="10 分钟内有活动才算在干；10–30 分钟标可能卡住；超 30 分钟是已停/旧记录，不算在干"
            />
          </div>
        </ApprovedOrcaDetail>
      </div>
    </section>
  );
}

function GitSection({ snap }: { snap: Snapshot }) {
  const [gitTab,setGitTab]=useState("branch"); const repos = snap.git.repos;
  const gitRepos = repos.filter((r) => r.isRepo);
  const nonRepos = repos.filter((r) => r.exists && !r.isRepo);
  const unmerged = gitRepos.flatMap((r) =>
    r.unmerged.map((b) => ({ repo: r.name, branch: b })),
  );
  const worktreeBranches = new Set(
    gitRepos.flatMap((r) => r.worktrees.map((w) => w.branch)),
  );
  const cleanable = gitRepos.flatMap((r) =>
    r.branches
      .filter(
        (b) =>
          b !== r.branch &&
          !r.unmerged.includes(b) &&
          !worktreeBranches.has(b),
      )
      .map((b) => ({ repo: r.name, branch: b })),
  );
  const dirtyWorktrees = gitRepos.flatMap((r) =>
    r.worktrees
      .filter((w) => w.dirty > 0)
      .map((w) => ({ repo: r.name, ...w })),
  );
  return (
    <section
      aria-label="Git 标准"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">Git 标准</h2>
      <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
        分支、工作间、合并、回滚、清理，状态都是刚从 git
        本身读的{snap.git.readAt ? `（${clockText(snap.git.readAt)}）` : ""}。
      </p>
      <ApprovedTabs label="Git 状态分类" value={gitTab} onChange={setGitTab} items={[{id:"branch",label:"分支"},{id:"work",label:"工作间"},{id:"maint",label:"维护"}]}/>
      {gitTab==="branch"&&<div className="space-y-3">{gitRepos.map(r=><div key={r.key} style={{borderBottom:"1px solid var(--border)",padding:"10px 0"}}><b>{r.name}</b><p className="wx3-meta">当前分支：{r.branch||"未记录"}</p>{r.branches.map(b=><div key={b} style={{display:"flex",alignItems:"center",gap:8,padding:"5px 0"}}><span style={{width:8,height:8,borderRadius:8,background:b===r.branch?"var(--accent)":"var(--dim)"}}/><span style={{flex:1,overflowWrap:"anywhere"}}>{b}</span><small>{b===r.branch?"当前":r.unmerged.includes(b)?"待合并":"未列入待合并"}</small></div>)}</div>)}          <div className="space-y-1.5">
            {repos.map((r) => (
              <DetailLine
                key={r.key}
                label={r.name}
                value={
                  !r.exists
                    ? "目录读不到"
                    : !r.isRepo
                      ? `还不是 git 仓（${r.pathLabel}）`
                      : `分支 ${r.branches.join("、") || "未记录"}；${gitShort(r)}${r.lastCommit ? `；最近提交 ${r.lastCommit}` : ""}`
                }
              />
            ))}
            <DetailLine
              label="起名规矩"
              value="任务分支 task/线路/序号-短名，合并目标 main 或 line/线路"
            />
          </div>
        </div>}
      {gitTab==="work"&&<div className="space-y-2"><p className="wx3-meta">未提交改动的工作间 {dirtyWorktrees.length} 个</p>          <div className="space-y-1.5">
            {gitRepos.flatMap((r) =>
              r.worktrees.map((w) => (
                <DetailLine
                  key={`${r.key}-${w.pathLabel}`}
                  label={`${r.name} · ${w.branch || "没分支名"}`}
                  value={`${w.pathLabel}，${
                    w.dirty < 0
                      ? "改动数读不到"
                      : w.dirty === 0
                        ? "干净"
                        : `${w.dirty} 个文件改了还没提交`
                  }`}
                />
              )),
            )}
            {nonRepos.length > 0 && (
              <DetailLine
                label="还没建仓的"
                value={`${nonRepos.map((r) => r.name).join("、")} 还不是 git 仓，用不了工作间隔离，按制度先用文件租约加备份`}
              />
            )}
          </div>
        </div>}
      {gitTab==="maint"&&<div className="space-y-3"><DetailLine label="待合并分支" value={unmerged.map(x=>`${x.repo}: ${x.branch}`).join("、")||"无"}/><DetailLine label="符合列表清理条件" value={cleanable.map(x=>`${x.repo}: ${x.branch}`).join("、")||"无"}/><h3>合并规则</h3>          <DetailLine
            label="规矩"
            value="先看 diff 审查，再合并赢的那条；冲突由总指挥裁决，保留你最新的决定；合并后跑构建再推站"
          />
        <h3>回滚规则</h3>          <div className="space-y-1.5">
            <DetailLine
              label="规矩"
              value="合并前留备份（打包或分支）；正式线、副本、测试站分清，副本只作参照不能直接改"
            />
            <DetailLine
              label="未连接"
              value="暂无备份记录"
            />
          </div>
        <h3>清理规则</h3>          <DetailLine
            label="规矩"
            value="活完即删工作间和已合并分支；没合并的分支登记保留原因，不乱删"
          />
        </div>}

    </section>
  );
}

function InstitutionSection({ snap }: { snap: Snapshot }) {
  const text = snap.institution.text;
  const parts = text
    ? text.split(/^## /m).filter((p) => p.trim())
    : [];
  return (
    <section
      aria-label="工程制度"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">工程制度</h2>
      <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
        {text
          ? `工作规范${snap.institution.readAt ? `（${clockText(snap.institution.readAt)}）` : ""}。`
          : "暂无制度文件。"}
      </p>
      {parts.length > 0 && (
        <div className="mt-2">
          {parts.map((part, i) => {
            const nl = part.indexOf("\n");
            const heading =
              i === 0
                ? "开头和你的原话"
                : (nl > 0 ? part.slice(0, nl) : part).trim();
            const body = i === 0 ? part : nl > 0 ? part.slice(nl + 1) : "";
            return (
              <FoldRow
                key={`${heading}-${i}`}
                title={heading}
                page={body.length>240}
                summary={summaryOf(body, 90)}
              >
                <ExpandableText text={body.trim()} />
              </FoldRow>
            );
          })}
        </div>
      )}
    </section>
  );
}

// ---------- chat rooms: 单聊 / 集群群聊 / 多人拉群 (DS Bot semantics) ----------
// Everyone is open to chat with, arranged by functional cluster. A single
// chat is one continuous conversation with that person; each cluster has
// its group; custom groups can be pulled together with anyone. In a
// group the chief （小总， Main Bot) is admin and answers by default,
// @名字 directs a member, several @ run in parallel and each reports
// under their own Chinese name. Rooms share memory / todos / task
// board; each person keeps an independent session per room. Sending
// wakes the chief, who dispatches and writes real replies back — no
// fabricated answers, unconnected states are labelled as such.
type RoomMemberInput = {
  key: string;
  cn: string;
  fn: string;
  model: string;
  effort: string;
  latest: string;
};
type RoomRef = {
  id: string;
  kind: "single" | "cluster" | "custom";
  title: string;
  members: RoomMemberInput[];
};
type RoomsData = ApiResponse<typeof api, "getRooms">;
type RoomListItem = RoomsData["rooms"][number];
type RoomData = ApiResponse<typeof api, "getRoom">;
type RoomMsg = RoomData["messages"][number];

const memberInput = (
  bot: Bot,
  displayName: (name: string) => string,
): RoomMemberInput => ({
  key: bot.name,
  cn: displayName(bot.name),
  fn: deptOf(bot),
  model: bot.model,
  effort: bot.effort,
  latest: (bot.thinking || bot.latest || "").slice(0, 600),
});
const singleRoomRef = (
  bot: Bot,
  displayName: (name: string) => string,
): RoomRef => ({
  id: `single:${bot.name}`,
  kind: "single",
  title: displayName(bot.name),
  members: [memberInput(bot, displayName)],
});
const clusterRoomRef = (
  fn: string,
  members: Bot[],
  displayName: (name: string) => string,
): RoomRef => ({
  id: `cluster:${fn}`,
  kind: "cluster",
  title: `${fnLabel(fn)}群`,
  members: members.map((b) => memberInput(b, displayName)),
});
// 三省六部重组（2026-12-15 绽令）：群跟着职能调。旧职能名不再上屏，
// 按名册专长归部：模型专长优先，旧职能兜底。
const DEPT_ORDER = ["中书规划","门下审查","尚书调度","工部·前端界面","兵部·难活架构","户部·费用额度","吏部·人事名册","礼部·文档沟通","刑部·审查合规"];
function deptOf(b: Bot): string {
  const m = (b.model||"").toLowerCase();
  if (isChief(b.name, b.fn)) return "中书规划";
  if (m.includes("opus")) return "门下审查";
  if (m.includes("minimax")) return "工部·前端界面";
  if (m.includes("gemini") || m.includes("kimi")) return "礼部·文档沟通";
  if (m.includes("glm")) return "户部·费用额度";
  const map: Record<string,string> = {
    "总控调度":"中书规划","独立审判":"门下审查","工程控制台":"尚书调度",
    "审美呈现":"工部·前端界面","接入移植":"工部·前端界面",
    "首席科学家·K3":"兵部·难活架构","首席科学家·K3外":"兵部·难活架构",
    "提示词缩减":"兵部·难活架构","其他职能":"吏部·人事名册",
    "修复验收":"刑部·审查合规","mind研究":"礼部·文档沟通",
  };
  return map[b.fn] ?? "吏部·人事名册";
}
function clusterGroups(bots: Bot[], fnOrder: string[]): { fn: string; bots: Bot[] }[] {
  void fnOrder;
  const byFn = new Map<string, Bot[]>();
  for (const b of bots) { const d = deptOf(b); byFn.set(d, [...(byFn.get(d) ?? []), b]); }
  const order = [...DEPT_ORDER];
  for (const fn of byFn.keys()) if (!order.includes(fn)) order.push(fn);
  return order
    .filter((fn) => (byFn.get(fn) ?? []).length > 0)
    .map((fn) => ({
      fn,
      bots: [...(byFn.get(fn) ?? [])].sort(
        (a, b) =>
          Number(b.running) - Number(a.running) ||
          (parseTime(b.last) ?? 0) - (parseTime(a.last) ?? 0),
      ),
    }));
}
const newRoomMsgId = () =>
  typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID()
    : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;

// 群行统一（2026-12-14 既定要求）：聊天页与谁在干页共用同一组件、同一
// 数据口径——成员拼图头像、群名(人数)、最后一句（说话人：内容）、
// 同一时间、在线绿点。最后一句取群聊真消息与成员最新活动里更新的
// 那个，两页必然一致，不再一页真消息一页暂无消息。
function groupPreview(
  members: Bot[],
  room: RoomListItem | undefined,
  displayName: (name: string) => string,
): { text: string; at: string } {
  const latest = [...members]
    .filter((b) => b.last)
    .sort((x, y) => (parseTime(y.last) ?? 0) - (parseTime(x.last) ?? 0))[0];
  const botText = latest
    ? cleanRecordText(latest.latest || latest.task || latest.thinking || "") ||
      (latest.stale ? "可能卡住了，很久没动静" : "")
    : "";
  const roomText = room?.lastText
    ? `${room.lastFromCn ? `${room.lastFromCn}：` : ""}${cleanRecordText(room.lastText)}`
    : "";
  const botAt = latest && botText ? (parseTime(latest.last) ?? 0) : 0;
  const roomAt = roomText ? (parseTime(room?.lastAt ?? "") ?? 0) : 0;
  if (roomText && roomAt >= botAt) return { text: roomText, at: room?.lastAt ?? "" };
  if (latest && botText)
    return { text: `${displayName(latest.name)}：${botText}`, at: latest.last };
  const running = members.filter((b) => b.running).length;
  return {
    text: running > 0 ? `${running} 人在干活` : "还没人说话",
    at: latest?.last ?? room?.lastAt ?? "",
  };
}
function GroupRow({
  title,
  count,
  faces,
  running,
  preview,
  at,
  unreplied,
  onOpen,
  expand,
}: {
  title: string;
  count: number;
  faces: string[];
  running: boolean;
  preview: string;
  at: string;
  unreplied: number;
  onOpen: () => void;
  expand?: ReactNode;
}) {
  return (
    <div className="flex items-center">
      <button
        type="button"
        aria-label={`打开群聊 ${title}`}
        onClick={onOpen}
        className="row-btn group-row min-w-0 flex-1"
      >
        <span aria-hidden="true" className="group-face">
          {faces.slice(0, 4).map((name) => (
            <Avatar key={name} name={name} size={22} />
          ))}
          {running && <span className="group-live" />}
        </span>
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2">
            <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
              {title}
              <span className="ml-1 font-normal text-[var(--faint)]">({count})</span>
            </span>
            {at && (
              <span className="shrink-0 text-[12px] tabular-nums text-[var(--faint)]">
                {listTimeLabel(at)}
              </span>
            )}
          </span>
          <span className="flex items-center gap-2">
            <span className="one-line min-w-0 flex-1 text-[14px] leading-5 text-[var(--dim)]">
              <span style={{ color: unreplied > 0 ? "var(--amber)" : running ? "var(--green)" : "var(--faint)" }}>
                {unreplied > 0 ? "● 待处理 · " : running ? "● 执行中 · " : ""}
              </span>
              {preview}
            </span>
            {unreplied > 0 && (
              <span className="grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
                {unreplied}
              </span>
            )}
          </span>
        </span>
      </button>
      {expand}
    </div>
  );
}

function ChatListSection({
  bots,
  chief,
  fnOrder,
  rooms,
  chiefUnreplied,
  chiefLast,
  onOpenRoom,
  onChiefChat,
}: {
  bots: Bot[];
  chief: Bot | null;
  fnOrder: string[];
  rooms: RoomListItem[];
  chiefUnreplied: number;
  chiefLast: { text: string; at: string };
  onOpenRoom: (room: RoomRef) => void;
  onChiefChat: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);
  const [groupTitle, setGroupTitle] = useState("");
  const [pickerQuery, setPickerQuery] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [createError, setCreateError] = useState("");
  const [workFilter, setWorkFilter] = useState<WorkFilter>("all");
  const [searchOpen, setSearchOpen] = useState(false);
  const clusters = useMemo(() => clusterGroups(bots, fnOrder), [bots, fnOrder]);
  const roomById = new Map(rooms.map((r) => [r.id, r]));
  const customRooms = rooms.filter((r) => r.kind === "custom");
  const q = query.trim().toLowerCase();
  const found = q
    ? bots.filter((b) =>
        `${displayName(b.name)} ${b.fn} ${roomById.get(`single:${b.name}`)?.lastText ?? ""}`.toLowerCase().includes(q),
      )
    : [];
  const foundClusters = q ? clusters.filter(c => `${fnLabel(c.fn)}群 ${c.bots.map(b=>displayName(b.name)).join(" ")} ${roomById.get(`cluster:${c.fn}`)?.lastText ?? ""}`.toLowerCase().includes(q)) : [];
  const foundRooms = q ? customRooms.filter(r => `${r.title} ${r.lastText ?? ""} ${r.members.map(m=>displayName(m.key)).join(" ")}`.toLowerCase().includes(q)) : [];
  useEffect(()=>{if(!creating)return;const key=(e:KeyboardEvent)=>{if(e.key==="Escape"){e.preventDefault();setCreating(false);}};document.addEventListener("keydown",key);return()=>document.removeEventListener("keydown",key);},[creating]);
  const pickerMatch = (b: Bot) => `${displayName(b.name)} ${fnLabel(b.fn)}`.toLowerCase().includes(pickerQuery.trim().toLowerCase());
  const createGroup = useMutation({
    mutationFn: (args: { title: string; members: RoomMemberInput[] }) =>
      api.createRoom({
        id: `custom:${newRoomMsgId()}`,
        title: args.title,
        members: args.members,
      }),
    onSuccess: (r) => {
      queryClient.invalidateQueries({ queryKey: ["rooms"] });
      setCreating(false);
      setGroupTitle("");
      setPickerQuery("");
      setPicked(new Set());
      onOpenRoom({
        id: r.room.id,
        kind: "custom",
        title: r.room.title,
        members: r.room.members,
      });
    },
    onError: (e) =>
      setCreateError(e instanceof Error ? e.message : "群没建上，再试一次。"),
  });
  const submitCreate = () => {
    const members = bots
      .filter((b) => picked.has(b.name))
      .map((b) => memberInput(b, displayName));
    if (members.length === 0) {
      setCreateError("先选至少一个人进群。");
      return;
    }
    setCreateError("");
    const title =
      groupTitle.trim() ||
      members
        .slice(0, 3)
        .map((m) => m.cn)
        .join("、") + (members.length > 3 ? "等人的群" : "的群");
    createGroup.mutate({ title, members });
  };
  // List规范（照参考）：52 头像、17 名字、14 最后一句、右上短时间，
  // 大留白，一行只说名字和最后一句，平台/模型不进列表。
  const personRow = (b: Bot) => {
    const room = roomById.get(`single:${b.name}`);
    const lastText = room?.lastText
      ? cleanRecordText(room.lastText)
      : b.running
        ? b.task
          ? `正在干活：${cleanRecordText(b.task)}`
          : "正在干活"
        : b.latest || b.thinking
          ? cleanRecordText(b.latest || b.thinking)
          : `做${fnLabel(b.fn)}这块`;
    const lastAt = room?.lastAt || b.last;
    return (
      <button
        key={b.name}
        type="button"
        aria-label={`跟${displayName(b.name)}单聊`}
        onClick={() =>
          b.name === chief?.name ? onChiefChat() : onOpenRoom(singleRoomRef(b, displayName))
        }
        className="chat-row flex h-[68px] w-full items-center gap-3 rounded-[16px] px-2 text-left hover:bg-[var(--surface-alt)]"
      >
        <Avatar name={b.name} running={b.running} chief={b.name === chief?.name} size={48} />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2">
            <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
              {displayName(b.name)}
            </span>
            {lastAt && (
              <span className="shrink-0 text-[12px] leading-4 tabular-nums text-[var(--chat-meta)]">
                {listTimeLabel(lastAt)}
              </span>
            )}
          </span>
          <span className="mt-0.5 flex items-center gap-2">
            <span className="one-line min-w-0 flex-1 text-[14px] leading-5 text-[var(--dim)]">
              {lastText}
            </span>
            {room && room.unreplied > 0 && (
              <span className="grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
                {room.unreplied}
              </span>
            )}
          </span>
        </span>
      </button>
    );
  };
  return (
    <section aria-label="工作会话" className="wx-conversations space-y-1.5">
      <div className="flex items-center gap-2 px-1">
        <h2 className="min-w-0 flex-1 text-[17px] font-bold text-[var(--text)]">工作会话</h2>
        <button type="button" aria-expanded={searchOpen} aria-label="搜索工作会话"
          onClick={() => { setSearchOpen((v) => !v); if (searchOpen) setQuery(""); }} className="icon-pill">
          <Icon d={ICON.search} size={20} />
        </button>
        <button type="button" aria-expanded={creating} onClick={() => setCreating((v) => !v)} aria-label="拉群" className="icon-pill">
          <Icon d={ICON.plus} size={20} />
        </button>
      </div>
      <WorkTabs value={workFilter} onChange={setWorkFilter} counts={{
        all: clusters.length + customRooms.length + (chief ? 1 : 0),
        running: clusters.filter((c) => c.bots.some((b) => b.running)).length + (chief?.running ? 1 : 0),
        pending: rooms.filter((r) => r.unreplied > 0).length + (chiefUnreplied > 0 ? 1 : 0),
      }} />
      {searchOpen && (
        <input type="search" autoFocus aria-label="搜索会话或联系人" placeholder="搜索群聊、联系人、最近消息"
          value={query} onChange={(e) => setQuery(e.target.value)}
          className="min-h-[52px] w-full bg-[var(--surface)] px-5 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
      )}
      {creating && createPortal(
        <div className="wx5-picker-overlay" role="dialog" aria-modal="true" aria-label="选择联系人">
        <div className="wx-picker wx5-picker-page space-y-3 bg-[var(--surface)] p-3">
          <div className="wx5-picker-head"><button type="button" disabled={createGroup.isPending} onClick={()=>setCreating(false)}>取消</button><b>选择联系人</b><button type="button" disabled={createGroup.isPending || !picked.size} onClick={submitCreate}>{createGroup.isPending?"建群中…":`确定 (${picked.size})`}</button></div>
          <input type="search" aria-label="搜索待选成员" placeholder="搜索成员" value={pickerQuery} onChange={e=>setPickerQuery(e.target.value)} className="wx5-picker-search" />
          {picked.size>0 && <div className="wx5-picked" aria-label="已选成员">{bots.filter(b=>picked.has(b.name)).map(b=><button key={b.name} type="button" aria-label={`取消选择${displayName(b.name)}`} onClick={()=>setPicked(prev=>{const next=new Set(prev);next.delete(b.name);return next})}><Avatar name={b.name} size={30}/><span>{displayName(b.name)} ×</span></button>)}</div>}
          <input
            {...FIELDS.createRoom.title}
            type="text"
            aria-label="群名"
            placeholder="群名（不写就用成员名字）"
            value={groupTitle}
            onChange={(e) => setGroupTitle(e.target.value)}
            className="min-h-[48px] w-full rounded-xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
          <div className="wx5-picker-scroll thin-scroll space-y-2 overflow-y-auto overscroll-contain pr-1">
            {clusters.filter(c=>c.bots.some(pickerMatch)).map((c) => (
              <div key={c.fn}>
                <p className="px-1 py-1 text-sm font-semibold text-[var(--dim)]">
                  {fnLabel(c.fn)} · {c.bots.length} 人
                </p>
                <div className="wx-picker-list">
                  {c.bots.filter(pickerMatch).map((b) => {
                    const on = picked.has(b.name);
                    return (
                      <button
                        key={b.name}
                        type="button"
                        aria-pressed={on}
                        aria-label={`${on ? "移出" : "拉进群"}${displayName(b.name)}`}
                        onClick={() =>
                          setPicked((prev) => {
                            const next = new Set(prev);
                            if (next.has(b.name)) next.delete(b.name);
                            else next.add(b.name);
                            return next;
                          })
                        }
                        className="wx-picker-person"
                      >
                        <span className="wx-check" aria-hidden="true">{on ? "✓" : ""}</span>
                        <Avatar name={b.name} size={36} />
                        <span className="min-w-0 flex-1">{displayName(b.name)}</span>
                        <span className="compact-meta">{fnLabel(b.fn)}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
          {createError && (
            <p role="alert" className="text-sm text-[var(--red)]">
              {createError}
            </p>
          )}
        </div></div>, document.body
      )}
      {q ? (
        <div className="wx-conversation-list">
          {foundRooms.map(r => <GroupRow key={r.id} title={r.title} count={r.members.length} faces={r.members.map(m=>m.key)} running={r.members.some(m=>bots.some(b=>b.name===m.key&&b.running))} preview={r.lastText || "群聊"} at={r.lastAt} unreplied={r.unreplied} onOpen={()=>onOpenRoom({id:r.id,kind:"custom",title:r.title,members:r.members})}/>)}
          {foundClusters.map(c=>{const room=roomById.get(`cluster:${c.fn}`);const pv=groupPreview(c.bots,room,displayName);return <GroupRow key={c.fn} title={`${fnLabel(c.fn)}群`} count={c.bots.length} faces={c.bots.map(b=>b.name)} running={c.bots.some(b=>b.running)} preview={pv.text} at={pv.at} unreplied={room?.unreplied??0} onOpen={()=>onOpenRoom(clusterRoomRef(c.fn,c.bots,displayName))}/>})}
          {found.map(personRow)}
          {found.length + foundClusters.length + foundRooms.length === 0 && (
            <p className="py-8 text-center text-[15px] text-[var(--dim)]">
              没有找到相关会话或联系人。
            </p>
          )}
        </div>
      ) : (
        <div className="wx-conversation-list">
          {chief && (workFilter === "all" || (workFilter === "running" ? chief.running : chiefUnreplied > 0)) && (
            <button
              type="button"
              aria-label={`跟${displayName(chief.name)}聊天`}
              onClick={onChiefChat}
              className="chat-row flex h-[68px] w-full items-center gap-3 rounded-[16px] px-2 text-left hover:bg-[var(--surface-alt)]"
            >
              <Avatar name={chief.name} running={chief.running} chief size={48} />
              <span className="min-w-0 flex-1">
                <span className="flex items-baseline gap-2">
                  <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
                    {displayName(chief.name)}
                    <span className="ml-1.5 text-[13px] font-normal text-[var(--faint)]">总指挥</span>
                  </span>
                  {chiefLast.at && (
                    <span className="shrink-0 text-[12px] leading-4 tabular-nums text-[var(--chat-meta)]">
                      {listTimeLabel(chiefLast.at)}
                    </span>
                  )}
                </span>
                <span className="mt-0.5 flex items-center gap-2">
                  <span className="one-line min-w-0 flex-1 text-[14px] leading-5 text-[var(--dim)]">
                    {chiefLast.text ? cleanRecordText(chiefLast.text) : "管派活的，有事跟他说"}
                  </span>
                  {chiefUnreplied > 0 && (
                    <span className="grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] px-1.5 text-[11px] font-semibold tabular-nums text-white">
                      {chiefUnreplied}
                    </span>
                  )}
                </span>
              </span>
            </button>
          )}
          {[
            ...customRooms.map((r) => {
              const memberBots = r.members
                .map((m) => bots.find((b) => b.name === m.key))
                .filter((b): b is Bot => !!b);
              const pv = groupPreview(memberBots, r, displayName);
              return {
                key: r.id,
                running: memberBots.some((b) => b.running),
                pending: r.unreplied > 0,
                preview: pv.text,
                at: parseTime(pv.at) ?? 0,
                node: (
                  <GroupRow
                    key={r.id}
                    title={r.title}
                    count={r.members.length}
                    faces={r.members.map((m) => m.key)}
                    running={memberBots.some((b) => b.running)}
                    preview={pv.text}
                    at={pv.at}
                    unreplied={r.unreplied}
                    onOpen={() =>
                      onOpenRoom({ id: r.id, kind: "custom", title: r.title, members: r.members })
                    }
                  />
                ),
              };
            }),
            ...clusters.map((c) => {
              const room = roomById.get(`cluster:${c.fn}`);
              const pv = groupPreview(c.bots, room, displayName);
              return {
                key: c.fn,
                running: c.bots.some((b) => b.running),
                pending: (room?.unreplied ?? 0) > 0,
                preview: pv.text,
                at: parseTime(pv.at) ?? 0,
                node: (
                  <div key={c.fn}>
                    <GroupRow
                      title={`${fnLabel(c.fn)}群`}
                      count={
                        c.bots.length -
                        (chief && c.bots.some((b) => b.name === chief.name) ? 1 : 0)
                      }
                      faces={c.bots.map((b) => b.name)}
                      running={c.bots.some((b) => b.running)}
                      preview={pv.text}
                      at={pv.at}
                      unreplied={room?.unreplied ?? 0}
                      onOpen={() => onOpenRoom(clusterRoomRef(c.fn, c.bots, displayName))}
                    />
                  </div>
                ),
              };
            }),
          ]
            .sort((a, b) => b.at - a.at)
            .filter((x) => workFilter === "all" || (workFilter === "running" ? x.running : x.pending))
            .map((x) => x.node)}
        </div>
      )}
    </section>
  );
}

// Independent-session handoff (CrewVela design, MIT): implementer ->
// reviewer card with goal/done/files/open questions/evidence/next step,
// sent through the real message queue, recorded with accept/return/
// revoke status; review findings can be sent back the same way.
function HandoffFold({
  roomRef,
  members,
  chiefCn,
}: {
  roomRef: RoomRef;
  members: RoomMemberInput[];
  chiefCn: string;
}) {
  const queryClient = useQueryClient();
  const [section,setSection]=useState("history");
  const [fromCn, setFromCn] = useState("");
  const [toCn, setToCn] = useState("");
  const [goal, setGoal] = useState("");
  const [done, setDone] = useState("");
  const [files, setFiles] = useState("");
  const [openQ, setOpenQ] = useState("");
  const [evidence, setEvidence] = useState("");
  const [nextStep, setNextStep] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const handoffsQ = useQuery({
    queryKey: ["handoffs", roomRef.id],
    queryFn: () => api.listHandoffs({ roomId: roomRef.id, limit: 40 }),
  });
  const handoffs = handoffsQ.data?.handoffs ?? [];
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["handoffs", roomRef.id] });
    queryClient.invalidateQueries({ queryKey: ["queue"] });
  };
  const create = useMutation({
    mutationFn: (kind: "handoff" | "review-return") =>
      api.createHandoff({
        id: `ho-${newRoomMsgId()}`,
        roomId: roomRef.id,
        fromCn: kind === "review-return" ? toCn : fromCn,
        toCn: kind === "review-return" ? fromCn : toCn,
        goal: goal.trim(),
        done: done.trim(),
        files: files.trim(),
        openQuestions: openQ.trim(),
        evidence: evidence.trim(),
        nextStep: nextStep.trim(),
        kind,
      }),
    onSuccess: (_r, kind) => {
      setError("");
      setNotice(
        kind === "review-return"
          ? "审查发现已发回实现的人（进消息队列，投递状态在下面记录里看）。"
          : "交接卡已发送（进消息队列等投递），记录在下面，接手/退回/撤销都能点。",
      );
      invalidate();
    },
    onError: (e) => setError(e instanceof Error ? e.message : "交接卡没发出去，再试一次。"),
  });
  const setStatus = useMutation({
    mutationFn: (args: { id: string; status: "accepted" | "returned" | "revoked" }) =>
      api.updateHandoffStatus(args),
    onSuccess: invalidate,
    onError: (e) => setError(e instanceof Error ? e.message : "状态没改成，再试一次。"),
  });
  const field = (
    label: string,
    value: string,
    set: (v: string) => void,
    placeholder: string,
  ) => (
    <label className="block text-sm text-[var(--dim)]">
      {label}
      <textarea
        aria-label={`交接卡${label}`}
        placeholder={placeholder}
        rows={2}
        value={value}
        onChange={(e) => set(e.target.value)}
        className="mt-1 w-full rounded-xl bg-[var(--chat-bg)] px-3.5 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
      />
    </label>
  );
  const personSelect = (
    label: string,
    value: string,
    set: (v: string) => void,
  ) => (
    <label className="min-w-0 flex-1 text-sm text-[var(--dim)]">
      {label}
      <select
        aria-label={`交接：${label}`}
        value={value}
        onChange={(e) => set(e.target.value)}
        className="mt-1 min-h-[52px] w-full rounded-xl bg-[var(--chat-bg)] px-3 py-2.5 text-base text-[var(--text)] outline-none"
      >
        <option value="">选人</option>
        {[chiefCn, ...members.map((m) => m.cn)]
          .filter((v, i, arr) => arr.indexOf(v) === i)
          .map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
      </select>
    </label>
  );
  const statusLabel = (st: string) =>
    st === "sent"
      ? "已发送，等接手"
      : st === "accepted"
        ? "已接手"
        : st === "returned"
          ? "已退回"
          : "已撤销发送";
  return (
    <div className="obs-panel mt-2 space-y-2.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
      <p className="text-sm leading-6 text-[var(--dim)]">
        独立会话交接：实现的人把资料卡发给审查的人，审查发现再发回。换人先看卡再接手；发送走消息队列，记录可撤销。
      </p>
      <div className="flex items-center justify-between gap-2"><span className="font-medium">交接记录 {handoffs.length} 条</span><button className="min-h-[44px] text-[var(--accent)]" onClick={()=>setSection("edit")}>新建交接 ›</button></div>
      <BottomSheet open={section==="edit"||section==="preview"} title={section==="preview"?"核对交接资料":"编辑交接资料"} onClose={()=>setSection("history")}>
      <div className="space-y-3">
      <div className="flex items-center gap-2 text-sm"><span className="flex-1 break-all">{fromCn||"待选交出人"}</span><span aria-hidden="true">→</span><span className="flex-1 text-right break-all">{toCn||"待选接手人"}</span></div>
      <div className="flex items-center gap-2 text-sm"><span>已填写 {[goal,done,files,openQ,evidence,nextStep].filter(v=>v.trim()).length}/6</span><div className="h-2 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"><div className="h-full bg-[var(--accent)]" style={{width:`${[goal,done,files,openQ,evidence,nextStep].filter(v=>v.trim()).length/6*100}%`,transition:"width 200ms"}}/></div></div>
      <div hidden={section!=="edit"} className="space-y-2">
      <div className="flex gap-1.5">
        {personSelect("交出的人（实现）", fromCn, setFromCn)}
        {personSelect("接手的人（审查）", toCn, setToCn)}
      </div>
      {field("目标", goal, setGoal, "这件事要做成什么样")}
      {field("已做", done, setDone, "已经做到哪了")}
      {field("改动文件", files, setFiles, "改了哪些文件/产物")}
      {field("未决问题", openQ, setOpenQ, "还没定的、卡住的")}
      {field("证据", evidence, setEvidence, "证据链接/测试结果")}
      {field("下一位要做的事", nextStep, setNextStep, "接手后先做什么")}
      <button className="min-h-[48px] w-full text-[var(--accent)]" onClick={()=>setSection("preview")}>核对交接资料 ›</button></div>
      <div hidden={section!=="preview"} className="space-y-3"><button className="min-h-[44px] text-[var(--accent)]" onClick={()=>setSection("edit")}>‹ 返回编辑</button>
      <div className="rounded-2xl bg-[var(--chat-bg)] px-4 py-3 text-[14px] leading-6 text-[var(--dim)]">
        <p className="font-semibold text-[var(--text)]">交接资料卡（预览）</p>
        <p>{fromCn || "（交出的人）"} → {toCn || "（接手的人）"}</p>
        {goal && <p>目标：{goal}</p>}
        {done && <p>已做：{done}</p>}
        {files && <p>改动文件：{files}</p>}
        {openQ && <p>未决问题：{openQ}</p>}
        {evidence && <p>证据：{evidence}</p>}
        {nextStep && <p>下一位要做的事：{nextStep}</p>}
      </div>
      <div className="flex gap-1.5">
        <button
          type="button"
          aria-label="发送交接卡"
          disabled={create.isPending || !fromCn || !toCn || fromCn === toCn}
          onClick={() => create.mutate("handoff")}
          className="flex min-h-[56px] flex-1 items-center justify-center rounded-2xl bg-[var(--accent)] px-4 py-3 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
        >
          发送交接卡
        </button>
        <button
          type="button"
          aria-label="审查发现发回实现的人"
          disabled={create.isPending || !fromCn || !toCn || fromCn === toCn}
          onClick={() => create.mutate("review-return")}
          className="flex min-h-[56px] flex-1 items-center justify-center rounded-2xl bg-[var(--chat-bg)] px-4 py-3 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50"
        >
          审查发现发回
        </button>
      </div>
      {notice && <p role="status" className="text-sm font-medium text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="text-sm text-[var(--red)]">{error}</p>}
      </div>{error && <p role="alert">{error}</p>}</div></BottomSheet>
      {handoffs.length > 0 && (
        <div className="space-y-2 border-t border-[var(--border)] pt-2.5">
          <p className="text-sm font-semibold text-[var(--text)]">交接记录</p>
          {handoffs.map((h) => (
            <div key={h.id} className="rounded-2xl bg-[var(--chat-bg)] px-4 py-3">
              <p className="flex flex-wrap items-baseline gap-x-2 text-[14px] leading-6">
                <span className="font-semibold text-[var(--text)]">
                  {h.kind === "review-return" ? "审查发回" : "交接"} · {h.fromCn} → {h.toCn}
                </span>
                <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--dim)]">
                  {statusLabel(h.status)}
                </span>
                <span className="tabular-nums text-[13px] text-[var(--faint)]">
                  {clockText(h.createdAt)}
                </span>
              </p>
              {(h.goal || h.nextStep) && (
                <p className="mt-0.5 break-words text-[14px] leading-6 text-[var(--dim)]">
                  {h.goal && `目标：${h.goal} `}
                  {h.nextStep && `下一位：${h.nextStep}`}
                </p>
              )}
              {h.status === "sent" && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    aria-label={`接手交接卡：${h.fromCn}给${h.toCn}`}
                    disabled={setStatus.isPending}
                    onClick={() => setStatus.mutate({ id: h.id, status: "accepted" })}
                    className="flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-4 py-2 text-[14px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
                  >
                    接手
                  </button>
                  <button
                    type="button"
                    aria-label={`退回交接卡：${h.fromCn}给${h.toCn}`}
                    disabled={setStatus.isPending}
                    onClick={() => setStatus.mutate({ id: h.id, status: "returned" })}
                    className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-medium text-[var(--text)] disabled:opacity-50"
                  >
                    退回
                  </button>
                  <button
                    type="button"
                    aria-label={`撤销发送交接卡：${h.fromCn}给${h.toCn}`}
                    disabled={setStatus.isPending}
                    onClick={() => setStatus.mutate({ id: h.id, status: "revoked" })}
                    className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-medium text-[var(--red)] disabled:opacity-50"
                  >
                    撤销发送
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

// 手机 outbox 五态（与服务端队列同一状态机）：queued 排队中 ->
// sending 发送中 -> 送到就删行（delivered）；没送到 failed 待重送，
// 试满 5 次 dead 死信（手动重投/改/撤）。幂等 id 只到一次。
type OutboxItem = {
  id: string; roomId: string; kind: "single" | "cluster" | "custom";
  title: string; members: RoomMemberInput[]; text: string;
  mentions: string[]; replyMode: "admin" | "sequential" | "parallel";
  state: "queued" | "sending" | "failed" | "dead";
  attempts: number; lastError: string; createdAt: string;
};
const OUTBOX_MAX_ATTEMPTS = 5;
function loadOutbox(): OutboxItem[] {
  try {
    const raw = localStorage.getItem("u05-outbox");
    const parsed = raw ? (JSON.parse(raw) as Record<string, unknown>[]) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed.map((x) => ({
      ...(x as unknown as OutboxItem),
      // 旧版 not-sent 一律按 failed 第 1 次算，不丢消息。
      state: (x.state === "queued" || x.state === "sending" || x.state === "dead"
        ? x.state
        : "failed") as OutboxItem["state"],
      attempts: typeof x.attempts === "number" ? x.attempts : 1,
      lastError: typeof x.lastError === "string" ? x.lastError : "",
    }));
  } catch { return []; }
}
function patchOutbox(id: string, patch: Partial<OutboxItem>) {
  saveOutbox(loadOutbox().map((x) => (x.id === id ? { ...x, ...patch } : x)));
}
function saveOutbox(items: OutboxItem[]) {
  try { localStorage.setItem("u05-outbox", JSON.stringify(items.slice(-50))); } catch { /* 存不下明说在发送错误里 */ }
}
// Local, tab-scoped drafts. No draft is sent or persisted to the server by this helper.
type RoomDraftState={text:string;quote:{who:string;text:string}|null;replyMode?:"admin"|"sequential"|"parallel";replyMembers?:string[]};
const roomDrafts = new Map<string, RoomDraftState>();
const usedTemplateDrafts = new Map<string,number>();
function readRoomDraft(id:string) {
  if (roomDrafts.has(id)) return roomDrafts.get(id)!;
  try { return JSON.parse(sessionStorage.getItem(`wx-room-draft:${id}`) || 'null') as RoomDraftState|null; } catch { return null; }
}
function RoomView({
  roomRef,
  bots,
  chief,
  snap,
  auto,
  scrollRef,
  onOpenRoom,
  onBotDetail,
  onProfile,
  onChiefChat,
  onRename,
  onBack,
  highlightId,
  pendingDraft,
  onOpenTemplates,
}: {
  roomRef: RoomRef;
  highlightId?: string;
  pendingDraft?: { text: string; nonce: number } | null;
  onOpenTemplates?: () => void;
  bots: Bot[];
  chief: Bot | null;
  snap: Snapshot;
  auto: boolean;
  scrollRef: React.RefObject<HTMLDivElement | null>;
  onOpenRoom: (room: RoomRef) => void;
  onBotDetail: (name: string) => void;
  onProfile: (name: string) => void;
  onChiefChat: () => void;
  onRename: (key: string, name: string) => void;
  onBack: () => void;
}) {
  const { displayName, prefs } = usePrefsCtx();
  const msgActions = useContext(MsgActionsContext);
  const queryClient = useQueryClient();
  const roomQ = useQuery({
    queryKey: ["room", roomRef.id],
    queryFn: () => api.getRoom({ roomId: roomRef.id, limit: 200 }),
    refetchInterval: auto ? 5000 : false,
    refetchIntervalInBackground: false,
  });
  const stored = roomQ.data?.room ?? null;
  const messages = roomQ.data?.messages ?? [];
  // Members: fresh roster snapshot wins for single/cluster; custom rooms
  // keep their stored member list (she may have edited it).
  const members: RoomMemberInput[] =
    roomRef.kind === "custom" && stored && stored.members.length > 0
      ? stored.members.map((m) => ({ ...m, cn: displayName(m.key) }))
      : roomRef.members.map((m) => ({ ...m, cn: displayName(m.key) }));
  const title =
    roomRef.kind === "single" && members[0]
      ? members[0].cn
      : roomRef.kind === "custom" && stored?.title
        ? stored.title
        : roomRef.title;
  const botByKey = new Map(bots.map((b) => [b.name, b]));
  // 群负责人：没 @ 人时默认接话派活的人。没设过就是总指挥；设的人
  // 不在群里了也回到总指挥（和服务端同一口径）。只加这一层，不动
  // 头像和任何样式。
  const chiefCn = chief ? displayName(chief.name) : "小总";
  const leadMember =
    roomRef.kind !== "single"
      ? members.find((m) => m.key === stored?.leadKey) ?? null
      : null;
  const leadCn = leadMember?.cn ?? chiefCn;
  const [text, setText] = useState(() => readRoomDraft(roomRef.id)?.text ?? "");
  const [mentionQuery, setMentionQuery] = useState("");
  const [sendError, setSendError] = useState("");
  const [atOpen, setAtOpen] = useState(false);
  const [mentions, setMentions] = useState<Set<string>>(new Set());
  const [fold, setFold] = useState<string>("");
  const [settingsOpen, setSettingsOpen] = useState(false); // 微信式：聊天优先，右上菜单展开已有群功能
  const [memoryDraft, setMemoryDraft] = useState<string | null>(null);
  const [todoDraft, setTodoDraft] = useState("");
  const [titleDraft, setTitleDraft] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [manageError, setManageError] = useState("");
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  // CrewVela reply modes, picked at the composer bottom.
  const [replyMode, setReplyMode] = useState<"admin" | "sequential" | "parallel">(
    ()=>readRoomDraft(roomRef.id)?.replyMode ?? "admin",
  );
  const [modeOpen, setModeOpen] = useState(false);
  const [replyMembers, setReplyMembers] = useState<string[]>(()=>readRoomDraft(roomRef.id)?.replyMembers ?? []);
  const [quote, setQuote] = useState<{ who: string; text: string } | null>(()=>readRoomDraft(roomRef.id)?.quote ?? null);
  const [favNotice, setFavNotice] = useState("");
  const [voiceNote, setVoiceNote] = useState("");
  const [outboxTick, setOutboxTick] = useState(0);
  const outboxFlushingRef = useRef(false);
  useEffect(()=>{const draft={text,quote,replyMode,replyMembers};roomDrafts.set(roomRef.id,draft);try { if(text||quote||replyMode!=="admin") sessionStorage.setItem(`wx-room-draft:${roomRef.id}`,JSON.stringify(draft));else sessionStorage.removeItem(`wx-room-draft:${roomRef.id}`); } catch {} },[roomRef.id,text,quote,replyMode,replyMembers]);
  useEffect(()=>{const el=composerRef.current;if(el){el.style.height="auto";el.style.height=`${Math.min(132,el.scrollHeight)}px`;}},[text,settingsOpen]);
  // 手机发件箱自动串行重送：进房间/网络恢复时，把 queued/failed
  // （未满次数）一条条真发，sending 标在行上，送到删行，失败
  // attempts+1、满 5 次进死信等手动重投。幂等 id 只到一次。
  useEffect(() => {
    let cancelled = false;
    const flush = async () => {
      if (outboxFlushingRef.current) return;
      const pending = loadOutbox().filter(
        (x) => x.roomId === roomRef.id && (x.state === "queued" || x.state === "failed"),
      );
      if (pending.length === 0) return;
      outboxFlushingRef.current = true;
      try {
        for (const x of pending) {
          if (cancelled) return;
          patchOutbox(x.id, { state: "sending" });
          setOutboxTick((v) => v + 1);
          try {
            await api.sendRoomMessage({ id: x.id, roomId: x.roomId, kind: x.kind, title: x.title, members: x.members, text: x.text, mentions: x.mentions, replyMode: x.replyMode });
            saveOutbox(loadOutbox().filter((y) => y.id !== x.id));
            invalidate();
          } catch (e) {
            const attempts = x.attempts + 1;
            patchOutbox(x.id, {
              attempts,
              state: attempts >= OUTBOX_MAX_ATTEMPTS ? "dead" : "failed",
              lastError: e instanceof Error ? e.message : "服务异常",
            });
          }
          setOutboxTick((v) => v + 1);
        }
      } finally {
        outboxFlushingRef.current = false;
      }
    };
    void flush();
    const onOnline = () => void flush();
    window.addEventListener("online", onOnline);
    return () => { cancelled = true; window.removeEventListener("online", onOnline); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [roomRef.id]);
  const [editDraft, setEditDraft] = useState<{ id: string; text: string } | null>(null);
  const [editError,setEditError]=useState("");
  const editMessage=useMutation({mutationFn:(args:{id:string;text:string})=>api.editRoomMessage(args),onSuccess:()=>{setEditDraft(null);setEditError("");invalidate();},onError:(e:unknown)=>setEditError(e instanceof Error?e.message:"改不下来，请重试。")});
  const [todoWho, setTodoWho] = useState("");
  const [showEarlier, setShowEarlier] = useState(false);
  const jumpedRoomMessage = useRef("");
  const roomReadPos = useRef<number|null>(null);
  const queueQ = useQuery({
    queryKey: ["queue"],
    queryFn: () => api.getQueue({ status: "", limit: 60 }),
    refetchInterval: auto ? 8000 : false,
    refetchIntervalInBackground: false,
  });
  const queueEntries = (queueQ.data?.entries ?? []).filter(
    (e) =>
      e.roomId === roomRef.id ||
      (!e.roomId && (e.to === title || e.from === title)),
  );
  useStickToBottom(scrollRef, settingsOpen ? 0 : messages.length, `room-${roomRef.id}`);
  const toggleRoomSettings = (next:boolean) => {
    if(next && !settingsOpen){roomReadPos.current=scrollRef.current?.scrollTop??0;setAtOpen(false);setModeOpen(false);}
    setSettingsOpen(next);
    setFold(next?"members":"");
  };
  useEffect(()=>{const el=scrollRef.current;if(!el)return;if(settingsOpen){el.scrollTop=0;}else if(roomReadPos.current!==null){el.scrollTop=roomReadPos.current;roomReadPos.current=null;}},[settingsOpen]);
  // Template filled into this room's draft (never sent directly).
  useEffect(() => {
    if (!pendingDraft || usedTemplateDrafts.get(roomRef.id) === pendingDraft.nonce) return;
    usedTemplateDrafts.set(roomRef.id,pendingDraft.nonce);
    setText(pendingDraft.text);
    requestAnimationFrame(() => composerRef.current?.focus());
  }, [pendingDraft?.nonce]); // eslint-disable-line react-hooks/exhaustive-deps
  // Search jump: scroll the original message into view and ring it.
  useEffect(() => {
    if (!highlightId || messages.length === 0 || jumpedRoomMessage.current===highlightId) return;
    if (messages.slice(-30).every((m) => m.id !== highlightId)) setShowEarlier(true);
    const el = document.getElementById(`room-msg-${highlightId}`);
    if (el) {jumpedRoomMessage.current=highlightId;el.scrollIntoView({ behavior: "auto", block: "center" });}
  }, [highlightId, messages.length, showEarlier]);

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["room", roomRef.id] });
    queryClient.invalidateQueries({ queryKey: ["rooms"] });
  };
  const send = useMutation({
    mutationFn: (args: { id: string; text: string; mentions: string[] }) =>
      api.sendRoomMessage({
        id: args.id,
        roomId: roomRef.id,
        kind: roomRef.kind,
        title,
        members,
        text: args.text,
        mentions: args.mentions,
        replyMode,
      }),
    onMutate: async (args) => {
      // Like the main chat: the bubble is on screen the instant she
      // sends, not after the server round-trip.
      await queryClient.cancelQueries({ queryKey: ["room", roomRef.id] });
      const nowIso = new Date().toISOString();
      queryClient.setQueryData<RoomData>(["room", roomRef.id], (old) => ({
        room: old?.room ?? null,
        messages: [
          ...(old?.messages ?? []),
          {
            id: args.id,
            roomId: roomRef.id,
            parentId: "",
            fromKind: "user" as const,
            fromKey: "",
            fromCn: "我",
            text: args.text,
            mentions: args.mentions,
            status: "pending" as const,
            error: "",
            createdAt: nowIso,
            updatedAt: nowIso,
            replyMode,
            queueStatus: "queued" as const,
            queueTo: "",
            queueError: "",
          },
        ],
      }));
    },
    onSuccess: () => {
      invalidate();
      queryClient.invalidateQueries({ queryKey: ["queue"] });
    },
    onError: (e, args) => {
      queryClient.setQueryData<RoomData>(["room", roomRef.id], (old) =>
        old
          ? { ...old, messages: old.messages.filter((m) => m.id !== args.id) }
          : old,
      );
      const items = loadOutbox().filter((x) => x.id !== args.id);
      items.push({
        id: args.id, roomId: roomRef.id, kind: roomRef.kind, title,
        members, text: args.text, mentions: args.mentions, replyMode,
        state: "failed", attempts: 1,
        lastError: e instanceof Error ? e.message : "网络或服务异常",
        createdAt: new Date().toISOString(),
      });
      saveOutbox(items);
      setOutboxTick((v) => v + 1);
      setSendError(
        `没送到：${e instanceof Error ? e.message : "网络或服务异常"}。已落手机发件箱（失败待重送），恢复后自动串行重送，试满 ${OUTBOX_MAX_ATTEMPTS} 次进死信，幂等 id 不重复发两遍。`,
      );
    },
  });
  const resend = useMutation({
    mutationFn: (id: string) => api.resendRoomMessage({ id }),
    onSuccess: invalidate,
    onError: (e) =>
      setSendError(e instanceof Error ? e.message : "重发没成功，再试一次。"),
  });
  const retryQueue = useMutation({
    mutationFn: async (messageId: string) => {
      const entries = (queueQ.data?.entries ?? []).filter(
        (e) => e.roomMessageId === messageId && e.status !== "delivered",
      );
      for (const e of entries) await api.retryQueue({ id: e.id });
      return entries.length;
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["queue"] });
      invalidate();
    },
    onError: (e) =>
      setSendError(e instanceof Error ? e.message : "队列重发没成功，再试一次。"),
  });
  const stopReply = useMutation({
    mutationFn: (id: string) =>
      api.markRoomMessageFailed({ id, error: "你停了这次回复。" }),
    onSuccess: invalidate,
    onError: (e) =>
      setSendError(e instanceof Error ? e.message : "停不下来，再试一次。"),
  });
  const favorite = useMutation({
    mutationFn: (m: RoomMsg) =>
      api.saveTemplate({
        id: `fav-${m.id}`.slice(0, 120),
        title: m.text.replace(/\s+/g, " ").slice(0, 24) || "收藏的消息",
        body: m.text.slice(0, 4000),
        source: "favorite" as const,
      }),
    onSuccess: () => {
      setFavNotice("收藏成模板了，在工具箱「任务模板」里用。");
      queryClient.invalidateQueries({ queryKey: ["templates"] });
    },
    onError: (e) =>
      setFavNotice(e instanceof Error ? e.message : "收藏没成，再试一次。"),
  });
  const update = useMutation({
    mutationFn: (args: {
      title?: string;
      members?: RoomMemberInput[];
      memory?: string;
      todos?: { text: string; done: boolean }[];
      leadKey?: string;
      leadCn?: string;
    }) =>
      api.updateRoom({ id: roomRef.id, kind: roomRef.kind, ...args }),
    onSuccess: () => {
      setManageError("");
      invalidate();
    },
    onError: (e) =>
      setManageError(e instanceof Error ? e.message : "没存上，再试一次。"),
  });
  const remove = useMutation({
    mutationFn: () => api.deleteRoom({ id: roomRef.id }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["rooms"] });
      onBack();
    },
    onError: (e) =>
      setManageError(e instanceof Error ? e.message : "群没删掉，再试一次。"),
  });
  const doSend = () => {
    const raw = text.trim();
    const body = quote
      ? `引用 ${quote.who}：「${quote.text.replace(/\s+/g, " ").slice(0, 120)}」\n${raw}`
      : raw;
    if (!raw) {
      setSendError("先写点什么再发。");
      return;
    }
    if (send.isPending) return;
    if (
      roomRef.kind !== "single" &&
      replyMode !== "admin" &&
      replyMembers.filter(k=>members.some(m=>m.key===k)).length < 2
    ) {
      setSendError("顺序/并行回复先选至少 2 位回复成员（在输入框上方点名字）。");
      return;
    }
    setSendError("");
    // @ picked from the list, plus @名字 typed by hand.
    const keys = new Set(
      replyMode !== "admin" && replyMembers.length > 0 ? replyMembers.filter(k=>members.some(m=>m.key===k)) : [],
    );
    const byName=[...members].filter(m=>m.cn).sort((a,b)=>b.cn.length-a.cn.length);
    for (const match of raw.matchAll(/@([^@\s]+)/g)) {
      const exact=byName.find(m=>match[1]===m.cn);
      const target=exact ?? byName.find(m=>match[1].startsWith(m.cn));
      if(target)keys.add(target.key);
    }
    setText("");
    setQuote(null);
    setMentions(new Set());
    setAtOpen(false);
    if (composerRef.current) composerRef.current.style.height = "auto";
    send.mutate({ id: newRoomMsgId(), text: body, mentions: [...keys] });
  };
  const insertMention = (m: RoomMemberInput) => {
    setMentions((prev) => new Set(prev).add(m.key));
    setText((prev) => {
      const pos=composerRef.current?.selectionStart ?? prev.length;
      const head=prev.slice(0,pos), tail=prev.slice(pos);
      const partial=head.match(/(^|\s)@[^\s]*$/);
      const nextHead=partial ? head.slice(0,head.length-partial[0].length)+partial[1]+`@${m.cn} ` : head+(head&&!/\s$/.test(head)?" ":"")+`@${m.cn} `;
      requestAnimationFrame(()=>{const el=composerRef.current;el?.focus();el?.setSelectionRange(nextHead.length,nextHead.length)});
      return nextHead+tail;
    });
    setMentionQuery("");
    setAtOpen(false);
  };
  const todos = stored?.todos ?? [];
  const memberKeys = new Set(members.map((m) => m.key));
  const roomTasks = snap.tasks.filter(
    (t) => memberKeys.has(t.owner) && t.status !== "DONE",
  );
  const singleBot =
    roomRef.kind === "single" && members[0]
      ? botByKey.get(members[0].key) ?? null
      : null;
  const foldBtn = (id: string, label: string) => (
    <button
      type="button"
      aria-expanded={fold === id}
      aria-label={`${fold === id ? "收起" : "打开"}${label}`}
      onClick={() => setFold(fold === id ? "" : id)}
      className={`flex min-h-[48px] shrink-0 items-center gap-0.5 whitespace-nowrap rounded-full px-3 py-2 text-sm font-medium ${
        fold === id
          ? "bg-[var(--bubble-me)] text-white"
          : "bg-[var(--bubble-other)] text-[var(--dim)]"
      }`}
    >
      {label}
      <span aria-hidden="true" className={`chevron ${fold === id ? "open" : ""}`}>
        ▾
      </span>
    </button>
  );
  const emptyText =
    roomRef.kind === "single"
      ? `在下面打字，就能跟${title}说话派活。`
      : `在下面打字派活，没 @ 人就由群负责人${leadCn}接，@名字 就派给那个人。`;
  const statusLine =
    roomRef.kind === "single" && singleBot
      ? singleBot.running
        ? "正在干活"
        : singleBot.stale
          ? "可能卡住了"
          : `做${fnLabel(singleBot.fn)}这块`
      : `${members.length} 人 · 群负责人 ${leadCn}`;
  const mentionBold = (text: string) => {
    let out = text;
    for (const m of members) out = out.split(`@${m.cn}`).join(`**@${m.cn}**`);
    return out;
  };
  const waitingReply = messages.some(
    (m: RoomMsg) =>
      m.fromKind === "user" &&
      (m.status === "pending" || m.status === "delivered"),
  );
  return (
    <MsgActionsContext.Provider
      value={{
        ...msgActions,
        onReply: (who, text) => {
          setQuote({ who, text });
          requestAnimationFrame(() => composerRef.current?.focus());
        },
      }}
    >
    <div className={`wx-room ${settingsOpen ? "pb-8" : "pb-32"}`}>
      {/* Chat header, reference-style: back circle, face + name + one
          status line, settings circle. Sticky, white, no second row. */}
      <div className="wx-room-header sticky top-0 z-30 -mx-4 -mt-1 flex items-center gap-2.5 bg-[var(--chat-bg)]/95 px-4 pb-1.5 pt-2 backdrop-blur sm:-mx-4 md:-mt-4">
        <button
          type="button"
          aria-label={settingsOpen ? "回到聊天" : "回到聊天列表"}
          onClick={() => { if (settingsOpen) toggleRoomSettings(false); else if(atOpen) setAtOpen(false); else onBack(); }}
          className="float-btn md:hidden"
        >
          <Icon d={ICON.back} size={20} />
        </button>
        {roomRef.kind === "single" && members[0] ? (
          <Avatar
            name={members[0].key}
            running={singleBot?.running}
            chief={members[0].key === chief?.name}
            size={40}
          />
        ) : (
          <span
            aria-hidden="true"
            className="grid h-10 w-10 shrink-0 place-items-center rounded-[12px] bg-[var(--surface-alt)] text-[var(--accent)]"
          >
            <Icon d={ICON.users} size={20} />
          </span>
        )}
        <div className="min-w-0 flex-1">
          <p className="one-line text-[16px] font-semibold leading-5 text-[var(--text)]">{settingsOpen ? (roomRef.kind === "single" ? "聊天信息" : "群聊信息") : title}</p>
          <p className="one-line text-[12px] leading-4 text-[var(--chat-meta)]">
            {settingsOpen ? `${title} · ${members.length} 人` : statusLine}
            {todos.some((t) => !t.done)
              ? ` · 待办 ${todos.filter((t) => !t.done).length} 件`
              : ""}
          </p>
        </div>
        {onOpenTemplates && (
          <button
            type="button"
            aria-label="任务模板工具箱"
            onClick={onOpenTemplates}
            className="float-btn"
          >
            <Icon d={ICON.template} size={20} />
          </button>
        )}
        <button
          type="button"
          aria-label={settingsOpen ? "收起聊天设置" : "聊天设置：成员、群记忆、待办、任务板、交接"}
          aria-expanded={settingsOpen}
          onClick={() => {
            toggleRoomSettings(!settingsOpen);
          }}
          className={`float-btn ${
            settingsOpen ? "!bg-[var(--bubble-me)] !text-white" : ""
          }`}
        >
          <Icon d={ICON.dots} size={20} />
        </button>
      </div>

      {settingsOpen && (
        <div className="thin-scroll compact-room-tabs">
          {foldBtn("members", roomRef.kind === "single" ? "他的档案" : "群成员")}
          {foldBtn("memory", "群记忆")}
          {foldBtn("todos", `待办${todos.filter((t) => !t.done).length > 0 ? ` ${todos.filter((t) => !t.done).length}` : ""}`)}
          {foldBtn("tasks", `任务板${roomTasks.length > 0 ? ` ${roomTasks.length}` : ""}`)}
          {foldBtn("handoff", "交接")}
          {roomRef.kind === "custom" && foldBtn("manage", "群设置")}
        </div>
      )}

      {settingsOpen && fold === "members" && (
        <div className="obs-panel group-func-panel compact-member-list mt-2">
          {members.map((m) => {
            const b = botByKey.get(m.key);
            return (
              <details key={m.key} className="compact-member"><summary className="compact-member-summary">
                <Avatar name={m.key} running={b?.running} chief={m.key === chief?.name} size={40} />
                <span className="min-w-0 flex-1">
                  <span className="one-line block text-[15px] font-medium leading-5 text-[var(--text)]">
                    {m.cn}
                    {leadMember
                      ? m.key === leadMember.key
                        ? " · 群负责人"
                        : ""
                      : m.key === chief?.name
                        ? " · 群负责人"
                        : ""}
                  </span>
                  <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
                    做{fnLabel(m.fn || "其他")}这块 · {platformTag(m.model, m.effort, m.key, m.fn)}
                    {b?.running ? " · 正在干活" : b?.stale ? " · 可能卡住" : ""}
                  </span>
                </span>
                <span aria-hidden="true" className="compact-chevron">›</span>
                </summary><div className="compact-actions compact-member-actions">
                {roomRef.kind !== "single" &&
                  (leadMember?.key === m.key ? (
                    <button
                      type="button"
                      aria-label={`把群负责人交回${chiefCn}`}
                      disabled={update.isPending}
                      onClick={() =>
                        update.mutate({
                          title,
                          members,
                          leadKey: "chief",
                          leadCn: chiefCn,
                        })
                      }
                      className="compact-action disabled:opacity-50"
                    >
                      交回
                    </button>
                  ) : (
                    <button
                      type="button"
                      aria-label={`把${m.cn}设为群负责人`}
                      disabled={update.isPending}
                      onClick={() =>
                        update.mutate({
                          title,
                          members,
                          leadKey: m.key,
                          leadCn: m.cn,
                        })
                      }
                      className="compact-action disabled:opacity-50"
                    >
                      设负责人
                    </button>
                  ))}
                <button
                  type="button"
                  aria-label={`看${m.cn}的档案`}
                  onClick={() => onProfile(m.key)}
                  className="compact-action"
                >
                  档案
                </button>
                {roomRef.kind !== "single" && (
                  <button
                    type="button"
                    aria-label={`跟${m.cn}单聊`}
                    onClick={() =>
                      m.key === chief?.name
                        ? onChiefChat()
                        : b
                          ? onOpenRoom(singleRoomRef(b, displayName))
                          : onOpenRoom({
                              id: `single:${m.key}`,
                              kind: "single",
                              title: m.cn,
                              members: [m],
                            })
                    }
                    className="compact-action"
                  >
                    单聊
                  </button>
                )}
              </div></details>
            );
          })}
          {roomRef.kind === "single" && members[0] && (
            <div className="space-y-2 border-t border-[var(--border)] pt-2.5">
              {members[0].latest && (
                <p className="text-sm leading-6 text-[var(--dim)]">
                  他最新一句：{cleanRecordText(members[0].latest)}
                </p>
              )}
              <label className="block text-sm text-[var(--dim)]">
                给他改个名字（改了就叫新名字，派活也按新名字）
                <input
                  type="text"
                  aria-label={`给${members[0].cn}改名字`}
                  placeholder={`现在叫${members[0].cn}`}
                  maxLength={40}
                  value={prefs.bots[members[0].key]?.displayName ?? ""}
                  onChange={(e) => onRename(members[0]?.key ?? "", e.target.value)}
                  className="mt-1 min-h-[48px] w-full rounded-xl bg-[var(--chat-bg)] px-3.5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
                />
              </label>
              <button
                type="button"
                onClick={() => onBotDetail(members[0]?.key ?? "")}
                className="flex min-h-[56px] w-full items-center justify-center px-5 py-2.5 text-[15px] font-medium text-[var(--dim)]"
              >
                看他说过的话和往来记录
              </button>
            </div>
          )}
        </div>
      )}

      {settingsOpen && fold === "memory" && (
        <div className="obs-panel group-func-panel mt-2 space-y-2 rounded-[24px] bg-[var(--bubble-other)] p-3">
          <p className="text-sm leading-6 text-[var(--dim)]">
            这个聊天共享的记忆：约定、结论、你的偏好写在这里，群里的人干活时会带上。{chief ? displayName(chief.name) : "小总"}也会往里记。
          </p>
          <textarea
            {...FIELDS.updateRoom.memory}
            aria-label="群记忆"
            placeholder="还没有群记忆。写一句约定，比如：汇报先说结论。"
            value={memoryDraft ?? stored?.memory ?? ""}
            onChange={(e) => setMemoryDraft(e.target.value)}
            rows={4}
            className="w-full rounded-xl bg-[var(--chat-bg)] px-3.5 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
          <button
            type="button"
            disabled={update.isPending || memoryDraft === null}
            onClick={() =>
              update.mutate(
                { memory: memoryDraft ?? "" },
                { onSuccess: () => setMemoryDraft(null) },
              )
            }
            className="flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
          >
            存下群记忆
          </button>
        </div>
      )}

      {settingsOpen && fold === "todos" && (
        <div className="obs-panel group-func-panel mt-2 space-y-1.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
          {todos.length === 0 && (
            <p className="text-sm leading-6 text-[var(--dim)]">
              还没有待办。在下面加一条，群里的人和{chief ? displayName(chief.name) : "小总"}都看得到。
            </p>
          )}
          {todos.map((t, i) => (
            <div key={`${t.text}-${i}`} className="flex items-center gap-2">
              <button
                type="button"
                aria-pressed={t.done}
                aria-label={`${t.done ? "标回待做" : "标成做完"}：${t.text}`}
                onClick={() =>
                  update.mutate({
                    todos: todos.map((x, j) =>
                      j === i ? { ...x, done: !x.done } : x,
                    ),
                  })
                }
                className={`grid h-12 w-12 shrink-0 place-items-center rounded-full ${
                  t.done
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--dim)]"
                }`}
              >
                <Icon d={ICON.check} size={18} />
              </button>
              <span
                className={`min-w-0 flex-1 text-[15px] leading-6 ${
                  t.done ? "text-[var(--faint)] line-through" : "text-[var(--text)]"
                }`}
              >
                {t.text}
              </span>
              <button
                type="button"
                aria-label={`删掉待办：${t.text}`}
                onClick={() =>
                  update.mutate({ todos: todos.filter((_, j) => j !== i) })
                }
                className="grid h-12 w-12 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--surface-alt)]"
              >
                <Icon d={ICON.x} size={16} />
              </button>
            </div>
          ))}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const v = todoDraft.trim();
              if (!v) return;
              update.mutate(
                {
                  todos: [
                    ...todos,
                    { text: todoWho ? `【${todoWho}】${v}` : v, done: false },
                  ],
                },
                { onSuccess: () => setTodoDraft("") },
              );
            }}
            className="flex gap-1.5 pt-1"
          >
            <select
              aria-label="待办分工给谁"
              value={todoWho}
              onChange={(e) => setTodoWho(e.target.value)}
              className="min-h-[48px] w-[104px] shrink-0 rounded-xl bg-[var(--chat-bg)] px-2 py-2.5 text-base text-[var(--text)] outline-none"
            >
              <option value="">分工</option>
              {members.map((m) => (
                <option key={m.key} value={m.cn}>{m.cn}</option>
              ))}
            </select>
            <input
              type="text"
              aria-label="新待办"
              placeholder="加一条待办"
              maxLength={200}
              value={todoDraft}
              onChange={(e) => setTodoDraft(e.target.value)}
              className="min-h-[48px] min-w-0 flex-1 rounded-xl bg-[var(--chat-bg)] px-3.5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
            />
            <button
              type="submit"
              disabled={update.isPending || !todoDraft.trim()}
              className="flex min-h-[48px] shrink-0 items-center rounded-xl bg-[var(--accent)] px-4 py-2.5 text-[15px] font-medium text-[var(--on-accent)] disabled:opacity-50"
            >
              加上
            </button>
          </form>
        </div>
      )}

      {settingsOpen && fold === "tasks" && (
        <div className="obs-panel group-func-panel mt-2 space-y-1.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
          {roomTasks.length === 0 ? (
            <p className="text-sm leading-6 text-[var(--dim)]">
              群里的人手上现在没有未做完的任务。
            </p>
          ) : (
            roomTasks.slice(0, 20).map((t) => (
              <p key={t.id} className="text-[15px] leading-6 text-[var(--text)]">
                {plainTaskTitle(t)}
                <span className="ml-1.5 text-[13px] text-[var(--dim)]">
                  {STATUS_LABEL[t.status]} · {displayName(t.owner)}负责
                </span>
              </p>
            ))
          )}
        </div>
      )}

      {settingsOpen && fold === "handoff" && (
        <HandoffFold
          roomRef={roomRef}
          members={members}
          chiefCn={chief ? displayName(chief.name) : "小总"}
        />
      )}

      {settingsOpen && fold === "manage" && roomRef.kind === "custom" && (
        <div className="obs-panel group-func-panel mt-2 space-y-2.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
          <label className="block text-sm text-[var(--dim)]">
            群名
            <span className="mt-1 flex gap-1.5">
              <input
                {...FIELDS.updateRoom.title}
                type="text"
                aria-label="群名"
                value={titleDraft ?? title}
                onChange={(e) => setTitleDraft(e.target.value)}
                className="min-h-[48px] min-w-0 flex-1 rounded-xl bg-[var(--chat-bg)] px-3.5 py-2.5 text-base text-[var(--text)] outline-none"
              />
              <button
                type="button"
                disabled={update.isPending || titleDraft === null || !titleDraft.trim()}
                onClick={() =>
                  update.mutate(
                    { title: (titleDraft ?? "").trim() },
                    { onSuccess: () => setTitleDraft(null) },
                  )
                }
                className="flex min-h-[48px] shrink-0 items-center rounded-xl bg-[var(--accent)] px-4 py-2.5 text-[15px] font-medium text-[var(--on-accent)] disabled:opacity-50"
              >
                改名
              </button>
            </span>
          </label>
          <div>
            <p className="text-sm text-[var(--dim)]">拉人进群 / 移出群</p>
            <div className="thin-scroll mt-1.5 max-h-[36dvh] space-y-2 overflow-y-auto overscroll-contain pr-1">
              {clusterGroups(bots, []).map((c) => (
                <div key={c.fn}>
                  <p className="px-1 py-0.5 text-[13px] font-semibold text-[var(--faint)]">
                    {fnLabel(c.fn)}
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {c.bots.map((b) => {
                      const on = memberKeys.has(b.name);
                      return (
                        <button
                          key={b.name}
                          type="button"
                          aria-pressed={on}
                          aria-label={`${on ? "把" : "拉"}${displayName(b.name)}${on ? "移出群" : "进群"}`}
                          disabled={update.isPending}
                          onClick={() =>
                            update.mutate({
                              members: on
                                ? members.filter((m) => m.key !== b.name)
                                : [...members, memberInput(b, displayName)],
                            })
                          }
                          className={`flex min-h-[48px] items-center rounded-full px-3.5 py-2 text-[15px] font-medium disabled:opacity-50 ${
                            on
                              ? "bg-[var(--accent)] text-[var(--on-accent)]"
                              : "bg-[var(--surface-alt)] text-[var(--text)]"
                          }`}
                        >
                          {on ? "✓ " : ""}
                          {displayName(b.name)}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>
          {confirmDelete ? (
            <div className="flex gap-1.5">
              <button
                type="button"
                disabled={remove.isPending}
                onClick={() => remove.mutate()}
                className="flex min-h-[48px] flex-1 items-center justify-center rounded-2xl bg-[var(--red)] px-4 py-2.5 text-[15px] font-semibold text-white disabled:opacity-50"
              >
                确认删掉这个群
              </button>
              <button
                type="button"
                onClick={() => setConfirmDelete(false)}
                className="flex min-h-[48px] flex-1 items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
              >
                不删了
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => setConfirmDelete(true)}
              className="flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--red)]"
            >
              删掉这个群
            </button>
          )}
        </div>
      )}
      {manageError && (
        <p role="alert" className="mt-2 px-1 text-sm text-[var(--red)]">
          {manageError}
        </p>
      )}

      <div className={settingsOpen ? "hidden" : "mt-2"}>
        {roomQ.isPending ? (
          <p className="py-10 text-center text-[15px] text-[var(--dim)]">正在打开…</p>
        ) : roomQ.isError && !roomQ.data ? (
          <div className="compact-room-empty"><p>聊天记录读取失败</p><button type="button" onClick={()=>roomQ.refetch()} className="wx3-text-button">重新加载</button></div>
        ) : messages.length === 0 ? (
          <div className="compact-room-empty">
            {roomRef.kind === "single" && members[0] ? (
              <span className="grid place-items-center">
                <Avatar
                  name={members[0].key}
                  running={singleBot?.running}
                  chief={members[0].key === chief?.name}
                  size={64}
                />
              </span>
            ) : (
              <span
                aria-hidden="true"
                className="grid h-16 w-16 place-items-center rounded-full bg-[var(--surface)] text-[var(--accent)]"
              >
                <Icon d={ICON.users} size={30} />
              </span>
            )}
            <p className="compact-row-title">{title}</p>
            <p className="compact-meta">暂无会话消息</p>
            <p className="compact-meta">{emptyText}</p>
          </div>
        ) : (
          <>
          {stored?.parentRoomId && (
            <p className="mb-3 rounded-full bg-[var(--surface-alt)] px-4 py-2 text-center text-[13px] text-[var(--dim)]" role="status">
              这是分支线程，从原会话的一条回复分出来，原线程不动。
              <button type="button" aria-label="切回原会话"
                onClick={() => onOpenRoom({ id: stored.parentRoomId, kind: "custom", title: "原会话", members })}
                className="ml-2 min-h-[48px] rounded-full px-3 font-medium text-[var(--accent)]">切回原会话</button>
            </p>
          )}
          {messages.length > 30 && !showEarlier && (
            <button
              type="button"
              aria-label={`看更早的 ${messages.length - 30} 条消息`}
              onClick={() => setShowEarlier(true)}
              className="mb-3 flex min-h-[52px] w-full items-center justify-center rounded-[24px] bg-[var(--surface)] px-4 py-3 text-[15px] font-medium text-[var(--accent)]"
            >
              看更早的 {messages.length - 30} 条
            </button>
          )}
          {(showEarlier ? messages : messages.slice(-30)).map((m: RoomMsg, i: number, shownMsgs: RoomMsg[]) => {
            const prev = shownMsgs[i - 1];
            const next = shownMsgs[i + 1];
            const senderOf = (x: RoomMsg) =>
              x.fromKind === "user" ? "user" : `${x.fromKind}:${x.fromKey}`;
            const continued = Boolean(prev && senderOf(prev) === senderOf(m));
            const runEnd = !next || senderOf(next) !== senderOf(m);
            const divider = showTimeDivider(prev?.createdAt ?? "", m.createdAt);
            const gap = continued ? "mt-1.5" : divider ? "" : "mt-[18px]";
            if (m.fromKind === "user") {
              return (
                <div key={m.id} id={`room-msg-${m.id}`} className={highlightId === m.id ? "rounded-[24px] ring-2 ring-[var(--accent)]" : ""}>
                  {divider && <ChatTimeDivider value={m.createdAt} />}
                  <div className={`obs-item flex flex-col items-end ${gap}`}>
                    <div className="max-w-[78%] sm:max-w-[68%]">
                      <ChatBubble text={m.text} mine msgKey={`room:${m.id}`} who="我" onFavorite={() => favorite.mutate(m)} />
                    </div>
                    {(runEnd || m.status === "failed") && (
                      <p className="mt-1 flex flex-wrap items-center justify-end gap-x-2 px-1 text-[12px] leading-4 text-[var(--chat-meta)]">
                        {m.status === "failed" ? (
                          <>
                            <span className="font-medium text-[var(--red)]">{m.error || "没发出去"}</span>
                            <button
                              type="button"
                              aria-label="重发这条消息"
                              disabled={resend.isPending}
                              onClick={() => resend.mutate(m.id)}
                              className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                            >
                              重发
                            </button>
                          </>
                        ) : (
                          <span>
                            {clockText(m.createdAt)}
                            {" · "}
                            {m.status === "replied"
                              ? "已读"
                              : m.status === "delivered"
                                ? "已送到，等回复"
                                : "发送中…"}
                            {m.queueStatus === "queued"
                              ? ` · 排队中${m.queueTo ? `（给${m.queueTo}）` : ""}，等投递`
                              : m.queueStatus === "sending"
                                ? ` · 发送中${m.queueTo ? `（给${m.queueTo}）` : ""}，投递员在送`
                                : m.queueStatus === "delivered"
                                  ? ` · 已送到${m.queueTo ? `（${m.queueTo}）` : ""}`
                                  : m.queueStatus === "dead"
                                    ? ` · 死信${m.queueError ? `：${m.queueError}` : "，试满次数没送到"}`
                                    : m.queueStatus === "failed"
                                      ? ` · 待核对${m.queueError ? `：${m.queueError}` : ""}`
                                      : ""}
                          </span>
                        )}
                        {m.status !== "failed" &&
                          m.status !== "replied" &&
                          waitedLong(m.updatedAt) && (
                            <button
                              type="button"
                              aria-label="催一下回复这条消息"
                              disabled={resend.isPending}
                              onClick={() => resend.mutate(m.id)}
                              className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                            >
                              催一下
                            </button>
                          )}
                        {m.status === "pending" && (
                          <>
                            <button type="button" aria-label="改这条未送达消息"
                              onClick={() => {setEditError("");setEditDraft({ id: m.id, text: m.text });}}
                              className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 text-[13px] font-medium text-[var(--text)]">改</button>
                            <button type="button" aria-label="撤这条未送达消息"
                              onClick={() => void api.withdrawRoomMessage({ id: m.id }).then(invalidate).catch((e: unknown) => setSendError(e instanceof Error ? e.message : "撤不下来。"))}
                              className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 text-[13px] font-medium text-[var(--red)]">撤</button>
                          </>
                        )}
                        {(m.queueStatus === "failed" ||
                          m.queueStatus === "dead" ||
                          (m.queueStatus === "queued" && waitedLong(m.updatedAt))) && (
                          <button
                            type="button"
                            aria-label={m.queueStatus === "dead" ? "死信重投这条" : m.queueStatus === "failed" ? "重发队列这条" : "催投递队列这条"}
                            disabled={retryQueue.isPending}
                            onClick={() => retryQueue.mutate(m.id)}
                            className="flex min-h-[44px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-1.5 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                          >
                            {m.queueStatus === "dead" ? "死信重投" : m.queueStatus === "failed" ? "队列重发" : "催投递"}
                          </button>
                        )}
                      </p>
                    )}
                  </div>
                </div>
              );
            }
            const group = roomRef.kind !== "single";
            return (
              <div key={m.id} id={`room-msg-${m.id}`} className={highlightId === m.id ? "rounded-[24px] ring-2 ring-[var(--accent)]" : ""}>
                {divider && <ChatTimeDivider value={m.createdAt} />}
                <div className={`obs-item flex items-start gap-2.5 ${gap}`}>
                  {group &&
                    (continued ? (
                      <span aria-hidden="true" className="w-9 shrink-0" />
                    ) : (
                      <button
                        type="button"
                        aria-label={`跟${m.fromCn}单聊`}
                        onClick={() => {
                          if (m.fromKind === "chief") { onChiefChat(); return; }
                          const b = botByKey.get(m.fromKey);
                          const mem = members.find((x) => x.key === m.fromKey);
                          if (b) onOpenRoom(singleRoomRef(b, displayName));
                          else if (mem) onOpenRoom({ id: `single:${mem.key}`, kind: "single", title: mem.cn, members: [mem] });
                        }}
                        className="grp-avatar-btn relative grid w-9 shrink-0 place-items-start justify-items-start"
                      >
                        <Avatar
                          name={m.fromKind === "chief" ? chief?.name ?? "总指挥" : m.fromKey}
                          chief={m.fromKind === "chief"}
                          size={36}
                        />
                      </button>
                    ))}
                  <div className="min-w-0 max-w-[78%] sm:max-w-[68%]">
                    {!continued && (
                      <p className="mb-1 px-1 text-[13px] font-medium leading-4 text-[var(--dim)]">
                        {group ? (
                          <button
                            type="button"
                            aria-label={`跟${m.fromCn}单聊`}
                            onClick={() => {
                              if (m.fromKind === "chief") { onChiefChat(); return; }
                              const b = botByKey.get(m.fromKey);
                              const mem = members.find((x) => x.key === m.fromKey);
                              if (b) onOpenRoom(singleRoomRef(b, displayName));
                              else if (mem) onOpenRoom({ id: `single:${mem.key}`, kind: "single", title: mem.cn, members: [mem] });
                            }}
                            className="grp-name-btn min-h-0 hover:underline"
                          >
                            {m.fromCn}
                          </button>
                        ) : title}
                        {leadMember
                          ? m.fromKey === leadMember.key
                            ? " · 群负责人"
                            : ""
                          : m.fromKind === "chief"
                            ? " · 群负责人"
                            : ""}
                        <span className="ml-1.5 font-normal tabular-nums text-[var(--chat-meta)]">
                          {clockText(m.createdAt)}
                        </span>
                      </p>
                    )}
                    {(() => {
                      const parent = messages.find((x) => x.id === m.parentId);
                      if (!parent || parent.replyMode === "admin") return null;
                      const order = parent.mentions.indexOf(m.fromKey);
                      return (
                        <p className="mb-1 px-1 text-[12px] font-medium text-[var(--chat-meta)]">
                          {parent.replyMode === "parallel"
                            ? "各自回答"
                            : `第 ${order >= 0 ? order + 1 : "?"} 个回`}
                        </p>
                      );
                    })()}
                    <ChatBubble text={mentionBold(m.text)} mine={false} msgKey={`room:${m.id}`} who={m.fromCn} onFavorite={() => favorite.mutate(m)} />
                    {m.status === "replied" && runEnd && (
                      <button type="button" aria-label={`从这条回复分支：${m.fromCn}`}
                        onClick={() => void (async () => {
                          const newId = `branch-${Date.now()}`;
                          try {
                            const out = await api.branchRoom({ roomId: roomRef.id, messageId: m.id, newRoomId: newId });
                            setFavNotice(`分支好了，复制了 ${out.copied} 条历史，原线程不动。`);
                            onOpenRoom({ id: out.room.id, kind: "custom", title: out.room.title, members });
                          } catch (e) {
                            setSendError(`分支没成：${e instanceof Error ? e.message : "服务异常"}`);
                          }
                        })()}
                        className="mt-1 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3.5 text-[13px] font-medium text-[var(--dim)]">
                        从这里分支
                      </button>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
          </>
        )}
        <BottomSheet open={!!editDraft} title="编辑未送达消息" onClose={()=>{if(!editMessage.isPending)setEditDraft(null);}}>
          {editDraft && <section aria-label="改未送达消息" className="wx5-message-edit">
            <textarea aria-label="改后的消息" value={editDraft.text} rows={3} {...FIELDS.editRoomMessage.text}
              onChange={(e) => setEditDraft({ ...editDraft, text: e.target.value })}
              className="mt-2 w-full rounded-[16px] bg-[var(--surface-alt)] px-4 py-3 text-[15px] text-[var(--text)] outline-none" />
            <div className="mt-2 flex gap-2">
              <button type="button" aria-label="保存改后的消息"
                disabled={editMessage.isPending||!editDraft.text.trim()} onClick={() => editMessage.mutate({id:editDraft.id,text:editDraft.text.trim()})}
                className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)]">保存</button>
              <button type="button" aria-label="取消改消息" disabled={editMessage.isPending} onClick={() => setEditDraft(null)}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">取消</button>
            </div>
            {editError && <p role="alert" className="text-sm text-[var(--red)]">{editError}</p>}
          </section>}
        </BottomSheet>
        {(() => {
          void outboxTick;
          const items = loadOutbox().filter((x) => x.roomId === roomRef.id);
          if (items.length === 0) return null;
          return (
            <section aria-label="手机发件箱" className="grp mt-4 px-4 py-3">
              <p className="text-[15px] font-semibold text-[var(--text)]">手机发件箱 {items.length} 条</p>
              <p className="text-[13px] leading-5 text-[var(--dim)]">离线存在手机里：排队中、发送中、已送到、失败待重送。恢复后自动串行重送，幂等 id 只到一次；试满 {OUTBOX_MAX_ATTEMPTS} 次进死信，你重投、改或撤。</p>
              {items.map((x) => (
                <div key={x.id} className="mt-2 flex flex-wrap items-center gap-2">
                  <span className="min-w-0 flex-1 text-[14px] leading-5 text-[var(--text)]">
                    {x.text.slice(0, 120)}
                    <span className="block text-[12px] leading-4 text-[var(--dim)]">
                      {x.state === "dead" ? "死信" : x.state === "sending" ? "发送中" : x.state === "queued" ? "排队中" : "失败待重送"}
                      {` · 已试 ${x.attempts} 次`}
                      {x.lastError ? ` · ${x.lastError}` : ""}
                    </span>
                  </span>
                  <button type="button" aria-label={x.state === "dead" ? "死信重投这条消息" : "重送这条没送到的消息"}
                    disabled={x.state === "sending"}
                    onClick={() => void (async () => {
                      patchOutbox(x.id, { state: "sending", attempts: x.state === "dead" ? 0 : x.attempts });
                      setOutboxTick((v) => v + 1);
                      try {
                        await api.sendRoomMessage({ id: x.id, roomId: x.roomId, kind: x.kind, title: x.title, members: x.members, text: x.text, mentions: x.mentions, replyMode: x.replyMode });
                        saveOutbox(loadOutbox().filter((y) => y.id !== x.id));
                        setOutboxTick((v) => v + 1); invalidate();
                      } catch (e) {
                        const attempts = (x.state === "dead" ? 0 : x.attempts) + 1;
                        patchOutbox(x.id, { attempts, state: attempts >= OUTBOX_MAX_ATTEMPTS ? "dead" : "failed", lastError: e instanceof Error ? e.message : "服务异常" });
                        setOutboxTick((v) => v + 1);
                        setSendError(`重送还没成：${e instanceof Error ? e.message : "服务异常"}。还在发件箱里。`);
                      }
                    })()}
                    className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)] disabled:opacity-50">{x.state === "dead" ? "死信重投" : "重送"}</button>
                  <button type="button" aria-label="改这条没送到的消息"
                    onClick={() => { setText(x.text); saveOutbox(loadOutbox().filter((y) => y.id !== x.id)); setOutboxTick((v) => v + 1); composerRef.current?.focus(); }}
                    className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">改</button>
                  <button type="button" aria-label="撤这条没送到的消息"
                    onClick={() => { saveOutbox(loadOutbox().filter((y) => y.id !== x.id)); setOutboxTick((v) => v + 1); }}
                    className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--red)]">撤</button>
                </div>
              ))}
            </section>
          );
        })()}
        {queueEntries
          .filter((e) => !e.roomMessageId)
          .map((e) => (
            <p
              key={e.id}
              className="mx-auto mt-4 w-fit max-w-[92%] rounded-full bg-[var(--bubble-other)] px-4 py-2 text-center text-[13px] leading-5 text-[var(--dim)]"
              role="status"
              aria-label={`队列消息：${e.from}发给${e.to}，${e.status === "delivered" ? "已送到" : e.status === "dead" ? "死信" : e.status === "failed" ? "待核对" : e.status === "sending" ? "发送中" : "排队中"}`}
            >
              队列 · {e.from} → {e.to}「{e.text}」·{" "}
              {e.status === "delivered"
                ? "已送到"
                : e.status === "dead"
                  ? `死信${e.error ? `：${e.error}` : ""}`
                  : e.status === "failed"
                    ? `待核对${e.error ? `：${e.error}` : ""}`
                    : e.status === "sending"
                      ? "发送中，投递员在送"
                      : "排队中，等投递"}
              {e.createdAt ? ` · ${clockText(e.createdAt)}` : ""}
            </p>
          ))}
        {favNotice && (
          <p role="status" className="mt-3 text-center text-sm font-medium text-[var(--dim)]">
            {favNotice}
          </p>
        )}
        {waitingReply && (
          <div className="obs-item mt-[18px] flex flex-wrap items-center gap-2" role="status" aria-label="等回复中">
            <p className="flex items-center gap-2 rounded-[20px] bg-[var(--bubble-other)] px-3.5 py-2.5 text-[14px] leading-6 text-[var(--dim)]">
              <span aria-hidden="true" className="live-dot h-2 w-2 rounded-full bg-[var(--green)]" />
              {(() => {
                const lastUser = [...messages].reverse().find((m) => m.fromKind === "user");
                if (lastUser?.replyMode === "sequential")
                  return `按顺序回复进行中：${lastUser.mentions.map((k, i) => `${i + 1}. ${members.find((m) => m.key === k)?.cn ?? k}`).join(" → ")}，轮到谁答谁的回复先出现…`;
                if (lastUser?.replyMode === "parallel")
                  return `并行问答中：${lastUser.mentions.map((k) => members.find((m) => m.key === k)?.cn ?? k).join("、")} 各自作答…`;
                return "正在处理，回复会直接出现在这里…";
              })()}
            </p>
            <button
              type="button"
              aria-label="停掉这次回复"
              onClick={() => {
                const lastUser = [...messages].reverse().find(
                  (m) => m.fromKind === "user" && (m.status === "pending" || m.status === "delivered"),
                );
                if (lastUser) stopReply.mutate(lastUser.id);
              }}
              className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-medium text-[var(--red)]"
            >
              停
            </button>
          </div>
        )}
      </div>

      {/* Composer pinned to the main pane (room renders outside the
          animated panel wrapper so absolute anchors here). */}
      <div className={`wx-room-dock absolute z-20 ${settingsOpen ? "hidden" : ""}`}>
        <div className="relative mx-auto w-full max-w-[768px]">
          {atOpen && roomRef.kind !== "single" && (
            <div className="obs-item thin-scroll absolute bottom-full left-0 right-0 mb-2 max-h-[46dvh] overflow-y-auto overscroll-contain rounded-[24px] bg-[var(--surface)] p-2 shadow-lg">
              <p className="px-2 py-1 text-sm text-[var(--dim)]">
                @谁就派给谁，@好几个人并行干、各自汇报
              </p>
              <div className="wx5-mention-head"><input aria-label="搜索要提及的成员" placeholder="搜索成员" value={mentionQuery} onChange={e=>setMentionQuery(e.target.value)} /><button type="button" onClick={()=>{setAtOpen(false);setMentionQuery("");composerRef.current?.focus()}}>取消</button></div>
              {members.filter(m=>`${m.cn} ${fnLabel(m.fn||"其他")}`.toLowerCase().includes(mentionQuery.toLowerCase())).map((m) => (
                <button
                  key={m.key}
                  type="button"
                  aria-label={`@ ${m.cn}`}
                  onClick={() => insertMention(m)}
                  className="flex min-h-[52px] w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left hover:bg-[var(--surface-alt)]"
                >
                  <Avatar name={m.key} chief={m.key === chief?.name} size={32} />
                  <span className="min-w-0 flex-1 truncate text-[15px] font-medium text-[var(--text)]">
                    {m.cn}
                    {text.includes(`@${m.cn} `) ? " ✓" : ""}
                  </span>
                  <span className="shrink-0 text-[13px] text-[var(--dim)]">
                    做{fnLabel(m.fn || "其他")}这块
                  </span>
                </button>
              ))}
            </div>
          )}
          {quote && (
            <div className="obs-item mb-1.5 flex items-center gap-2 rounded-2xl bg-[var(--bubble-other)] px-3.5 py-2">
              <p className="min-w-0 flex-1 truncate text-[13px] leading-5 text-[var(--dim)]">
                引用 {quote.who}：「{quote.text.replace(/\s+/g, " ").slice(0, 80)}」
              </p>
              <button
                type="button"
                aria-label="取消引用"
                onClick={() => setQuote(null)}
                className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)]"
              >
                <Icon d={ICON.x} size={16} />
              </button>
            </div>
          )}
          {roomRef.kind !== "single" && (
            <div className="mb-1.5 flex flex-wrap items-center gap-1.5" aria-label="谁来回">
              <button
                type="button"
                aria-expanded={modeOpen}
                onClick={() => setModeOpen((v) => !v)}
                className="flex min-h-[36px] items-center gap-1 rounded-full px-2.5 text-[13px] text-[var(--chat-meta)]"
              >
                谁来回：{replyMode === "admin" ? "管事的回" : replyMode === "sequential" ? "几个人轮流回" : "几个人各自回"}
                <span aria-hidden="true" className={`chevron ${modeOpen ? "open" : ""}`}>▾</span>
              </button>
              {modeOpen && (
                [
                  { id: "admin", label: "管事的回" },
                  { id: "sequential", label: "几个人轮流回" },
                  { id: "parallel", label: "几个人各自回" },
                ] as const
              ).map((mode) => (
                <button
                  key={mode.id}
                  type="button"
                  aria-label={`谁来回：${mode.label}`}
                  aria-pressed={replyMode === mode.id}
                  onClick={() => {
                    setReplyMode(mode.id);
                    setModeOpen(false);
                  }}
                  className={`flex min-h-[44px] items-center rounded-full px-3 py-1.5 text-[13px] font-medium ${
                    replyMode === mode.id
                      ? "bg-[var(--bubble-me)] text-white"
                      : "bg-[var(--bubble-other)] text-[var(--dim)]"
                  }`}
                >
                  {mode.label}
                </button>
              ))}
              {mentions.size > 0 && replyMode === "admin" && (
                <span className="text-[13px] text-[var(--chat-meta)]">
                  已 @ {members.filter((m) => mentions.has(m.key)).map((m) => m.cn).join("、")}
                </span>
              )}
            </div>
          )}
          {roomRef.kind !== "single" && replyMode !== "admin" && (
            <div className="obs-item mb-1.5 rounded-2xl bg-[var(--bubble-other)] px-3 py-2.5">
              <p className="text-[13px] font-medium text-[var(--dim)]">
                选谁来回（至少 2 位{replyMode === "sequential" ? "，按点的先后轮流" : "，各回各的"}）
              </p>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {members.map((m) => {
                  const idx = replyMembers.indexOf(m.key);
                  return (
                    <button
                      key={m.key}
                      type="button"
                      aria-label={`${idx >= 0 ? "取消选" : "选"}${m.cn}回复`}
                      aria-pressed={idx >= 0}
                      onClick={() =>
                        setReplyMembers((prev) =>
                          prev.includes(m.key)
                            ? prev.filter((k) => k !== m.key)
                            : [...prev, m.key],
                        )
                      }
                      className={`flex min-h-[44px] items-center rounded-full px-3 py-1.5 text-[14px] font-medium ${
                        idx >= 0
                          ? "bg-[var(--bubble-me)] text-white"
                          : "bg-[var(--chat-bg)] text-[var(--text)]"
                      }`}
                    >
                      {idx >= 0 && replyMode === "sequential" ? `${idx + 1}. ` : ""}
                      {m.cn}
                    </button>
                  );
                })}
              </div>
              <p className="mt-1.5 text-[13px] leading-5 text-[var(--dim)]" role="status">
                {replyMembers.length === 0
                  ? "还没选人。"
                  : replyMode === "sequential"
                    ? `发送预览：按顺序 ${replyMembers.map((k, i) => `${i + 1}. ${members.find((m) => m.key === k)?.cn ?? ""}`).join(" → ")}，后一位看得到前一位的回答。`
                    : `发送预览：${replyMembers.map((k) => members.find((m) => m.key === k)?.cn ?? "").join("、")} 并行问答。`}
                {replyMembers.length > 0 && replyMembers.length < 2 ? " 还差 1 位。" : ""}
              </p>
            </div>
          )}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              doSend();
            }}
            className="wx-composer flex min-h-[56px] items-end gap-1 border border-[var(--chat-line)] py-1.5 pl-1.5 pr-1.5"
          >
            <button
              type="button"
              aria-label={
                roomRef.kind === "single"
                  ? "聊天设置：他的档案、群记忆、待办"
                  : atOpen
                    ? "收起 @ 名单"
                    : "@ 群里的人派活"
              }
              aria-expanded={roomRef.kind === "single" ? settingsOpen : atOpen}
              onClick={() => {
                if (roomRef.kind === "single") {
                  toggleRoomSettings(!settingsOpen);
                } else {
                  setMentionQuery("");
                  setAtOpen((v) => !v);
                }
              }}
              className={`grid h-11 w-11 shrink-0 place-items-center rounded-full ${
                atOpen || (roomRef.kind === "single" && settingsOpen)
                  ? "bg-[var(--bubble-me)] text-white"
                  : "text-[var(--dim)] hover:bg-[var(--bubble-other)]"
              }`}
            >
              <Icon d={ICON.plus} size={22} />
            </button>
            <textarea
              {...FIELDS.sendRoomMessage.text}
              ref={composerRef}
              rows={1}
              aria-label={
                roomRef.kind === "single"
                  ? `跟${title}说话`
                  : `在${title}里说话`
              }
              placeholder={
                roomRef.kind === "single" ? "发消息…" : "发消息，@名字派活…"
              }
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                if (roomRef.kind !== "single") {
                  const partial=e.target.value.slice(0,e.target.selectionStart).match(/(^|\s)@([^\s]*)$/);
                  if(partial){setMentionQuery(partial[2]);setAtOpen(true);}else {setAtOpen(false);setMentionQuery("");}
                  setMentions(prev=>new Set([...prev].filter(k=>members.some(m=>m.key===k && e.target.value.includes(`@${m.cn}`)))));
                }
                setSendError("");
                const el = e.target;
                el.style.height = "auto";
                el.style.height = `${Math.min(132, el.scrollHeight)}px`;
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  doSend();
                }
              }}
              className="thin-scroll ph-center max-h-[132px] min-w-0 flex-1 resize-none bg-transparent py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--chat-meta)]"
            />
            {text.trim() ? (
              <button
                type="submit"
                aria-label="发送"
                disabled={send.isPending}
                className="wx-send h-11 shrink-0 bg-[var(--bubble-me)] text-[var(--on-bubble-me)] disabled:opacity-50"
              >
                发送
              </button>
            ) : (
              <button
                type="button"
                aria-label="语音输入"
                onClick={() =>
                  setVoiceNote("语音暂不可用，先打字发。")
                }
                className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--bubble-other)]"
              >
                <Icon d={ICON.mic} size={22} />
              </button>
            )}
          </form>
          {voiceNote && !sendError && (
            <p role="status" className="pt-1.5 text-center text-sm text-[var(--dim)]">
              {voiceNote}
            </p>
          )}
          {sendError && (
            <p role="alert" className="pt-1.5 text-center text-sm text-[var(--red)]">
              {sendError}
            </p>
          )}
        </div>
      </div>
    </div>
    </MsgActionsContext.Provider>
  );
}

// Phone section fold: on the phone each deep section （导图/六线/Orca/Git/
// 制度/正在做） is its own tappable 板块 — header row always visible with
// its key number, body opens in place. Desktop keeps everything open.
// Home-only subpages: browsing the detail must not extend the conversation list.
function HomeSubpage({ title, onClose, children, nested = false, dirty=false }: { title: string; onClose: () => void; children: ReactNode; nested?: boolean; dirty?:boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  const backRef = useRef<HTMLButtonElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  const dirtyRef=useRef(dirty);dirtyRef.current=dirty;
  const marker=useId(); const closing=useRef(false); const mounted=useRef(false);
  const requestClose=()=>{if(closing.current)return;if(dirtyRef.current&&!window.confirm("有未保存的修改。返回后保留草稿，确定离开？"))return;closing.current=true;if(history.state?.consoleDetail===marker)history.back();else closeRef.current();};
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    mounted.current=true; closing.current=false;
    const previous=history.state; if(previous?.consoleDetail!==marker)history.pushState({...previous,consoleDetail:marker},"");
    const pages=()=>Array.from(document.querySelectorAll<HTMLElement>("[data-home-subpage]"));
    if(ref.current)ref.current.style.zIndex=String(45+Math.min(4,pages().indexOf(ref.current)));
    const isTop=()=>pages().at(-1)===ref.current;
    const pop=(e:PopStateEvent)=>{if(!isTop()||e.state?.consoleDetail===marker)return;if(!closing.current&&document.querySelector('[aria-modal="true"]:not([data-home-subpage])')){history.pushState({...e.state,consoleDetail:marker},"");return;}if(!closing.current&&dirtyRef.current&&!window.confirm("有未保存的修改。返回后保留草稿，确定离开？")){history.pushState({...e.state,consoleDetail:marker},"");return;}closing.current=true;closeRef.current();};
    window.addEventListener("popstate",pop);
    if(!prefersReducedMotion())ref.current?.animate([{opacity:.7,transform:"translateX(12px)"},{opacity:1,transform:"translateX(0)"}],{duration:160,easing:"ease-out"});
    backRef.current?.focus({ preventScroll: true });
    const handle = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || e.defaultPrevented) return;
      if(!isTop())return;
      if (document.querySelector('[aria-modal="true"]:not([data-home-subpage])')) return;
      e.preventDefault();
      requestClose();
    };
    document.addEventListener("keydown", handle);
    return () => {
      document.removeEventListener("keydown", handle);
      window.removeEventListener("popstate",pop);
      mounted.current=false;queueMicrotask(()=>{if(!mounted.current&&history.state?.consoleDetail===marker)history.back()});
      if (before?.isConnected) before.focus({ preventScroll: true });
    };
  }, [nested,marker]);
  return createPortal(
    <div ref={ref} data-home-subpage={nested ? "1" : "0"} role="dialog" aria-modal="true" aria-label={title} style={{position:"fixed", inset:0, height:"100dvh", maxHeight:"none", overflow:"hidden", zIndex:nested ? 46 : 45, background:"var(--bg)", color:"var(--text)", display:"flex", flexDirection:"column", overscrollBehavior:"contain", paddingTop:"env(safe-area-inset-top)"}}>
      <header style={{flexShrink:0, display:"grid", gridTemplateColumns:"48px minmax(0,1fr) 48px", alignItems:"center", minHeight:52, borderBottom:"1px solid var(--border)", background:"var(--surface)"}}>
        <button ref={backRef} type="button" aria-label={`返回${title}的上一级`} onClick={requestClose} style={{height:48, width:48, display:"grid", placeItems:"center"}}><span aria-hidden="true" style={{fontSize:30,lineHeight:1}}>‹</span></button>
        <h1 style={{textAlign:"center", fontSize:17, fontWeight:600, overflow:"hidden", textOverflow:"ellipsis", whiteSpace:"nowrap"}}>{title}</h1>
        <span />
      </header>
      <div style={{flex:"1 1 auto", minHeight:0, overflowY:"auto", overscrollBehavior:"contain", paddingBottom:"env(safe-area-inset-bottom)"}}>
        <div className="space-y-3" style={{maxWidth:768, margin:"0 auto", padding:"12px 16px 24px"}}>{children}</div>
      </div>
    </div>, document.body
  );
}
function HomePageRow({title, value, onClick}: {title:string; value?:string; onClick:()=>void}) {
  return <button type="button" onClick={onClick} aria-haspopup="dialog" style={{display:"flex", alignItems:"center", width:"100%", minHeight:52, gap:10, padding:"10px 14px", textAlign:"left", background:"var(--surface)", color:"var(--text)"}}>
    <span style={{fontSize:15,fontWeight:600,flexShrink:0}}>{title}</span><span style={{minWidth:0,flex:1,textAlign:"right",fontSize:13,color:"var(--dim)",overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap"}}>{value}</span><span aria-hidden="true" style={{fontSize:21,color:"var(--faint)",flexShrink:0}}>›</span>
  </button>;
}
function MobileFold({ id, title, value, open, onToggle, children }: { id:string; title:string; value:string; open:boolean; onToggle:()=>void; children:ReactNode }) {
  return <section id={id} aria-label={title} style={{borderBottom:"1px solid var(--border)"}}>
    <HomePageRow title={title} value={value} onClick={onToggle} />
    {open && <HomeSubpage title={title} onClose={onToggle} nested>{children}</HomeSubpage>}
  </section>;
}

// Message queue at a glance on the chat home: latest entries with their
// true state （已入队/已投递/失败）, including file-side history folded in
// from messages.jsonl. Failed entries can be resent right here.
function QueueStrip() {
  const queryClient = useQueryClient();
  const queueQ = useQuery({
    queryKey: ["queue"],
    queryFn: () => api.getQueue({ status: "", limit: 60 }),
    refetchInterval: 10000,
    refetchIntervalInBackground: false,
  });
  const retry = useMutation({
    mutationFn: (id: string) => api.retryQueue({ id }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["queue"] }),
  });
  const entries = queueQ.data?.entries ?? [];
  const [open, setOpen] = useState(false);
  const countSummary = `在跑 ${queueQ.data?.running ?? 0} · 排队 ${queueQ.data?.queued ?? 0}${(queueQ.data?.failed ?? 0) > 0 ? ` · 失败 ${queueQ.data?.failed}` : ""}`;
  const summary = queueQ.data
    ? `${countSummary}${queueQ.isError ? " · 更新失败" : ""}`
    : queueQ.isFetching
      ? "读取中…"
      : queueQ.isError
        ? "读取失败"
        : "读取中…";
  if (queueQ.isSuccess && entries.length === 0 && !open) return null;
  const latest = entries.slice(0, 3);
  
  return (
    <section aria-label="消息队列" style={{borderBottom:"1px solid var(--border)"}}>
      <HomePageRow title="消息队列" value={summary} onClick={() => setOpen(true)} />
      {open && <HomeSubpage title="消息队列" onClose={() => setOpen(false)}>
      {!queueQ.data ? queueQ.isFetching || queueQ.isPending ? (
        <p role="status" className="text-sm text-[var(--dim)]">正在读取消息队列…</p>
      ) : queueQ.isError ? (
        <div className="space-y-3">
          <p role="alert" className="text-sm text-[var(--red)]">消息队列读取失败，无法确认当前状态。</p>
          <button type="button" onClick={() => void queueQ.refetch()} disabled={queueQ.isFetching} className="min-h-[44px] rounded-full bg-[var(--surface-alt)] px-4 text-sm font-medium text-[var(--text)] disabled:opacity-50">重试读取</button>
        </div>
      ) : null : <>
      {queueQ.isError && <div role="alert" className="space-y-2 text-sm text-[var(--red)]">
        <p>更新失败，以下为最近一次读取的队列状态。</p>
        <button type="button" onClick={() => void queueQ.refetch()} disabled={queueQ.isFetching} className="min-h-[44px] rounded-full bg-[var(--surface-alt)] px-4 text-sm font-medium text-[var(--text)] disabled:opacity-50">重试读取</button>
      </div>}
      <p className="text-sm text-[var(--dim)]">在跑 {queueQ.data.running ?? 0} · 排队中 {queueQ.data.queued ?? 0} · 已暂停 {queueQ.data.paused ?? 0} · 失败 {queueQ.data.failed ?? 0}</p>
      {latest.length === 0 ? <p className="py-4 text-sm text-[var(--dim)]">暂无消息队列记录。</p> : <div className="grp grp-divide">
        {latest.map((e) => (
          <p key={e.id} className="flex flex-wrap items-center gap-2 px-4 py-3 text-[14px] leading-5 text-[var(--dim)]">
            <span className="min-w-0 flex-1 break-words">
              {e.from} → {e.to}「{e.text}」
            </span>
            <span
              className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${
                e.status === "delivered"
                  ? "bg-[var(--surface-alt)] text-[var(--dim)]"
                  : e.status === "failed"
                    ? "bg-[var(--surface-alt)] text-[var(--red)]"
                    : "bg-[var(--accent)] text-[var(--on-accent)]"
              }`}
            >
              {e.status === "delivered" ? "已投递" : e.status === "failed" ? "待核对" : e.status === "paused" ? "已暂停" : e.status === "cancelled" ? "已取消" : "排队中"}
            </span>
            {(e.status === "failed" ||
              (e.status === "queued" && waitedLong(e.updatedAt))) && (
              <button
                type="button"
                aria-label={e.status === "failed" ? `重发队列消息给${e.to}` : `催投递给${e.to}的队列消息`}
                disabled={retry.isPending}
                onClick={() => retry.mutate(e.id)}
                className="flex min-h-[44px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-3 py-1 text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
              >
                {e.status === "failed" ? "重发" : "催投递"}
              </button>
            )}
          </p>
        ))}
      </div>}
      </>}
      </HomeSubpage>}
    </section>
  );
}

function ChatHome({
  snap,
  bots,
  chief,
  fnOrder,
  rooms,
  chiefUnreplied,
  onOpenRoom,
  chiefName,
  runningPeople,
  source,
  heartbeatAge,
  inboxMessages,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onOpenTask,
  onTalkTask,
  onBot,
  onGoDecision,
  onGoTasks,
  onGoGroup,
  onGoAgents,
  onQuickAsk,
  onCompose,
  onChiefChat,
  onGoPanel,
  onRefresh,
}: {
  snap: Snapshot;
  bots: Bot[];
  chief: Bot | null;
  fnOrder: string[];
  rooms: RoomListItem[];
  chiefUnreplied: number;
  onOpenRoom: (room: RoomRef) => void;
  chiefName: string;
  runningPeople: number;
  source: string;
  heartbeatAge: number | null;
  inboxMessages: InboxMessage[];
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpenTask: (t: Task) => void;
  onTalkTask: (t: Task) => void;
  onBot: (name: string) => void;
  onGoDecision: () => void;
  onGoTasks: () => void;
  onGoGroup: () => void;
  onGoAgents: () => void;
  onQuickAsk: (text: string) => void;
  onCompose: (text: string) => void;
  onChiefChat: () => void;
  onGoPanel: (panel: Panel) => void;
  onRefresh: () => void;
}) {
  const now = useNow(30000);
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden, cardHidden, decided } = useDecisionsCtx();
  const gates = openGates(snap.tasks, cardHidden);
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  const running = snap.tasks.filter((t) => taskGroup(t, now) === "running");
  const stuck = snap.tasks.filter((t) => taskGroup(t, now) === "stuck");
  const verify = snap.tasks.filter((t) => t.status === "VERIFYING");
  const done = snap.tasks.filter((t) => t.status === "DONE").length;
  const latest = snap.messages
    .filter((m) => !m.taskId.startsWith("inbox:") && m.from !== "我")
    .slice(0, 8);
  // Two plain lines only: progress, then what needs her / what's moving.
  // Every count here is the same source the lists below use.
  const summaryLine = [
    running.length > 0
      ? `${running.length} 件正在做`
      : runningPeople > 0
        ? `${runningPeople} 个人在忙`
        : "现在没人在做事",
    ...(verify.length > 0 ? [`${verify.length} 件等验收`] : []),
    ...(stuck.length > 0 ? [`${stuck.length} 件可能卡住`] : []),
  ].join(" · ");
  const donePct =
    snap.tasks.length > 0 ? Math.round((done / snap.tasks.length) * 100) : 0;
  // Her control space first: three big actions on the first screen
  // （派活 / 待我定 / 快捷）. Everything the old eight small tiles did
  // lives inside 快捷， one tap away, instead of eating two rows.
  const [quickOpen, setQuickOpen] = useState(false);
  const [homeDetail, setHomeDetail] = useState<"reminder" | "capabilities" | null>(null);
  const [openSections, setOpenSections] = useState<Set<string>>(new Set());
  const toggleSection = (id: string) => setOpenSections(prev => prev.has(id) ? new Set() : new Set([id]));
  const closeHomeDetail = () => { setOpenSections(new Set()); setHomeDetail(null); };
  const jumpTo = (id: string) => { setHomeDetail("capabilities"); setOpenSections(new Set([id])); };
  // 参考图二三四（2026-12-15）：总览首页先给全局状态/当前项目/
  // 需要你处理/全局输入/实时研发动态，数全是真任务算的：项目进度
  // 按该线已做完件数÷总件数，不编百分比；并行小卡进度条同口径。
  const lineNameOf = (id: string) =>
    LINES.find((l) => l.id === id)?.name ??
    (/[\u4e00-\u9fff]/.test(id) ? id : "未分线的活");
  const projectMap = new Map<string, { done: number; total: number }>();
  for (const t of snap.tasks) {
    const key = t.line || "";
    const cur = projectMap.get(key) ?? { done: 0, total: 0 };
    cur.total += 1;
    if (t.status === "DONE") cur.done += 1;
    projectMap.set(key, cur);
  }
  const overviewProjects = [...projectMap.entries()]
    .map(([id, v]) => ({
      name: lineNameOf(id),
      done: v.done,
      total: v.total,
      pct: v.total > 0 ? Math.round((v.done / v.total) * 100) : 0,
    }))
    .sort((a, b) => b.total - a.total)
    .slice(0, 2);
  const firstGate = gates[0];
  return (
    <div className="space-y-2">
      <OverviewHome
        running={running.length}
        waiting={waiting}
        done={done}
        total={snap.tasks.length}
        updatedLabel={`全局工作状态${heartbeatAge !== null ? ` · ${ageText(heartbeatAge)}更新` : ""}`}
        projects={overviewProjects}
        needCount={waiting}
        needTitle={firstGate ? plainTaskTitle(firstGate) : waiting > 0 ? "有事等你拍板" : ""}
        needNote={
          firstGate
            ? cleanRecordText(firstGate.statusNote || "点开看起因、选项和点了会怎样，统筹也能替你定。")
            : waiting > 0
              ? "点开看每件事的起因和选项，不用你管的不露给你。"
              : ""
        }
        onNeed={onGoDecision}
        chiefName={displayName(chiefName)}
        onAsk={onQuickAsk}
        liveRunning={running.length > 0 || runningPeople > 0}
        parallel={running.slice(0, 3).map((t) => {
          const proj = overviewProjects.find((x) => x.name === lineNameOf(t.line || ""));
          const all = projectMap.get(t.line || "");
          const pct = all && all.total > 0 ? Math.round((all.done / all.total) * 100) : (proj?.pct ?? 0);
          return {
            title: plainTaskTitle(t),
            owner: t.owner ? displayName(t.owner) : "还没派人",
            note: STATUS_LABEL[t.status],
            pct,
            barLabel: all ? `所属项目已做完 ${all.done}/${all.total} 件` : "按件数算",
            onOpen: () => onOpenTask(t),
          };
        })}
        reviewCount={verify.length}
        deliveredCount={done}
        onLive={onGoAgents}
      />
      {/* Phone: no overview/dispatch block on top — the chat list owns the
          first screen (派活 is the composer below, 待我定/快捷 are in the
          bottom bar / 更多）. Desktop keeps the summary + actions. */}
      <div className="grp hidden items-start gap-2.5 px-4 py-3 md:flex">
        <Avatar name={chiefName} chief size={38} />
        <div className="min-w-0 flex-1">
          <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
            <span className="text-[16px] font-semibold text-[var(--text)]">
              {displayName(chiefName)} · 总指挥
            </span>
            <span className="text-xs tabular-nums text-[var(--faint)]">
              {source === "workspace" ? "最新情况" : "存下来的情况"}
              {heartbeatAge !== null ? ` · ${ageText(heartbeatAge)}更新` : ""}
            </span>
          </p>
          <p className="mt-1 flex items-center gap-2.5 text-[14px] leading-5 text-[var(--text)]">
            <span className="shrink-0 tabular-nums">
              做完 {done}/{snap.tasks.length} 件
            </span>
            <span
              className="h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"
              role="img"
              aria-label={`做完 ${done} 件，一共 ${snap.tasks.length} 件`}
            >
              <span
                className="bar-fill block h-full rounded-full bg-[var(--accent)]"
                style={{ width: `${donePct}%` }}
              />
            </span>
            <span className="shrink-0 text-sm tabular-nums text-[var(--dim)]">
              {donePct}%
            </span>
          </p>
          <p className="one-line mt-0.5 text-[14px] leading-5 text-[var(--dim)]">
            {summaryLine}
            {snap.orca.connected ? "" : ""}
          </p>
        </div>
      </div>

      {/* 她的操作区：首屏三块大按钮，派活 / 审批 / 快捷。 */}
      <nav aria-label="你的操作区" className="hidden grid-cols-3 gap-2 md:grid">
        <button
          type="button"
          aria-label={`派活：跟${displayName(chiefName)}说要做的事`}
          onClick={() => onCompose("派个活：")}
          className="flex min-h-[80px] min-w-0 flex-col items-center justify-center gap-1 rounded-[20px] bg-[var(--accent)] px-2 py-3 text-center text-[var(--on-accent)]"
        >
          <Icon d={ICON.branch} size={24} />
          <span className="text-[17px] font-bold leading-6">派活</span>
          <span className="one-line max-w-full text-[12px] leading-4 opacity-80">
            跟{displayName(chiefName)}说一句
          </span>
        </button>
        <button
          type="button"
          aria-label={
            waiting > 0
              ? `待我定：${waiting} 件事等你拍板`
              : "待我定：现在没有等你拍板的事"
          }
          onClick={onGoDecision}
          className={`flex min-h-[80px] min-w-0 flex-col items-center justify-center gap-1 rounded-[20px] px-2 py-3 text-center ${
            gates.length > 0
              ? "bg-[var(--surface)] font-semibold text-[var(--text)] shadow-[inset_0_0_0_2px_var(--accent)]"
              : "bg-[var(--surface)] text-[var(--text)]"
          }`}
        >
          <span className="relative">
            <Icon d={ICON.gate} size={24} />
            {waiting > 0 && (
              <span className="absolute -right-3 -top-1.5 rounded-full bg-[var(--accent)] px-1.5 py-px text-[11px] font-semibold tabular-nums leading-4 text-[var(--on-accent)]">
                {waiting}
              </span>
            )}
          </span>
          <span className="text-[17px] font-bold leading-6">待我定</span>
          <span className="one-line max-w-full text-[12px] leading-4 text-[var(--dim)]">
            {waiting > 0 ? `${waiting} 件等你拍板` : "没有等你的事"}
          </span>
        </button>
        <button
          type="button"
          aria-label={quickOpen ? "收起快捷功能" : "快捷功能：刷新、查预算、问情况、看制度"}
          aria-expanded={quickOpen}
          onClick={() => setQuickOpen((v) => !v)}
          className={`flex min-h-[80px] min-w-0 flex-col items-center justify-center gap-1 rounded-[20px] px-2 py-3 text-center ${
            quickOpen
              ? "bg-[var(--accent)] text-[var(--on-accent)]"
              : "bg-[var(--surface)] text-[var(--text)]"
          }`}
        >
          <Icon d={ICON.dots} size={24} />
          <span className="text-[17px] font-bold leading-6">快捷</span>
          <span
            className={`one-line max-w-full text-[12px] leading-4 ${
              quickOpen ? "opacity-80" : "text-[var(--dim)]"
            }`}
          >
            刷新 · 预算 · 制度
          </span>
        </button>
      </nav>
      {quickOpen && (
        <div className="obs-panel hidden grid-cols-4 gap-1.5 rounded-[20px] bg-[var(--surface)] p-2 md:grid">
          {(
            [
              { label: "刷新", icon: ICON.refresh, run: onRefresh },
              {
                label: "奖惩榜",
                icon: ICON.rank,
                run: () => onGoPanel("honors"),
              },
              {
                label: "查预算",
                icon: ICON.wallet,
                run: () => onGoPanel("budget"),
              },
              {
                label: "愿景导图",
                icon: ICON.vision,
                run: () => onGoPanel("vision"),
              },
              {
                label: "平台",
                icon: ICON.platform,
                run: () => onGoPanel("platforms"),
              },
              {
                label: "什么情况",
                icon: ICON.chat,
                run: () => onQuickAsk("现在什么情况？"),
              },
              {
                label: "谁卡住了",
                icon: ICON.search,
                run: () => onQuickAsk("谁卡住了？"),
              },
              {
                label: "下一步",
                icon: ICON.branch,
                run: () => onQuickAsk("下一步做什么？"),
              },
              {
                label: "看制度",
                icon: ICON.list,
                run: () => jumpTo("hook-institution"),
              },
            ] as const
          ).map((item) => (
            <button
              key={item.label}
              type="button"
              aria-label={item.label}
              onClick={() => {
                setQuickOpen(false);
                item.run();
              }}
              className="flex min-h-[60px] min-w-0 flex-col items-center justify-center gap-1 rounded-2xl bg-[var(--surface-alt)] px-1 py-2 text-[13px] font-medium text-[var(--text)]"
            >
              <Icon d={item.icon} size={19} />
              <span className="one-line max-w-full">{item.label}</span>
            </button>
          ))}
        </div>
      )}

      {/* Chat first screen is search + the list, nothing above it.
          任务模板/日报/历史搜索/飞书提问 live in 更多 (phone) and the
          sidebar panel grid (desktop); the queue card sits folded
          below the list instead of pushing it down. */}
      <ChatListSection
        bots={bots}
        chief={chief}
        fnOrder={fnOrder}
        rooms={rooms}
        chiefUnreplied={chiefUnreplied}
        chiefLast={(() => {
          const last = inboxMessages[inboxMessages.length - 1];
          if (!last) return { text: "", at: "" };
          return last.reply
            ? { text: last.reply, at: last.repliedAt ?? last.createdAt }
            : { text: last.text, at: last.createdAt };
        })()}
        onOpenRoom={onOpenRoom}
        onChiefChat={onChiefChat}
      />
      <div style={{borderRadius:8, overflow:"hidden", background:"var(--surface)"}}>
        <QueueStrip />
        <div style={{borderBottom:"1px solid var(--border)"}}><HomePageRow title="主动提醒" value={waiting ? `${waiting} 件待决定` : undefined} onClick={() => setHomeDetail("reminder")} /></div>
        <HomePageRow title="全部能力" onClick={() => setHomeDetail("capabilities")} />
      </div>
      {homeDetail === "reminder" && <HomeSubpage title="主动提醒" onClose={closeHomeDetail}>
        <ProactiveCard snap={snap} now={now} decidedHidden={decidedHidden} standalone
          onGoDecision={() => {closeHomeDetail();onGoDecision();}} onGoTasks={() => {closeHomeDetail();onGoTasks();}}
          onGoPanel={p => {closeHomeDetail();onGoPanel(p);}} onQuickAsk={t => {closeHomeDetail();onQuickAsk(t);}} />
      </HomeSubpage>}
      {homeDetail === "capabilities" && <HomeSubpage title="全部能力" onClose={closeHomeDetail}>
        <div style={{borderRadius:8,overflow:"hidden",background:"var(--surface)"}}>
      {gates.length > 0 && (
        <MobileFold id="hook-decisions" title="等你拍板的事" value={`${gates.length} 件`} open={openSections.has("hook-decisions")} onToggle={() => toggleSection("hook-decisions")}>
          <div className="space-y-2">
          {gates.slice(0, 2).map((t) => (
            <DecisionOptionCard
              key={t.id}
              t={t}
              now={now}
              chiefName={chiefName}
              onChoose={onChooseDecision}
              onUndo={onUndoDecision}
              onWriteOwn={onWriteOwn}
              onOpen={onOpenTask}
            />
          ))}
          <button
            type="button"
            onClick={onGoDecision}
            className="flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
          >
            {waiting > 2
              ? `看全部待我定的事（共 ${waiting} 件）`
              : "看全部待我定的事"}
          </button>
        </div></MobileFold>
      )}

      {gates.length === 0 && <span id="hook-decisions" className="block scroll-mt-3" />}
      {!(snap.orca.connected && (snap.orca.tasks.length > 0 || snap.orca.gates.length > 0)) && (
        <span id="hook-orca-tasks" className="block scroll-mt-3" />
      )}
      {snap.orca.connected &&
        (snap.orca.tasks.length > 0 || snap.orca.gates.length > 0) && (
          <MobileFold
            id="hook-orca-tasks"
            title="Orca 里的活"
            value={`${snap.orca.tasks.length} 件活`}
            open={openSections.has("hook-orca-tasks")}
            onToggle={() => toggleSection("hook-orca-tasks")}
          >
          <div className="space-y-2">
            <h2 className="px-1 sec-title">
              Orca 里的活
            </h2>
            {snap.orca.gates
              .filter((g) => g.status !== "resolved")
              .map((g) => (
                <OrcaGateCard key={g.id} gate={g} />
              ))}
            {snap.orca.tasks.slice(0, 5).map((t) => (
              <OrcaTaskCard key={t.id} t={t} />
            ))}
            {snap.orca.tasks.length > 5 && (
              <p className="px-1 text-sm text-[var(--dim)]">
                Orca 里一共 {snap.orca.tasks.length} 件活，这里先看最近 5 件。
              </p>
            )}
          </div>
          </MobileFold>
        )}

      <MobileFold
        id="hook-vision"
        title="所有人愿景 · 思维导图"
        value="中心总愿景，六条线一屏看全"
        open={openSections.has("hook-vision")}
        onToggle={() => toggleSection("hook-vision")}
      >
        <h2 className="px-1 pb-2 sec-title">
          所有人愿景 · 思维导图
        </h2>
        <VisionMap snap={snap} bots={bots} compact />
        <button
          type="button"
          onClick={() => onGoPanel("vision")}
          className="mt-2 flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
        >
          打开导图大图
        </button>
      </MobileFold>

      <MobileFold
        id="hook-lines"
        title="六条线路"
        value="每条线的任务、分支和工作间"
        open={openSections.has("hook-lines")}
        onToggle={() => toggleSection("hook-lines")}
      >
        <LinesSection
          snap={snap}
          now={now}
          onOpenTask={onOpenTask}
          onGoTasks={onGoTasks}
        />
      </MobileFold>

      <MobileFold
        id="hook-orca-features"
        title="Orca 功能"
        value={snap.orca.connected ? "已连接" : "未连接"}
        open={openSections.has("hook-orca-features")}
        onToggle={() => toggleSection("hook-orca-features")}
      >
        <OrcaFeaturesSection snap={snap} onCompose={onCompose} />
      </MobileFold>

      <MobileFold
        id="hook-git"
        title="Git 标准"
        value={`${snap.git.repos.filter((r) => r.isRepo).length} 个仓`}
        open={openSections.has("hook-git")}
        onToggle={() => toggleSection("hook-git")}
      >
        <GitSection snap={snap} />
      </MobileFold>

      <MobileFold
        id="hook-institution"
        title="工程制度"
        value={snap.institution.text ? "全文，按节折叠" : "还没读到"}
        open={openSections.has("hook-institution")}
        onToggle={() => toggleSection("hook-institution")}
      >
        <InstitutionSection snap={snap} />
      </MobileFold>

      {running.length === 0 && stuck.length === 0 && (
        <span id="hook-running" className="block scroll-mt-3" />
      )}
      {(running.length > 0 || stuck.length > 0) && (
        <MobileFold
          id="hook-running"
          title="正在做的事"
          value={`${running.length} 件正在做${stuck.length ? ` · ${stuck.length} 件可能卡住` : ""}`}
          open={openSections.has("hook-running")}
          onToggle={() => toggleSection("hook-running")}
        >
        <div className="space-y-3">
          <h2 className="px-1 sec-title">
            正在做的事
          </h2>
          <div className="grp grp-divide">
          {[...running, ...stuck].slice(0, 5).map((t) => (
            <TaskChatCard
              key={t.id}
              snap={snap}
              t={t}
              now={now}
              onOpen={onOpenTask}
              onTalk={onTalkTask}
            />
          ))}
          </div>
          <button
            type="button"
            onClick={onGoTasks}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
          >
            看全部任务
          </button>
        </div>
        </MobileFold>
      )}

      {latest.length === 0 && <span id="hook-latest" className="block scroll-mt-3" />}
      {latest.length > 0 && (
        <MobileFold id="hook-latest" title="动态" value={`${latest.length} 条最近消息`} open={openSections.has("hook-latest")} onToggle={() => toggleSection("hook-latest")}><div className="space-y-3">
          <h2 className="px-1 sec-title">
            动态
          </h2>
          <div className="grp grp-divide">
          {latest.map((m) => (
            <div key={m.id} className="flex items-start gap-3 px-5 py-4">
              <button
                type="button"
                aria-label={`打开 ${displayName(m.from)} 的对话`}
                onClick={() => onBot(m.from)}
                className="grid min-h-[48px] min-w-[48px] shrink-0 place-items-center rounded-full"
              >
                <Avatar name={m.from} chief={isChief(m.from, m.fn)} size={52} />
              </button>
              <div className="min-w-0 flex-1 pt-1">
                <p className="flex flex-wrap items-baseline gap-x-2">
                  <span className="text-[16px] font-semibold text-[var(--text)]">
                    {displayName(m.from)}
                  </span>
                  <span className="text-[13px] text-[var(--dim)]">
                    {kindLabel(m.kind)}
                    {m.to ? `，说给${displayName(m.to)}` : ""} · {platformTag(m.model, m.effort, m.from, m.fn)}
                  </span>
                  <span className="ml-auto text-[13px] tabular-nums text-[var(--faint)]">
                    {clockText(m.time)}
                  </span>
                </p>
                <div className="mt-1">
                  <ExpandableText text={cleanRecordText(m.text)} />
                </div>
              </div>
            </div>
          ))}
          </div>
          <button
            type="button"
            onClick={onGoGroup}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
          >
            看大家的全部记录
          </button>
        </div></MobileFold>
      )}
        </div>
      </HomeSubpage>}
    </div>
  );
}


// 待我定共用口径：infra 里等拍板且还没定的待办数。
function infraWaiting(snap: Snapshot, hidden: ReadonlySet<string>): number {
  return snap.infra.todos.filter(
    (t) => t.dispatchTo === "等拍板" && !hidden.has(infraDecisionKey(t.title)),
  ).length;
}

// 待我定全站同一口径：任务拍板 + 等拍板待办 + 额度告警 + Orca 决策门，
// 已定的全部扣掉。底栏/侧栏角标、待我定页首句、任务页汇总都用这个数，
// 选一张少一张。
function waitingDecisionCount(
  snap: Snapshot,
  hidden: ReadonlySet<string>,
  decided: ReadonlyMap<string, DecisionEntry>,
  now: number,
): number {
  return (
    openGates(snap.tasks, hidden).length +
    infraWaiting(snap, hidden) +
    quotaAlertWindows(snap).filter((w) => !quotaWindowDecided(w, decided, now))
      .length +
    snap.orca.gates.filter(
      (g) => g.status !== "resolved" && !orcaGateDecided(g, hidden),
    ).length +
    snap.sessionsLive.waitingForYou.filter((w) => !hidden.has(`approval:${w.id}`)).length +
    snap.contextLive.approvals.filter((a) => contextApprovalPending(a)).length
  );
}

// ---------- console-infra 真数据上屏 ----------
// 待办/派活/进化账本来自宿主落盘 console-infra.json（快照 infra 字段，
// 页面优先读快照真数据；生成时间常显，过期降灰明标）。
const EVO_KIND: Record<string, string> = {
  idea: "想法",
  verify: "验证",
  mistake: "犯错",
  correct: "纠错",
};

function InfraFresh({ snap }: { snap: Snapshot }) {
  const now = useNow(30000);
  const ms = parseTime(snap.infra.generatedAt);
  if (ms === null) return null;
  const age = now - ms;
  return (
    <div className="compact-fresh"><span>数据 {ageText(age)}{age > 30 * 60 * 1000 ? " · 已过期，下面的数可能不准" : ""}</span>{snap.infra.source && <details className="compact-source"><summary>来源</summary><p>{snap.infra.source}</p></details>}</div>
  );
}

// 任务页：待办像项目群里的一条条消息，带负责人和派活模型，
// 免费可派明标，等拍板的不自动派。
function InfraTodoSection({ snap, onGoDecision }: { snap: Snapshot; onGoDecision: () => void }) {
  const { hidden: decidedHidden, decided } = useDecisionsCtx();
  const todos = snap.infra.todos;
  if (todos.length === 0) return null;
  return (
    <section aria-label="主动待办" className="mb-5 space-y-2">
      <h2 className="px-1 sec-title">主动待办</h2>
      <InfraFresh snap={snap} />
      <div className="grp grp-divide">
        {todos.map((t) => (
          <div key={t.title} className="px-5 py-3.5">
            <p className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="text-[16px] font-semibold leading-6 text-[var(--text)]">{t.title}</span>
              {t.free && (
                <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--accent)]">
                  免费可派
                </span>
              )}
              {t.dispatchTo === "等拍板" &&
                (decidedHidden.has(infraDecisionKey(t.title)) ? (
                  <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--accent)]">
                    已定：{decided.get(infraDecisionKey(t.title))?.option ?? ""}
                  </span>
                ) : (
                  <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-[12px] font-semibold text-[var(--dim)]">
                    等你定
                  </span>
                ))}
            </p>
            <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">
              {t.owner}负责
              {t.model ? ` · 派 ${t.model}` : ""}
              {t.lastActivity ? ` · 最后活动 ${t.lastActivity}` : ""}
            </p>
            <p className="text-[13px] leading-5 text-[var(--dim)]">
              {t.dispatchTo === "等拍板" ? "你要决定：这件等你点头, 点下面去定; 不定就先放着。" : "你要决定：不用管, 统筹按专长派。"}
            </p>
            {t.fallback.length > 1 && (
              <p className="text-[13px] leading-5 text-[var(--faint)]">
                不行就依次换：{t.fallback.join(" → ")}
              </p>
            )}
            {t.filtered.length > 0 && (
              <p className="text-[13px] leading-5 text-[var(--faint)]">
                没派更贵的：{t.filtered.join("、")}
              </p>
            )}
            {t.dispatchTo === "等拍板" &&
              !decidedHidden.has(infraDecisionKey(t.title)) && (
              <button
                type="button"
                aria-label={`去待我定处理${t.title}`}
                onClick={onGoDecision}
                className="mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-5 py-2 text-[15px] font-semibold text-[var(--on-accent)]"
              >
                去定这件事
              </button>
            )}
          </div>
        ))}
      </div>
      {snap.infra.freeCount > 0 && (
        <p className="px-1 text-[14px] leading-6 text-[var(--dim)]">
          免费可派 {snap.infra.freeCount} 件。{snap.infra.freeNote}。
        </p>
      )}
    </section>
  );
}

// 待我定：等拍板的待办一条会话只问一个决定。选择服务端落盘
// （key = infra:标题），选完卡消失，回来/刷新/刷快照都不复活。
function InfraDecisionCard({ snap }: { snap: Snapshot }) {
  const { cardHidden } = useDecisionsCtx();
  const waiting = snap.infra.todos.filter(
    (t) =>
      t.dispatchTo === "等拍板" && !cardHidden.has(infraDecisionKey(t.title)),
  );
  if (waiting.length === 0) return null;
  return (
    <>
      {waiting.map((t) => (
        <InfraDecisionItem key={t.title} title={t.title} />
      ))}
    </>
  );
}

function InfraDecisionItem({ title }: { title: string }) {
  const { justDecided, decide, undo } = useDecisionsCtx();
  const key = infraDecisionKey(title);
  const [sending, setSending] = useState("");
  const [error, setError] = useState("");
  const chosen = justDecided[key] ?? "";
  const choose = async (opt: string) => {
    if (sending || chosen) return;
    setSending(opt);
    setError("");
    try {
      await decide({
        key,
        title,
        option: opt,
        messageText: `「${title}」我定了：${opt}。按这个办。`,
      });
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。卡还在，再点一次。`,
      );
    } finally {
      setSending("");
    }
  };
  return (
    <section aria-label={`等你定：${title}`} className="grp px-5 py-4">
      <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">{title}</p>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
        这件等你定。你定了才动。
      </p>
      {chosen ? (
        <DecidedRow
          option={chosen}
          onUndo={() =>
            undo({
              key,
              title,
              option: chosen,
              messageText: `「${title}」刚才点的「${chosen}」作废，我撤销了，等我重新定。`,
            })
          }
        />
      ) : (
        <div className="mt-3 flex flex-wrap gap-2">
          {["我验完了，没问题", "先放着，等我叫", "让总指挥先自查一遍"].map((opt) => (
            <button
              key={opt}
              type="button"
              aria-label={`${title}：${opt}`}
              disabled={!!sending}
              onClick={() => void choose(opt)}
              className="flex min-h-[48px] items-center rounded-full bg-[var(--accent-soft)] px-4 py-2 text-[15px] font-medium text-[var(--accent)] disabled:opacity-60"
            >
              {sending === opt ? "保存中…" : opt}
            </button>
          ))}
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </section>
  );
}

// 奖惩榜：进化账本（想法/验证/犯错/纠错真实记分）+ 纠错规则晋升状态。
function EvolutionSection({ snap }: { snap: Snapshot }) {
  const [ledgerTab, setLedgerTab] = useState<"records" | "rules">("records"); const [kind,setKind]=useState("all");const [ruleFilter,setRuleFilter]=useState("all");
  const evo = snap.infra.evolution;
  const rules = snap.infra.rules;
  if (evo.scores.length === 0 && evo.recent.length === 0 && rules.length === 0)
    return null;
  const kinds=[...new Set<string>(evo.recent.map(r=>r.kind))];const sums=kinds.map(k=>({k,total:evo.recent.filter(r=>r.kind===k).reduce((a,r)=>a+r.points,0)}));const max=Math.max(1,...sums.map(x=>Math.abs(x.total)));
  return (
    <section aria-label="进化记录" className="grp compact-ledger">
      <h3 className="sec-title">进化记录</h3>
      <InfraFresh snap={snap} />
      {evo.scores.length > 0 && (
        <div className="micro-ledger-scores" aria-label="积分汇总">
          {evo.scores.map((sc) => (
            <div key={sc.who}><span>{sc.who}</span><strong>{sc.points}<small> 分</small></strong></div>
          ))}
        </div>
      )}
      <div className="micro-ledger-tabs" role="group" aria-label="分类">
        <button type="button" aria-pressed={ledgerTab === "records"} onClick={() => setLedgerTab("records")}>积分记录 <small>{evo.recent.length}</small></button>
        <button type="button" aria-pressed={ledgerTab === "rules"} onClick={() => setLedgerTab("rules")}>纠错规则 <small>{rules.length}</small></button>
      </div>
      {ledgerTab==="records"&&sums.length>0&&<div className="p-3 space-y-2"><p className="wx3-meta">近期记录净变化（非历史总分）</p><b className="text-2xl">{evo.recent.reduce((a,r)=>a+r.points,0)} 分</b>{sums.map(x=><button type="button" key={x.k} aria-pressed={kind===x.k} className="min-h-[44px] w-full flex items-center gap-2 text-sm" onClick={()=>setKind(kind===x.k?"all":x.k)}><span className="w-20 text-left">{EVO_KIND[x.k]??x.k}</span><span className="flex-1 h-2 rounded-full bg-[var(--surface-alt)] overflow-hidden"><span className="block h-full transition-all" style={{width:`${Math.abs(x.total)/max*100}%`,background:x.total<0?"var(--red)":"var(--accent)"}}/></span><b>{x.total>0?"+":""}{x.total}</b></button>)}<button className="min-h-[44px] text-sm" onClick={()=>setKind("all")}>全部积分记录</button></div>}
      {ledgerTab==="rules"&&<ApprovedTabs label="纠错规则状态" value={ruleFilter} onChange={setRuleFilter} items={[{id:"all",label:`全部 ${rules.length}`},{id:"promoted",label:`已晋升 ${rules.filter(r=>r.promoted).length}`},{id:"candidate",label:`候选 ${rules.filter(r=>!r.promoted).length}`}]}/>}
      {ledgerTab === "records" && evo.recent.length === 0 && <p className="micro-ledger-empty">暂无积分记录</p>}
      {ledgerTab === "records" && evo.recent.length > 0 && (
        <ul className="compact-ledger-list">
          {[...evo.recent].reverse().filter(r=>kind==="all"||r.kind===kind).map((r, i) => (
            <li
              key={`${r.ts}-${r.kind}-${i}`}
              className="compact-ledger-entry"
            >
              <span className="compact-ledger-kind">{EVO_KIND[r.kind] ?? r.kind}<small title={r.ts}>{chatTimeLabel(r.ts) || r.ts}</small></span>
              <span
                className={`compact-ledger-points ${r.points < 0 ? "text-[var(--red)]" : "text-[var(--accent)]"}`}
              >
                {r.points > 0 ? `+${r.points}` : r.points}
              </span>
              <span className="compact-ledger-text">{r.text}</span>
            </li>
          ))}
        </ul>
      )}
      {ledgerTab === "rules" && rules.length === 0 && <p className="micro-ledger-empty">暂无纠错规则</p>}
      {ledgerTab === "rules" && rules.length > 0 && (
        <div className="micro-ledger-rule-body">
          <ul className="compact-rule-list">
            {rules.filter(r=>ruleFilter==="all"||(ruleFilter==="promoted"?r.promoted:!r.promoted)).map((r) => (
              <li
                key={r.rule}
                className="flex flex-wrap items-center gap-x-2 text-[14px] leading-6 text-[var(--dim)]"
              >
                <span className="min-w-0 flex-1">{r.rule}</span>
                <span
                  className={`shrink-0 rounded-full px-2 py-0.5 text-[12px] font-semibold ${
                    r.promoted
                      ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--dim)]"
                  }`}
                >
                  {r.promoted ? "已晋升守则" : "候选"}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function MobileDecision({
  snap,
  chiefName,
  unreplied,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onOpenTask,
  onTalkTask,
  onChiefInbox,
}: {
  snap: Snapshot;
  chiefName: string;
  unreplied: number;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpenTask: (t: Task) => void;
  onTalkTask: (t: Task) => void;
  onChiefInbox: () => void;
}) {
  const now = useNow(30000);
  const { hidden: decidedHidden, cardHidden, decided } = useDecisionsCtx();
  const gates = openGates(snap.tasks, cardHidden);
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  const orcaGates = snap.orca.gates.filter((g) => g.status !== "resolved");
  const verify = snap.tasks.filter((t) => t.status === "VERIFYING");
  const stuck = snap.tasks.filter((t) => taskGroup(t, now) === "stuck");
  // 决策本身在最前面（参考图）：第一件一屏定完，证据在卡里折叠；
  // 其余同类卡、验收、卡住全部收进折叠，不先读报告再决定。
  const otherCards = (
    <div className="space-y-3">
      <ContextApprovalCards snap={snap} />
      <ApprovalCards snap={snap} chiefCn={chiefName} />
      <OverLimitCards />
      <InfraDecisionCard snap={snap} />
      <QuotaAlertCards snap={snap} />
      {orcaGates.map((g) => (
        <OrcaGateCard key={g.id} gate={g} />
      ))}
    </div>
  );
  return (
    <div className="space-y-3">
      <p className="compact-decision-status" role="status">
        {waiting > 0 ? `${waiting} 件等你定` : "暂无待你决定的事项"}
        {unreplied > 0 ? ` · ${unreplied} 条等回复` : waiting > 0 ? "" : "，统筹自己推进"}
      </p>
      {gates.length > 0 ? (
        <section aria-label="等你拍板" className="space-y-3">
          <DecisionFrontHeader index={1} total={gates.length} />
          <DecisionOptionCard
            key={gates[0].id}
            t={gates[0]}
            now={now}
            chiefName={chiefName}
            onChoose={onChooseDecision}
            onUndo={onUndoDecision}
            onWriteOwn={onWriteOwn}
            onOpen={onOpenTask}
          />
          {gates.length > 1 && (
            <details className="rounded-[20px] bg-[var(--surface)] px-4 ring-1 ring-[var(--border)]">
              <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
                后面还有 {gates.length - 1} 件，定完这件再看
              </summary>
              <div className="space-y-3 pb-4">
                {gates.slice(1).map((t) => (
                  <DecisionOptionCard
                    key={t.id}
                    t={t}
                    now={now}
                    chiefName={chiefName}
                    onChoose={onChooseDecision}
                    onUndo={onUndoDecision}
                    onWriteOwn={onWriteOwn}
                    onOpen={onOpenTask}
                  />
                ))}
              </div>
            </details>
          )}
        </section>
      ) : null}
      <details className="compact-detail compact-decision-section" open={waiting > 0 && gates.length === 0 ? true : undefined}>
        <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
          其他要定的事
        </summary>
        <div className="pb-4">{otherCards}</div>
      </details>
      {(verify.length > 0 || stuck.length > 0) && (
        <details className="compact-detail compact-decision-section">
          <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
            等验收 {verify.length} 件 · 可能卡住 {stuck.length} 件
          </summary>
          <div className="space-y-3 pb-4">
            {[...verify, ...stuck].slice(0, 10).map((t) => (
              <button key={t.id} type="button" onClick={() => onOpenTask(t)}
                className="flex min-h-[48px] w-full items-center gap-2 py-2 text-left text-[14px] text-[var(--text)]">
                <span className="min-w-0 flex-1">{plainTaskTitle(t)}</span>
                <span className="shrink-0 text-[13px] text-[var(--dim)]">{STATUS_LABEL[t.status]} · 去看</span>
              </button>
            ))}
          </div>
        </details>
      )}
      <button
        type="button"
        onClick={onChiefInbox}
        className="compact-more"
      >
        直接跟总指挥说话
      </button>
    </div>
  );
}

// 任务页（2026-12-14 换实现）：不用堆叠交互栏，改简洁分组卡片流。
// 搜索独立一行，筛选横向滑动 chips 吸顶，任务按状态分组上下滑动，
// 每条一张简洁卡，点卡展开目标/证据/操作，长内容折叠，按钮 ≥48px。
type TaskBucket = "gate" | "doing" | "verify" | "waiting" | "done";

function MobileTaskCard({
  snap,
  t,
  now,
  bucket,
  decided,
  bots,
  onOpen,
  onTalk,
  onGoDecision,
  onComposeTask,
  onChooseDecision,
  onUndoDecision,
}: {
  snap: Snapshot;
  t: Task;
  now: number;
  bucket: TaskBucket;
  decided?: boolean;
  bots: Bot[];
  onOpen: (t: Task) => void;
  onTalk: (t: Task) => void;
  onGoDecision: () => void;
  onComposeTask: (t: Task, verb: string) => void;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
}) {
  const { displayName } = usePrefsCtx();
  const [open, setOpen] = useState(false);
  // 新增交互（原 UI 不动）：详情内直接拍板（两步确认+可撤销）、
  // 分配条换人派（选人→确认→发给总指挥派，不冒充直接改账本）。
  const [pendingChoice, setPendingChoice] = useState("");
  const [sentChoice, setSentChoice] = useState("");
  const [choiceBusy, setChoiceBusy] = useState(false);
  const [choiceError, setChoiceError] = useState("");
  const [assignOpen, setAssignOpen] = useState(false);
  const [pendingAssignee, setPendingAssignee] = useState("");
  const stages: { id: TaskBucket; label: string }[] = [
    { id: "gate", label: "待我定" },
    { id: "waiting", label: "还没开始" },
    { id: "doing", label: "进行中" },
    { id: "verify", label: "等验收" },
    { id: "done", label: "已完成" },
  ];
  const stageIdx = stages.findIndex((s) => s.id === bucket);
  const submitChoice = async () => {
    if (!pendingChoice || choiceBusy) return;
    setChoiceBusy(true);
    setChoiceError("");
    try {
      await onChooseDecision(t, pendingChoice);
      setSentChoice(pendingChoice);
      setPendingChoice("");
    } catch (e) {
      setChoiceError(`没存上：${e instanceof Error ? e.message : "网络或服务异常"}。决定还没生效，再点一次。`);
    } finally {
      setChoiceBusy(false);
    }
  };
  const undoChoice = async () => {
    if (!sentChoice || choiceBusy) return;
    setChoiceBusy(true);
    setChoiceError("");
    try {
      await onUndoDecision(t, sentChoice);
      setSentChoice("");
    } catch (e) {
      setChoiceError(`撤销没成：${e instanceof Error ? e.message : "网络或服务异常"}。决定还在。`);
    } finally {
      setChoiceBusy(false);
    }
  };
  const stale = taskStale(t, now);
  const lastMs = parseTime(t.lastActivityAt);
  const statusWord = decided
    ? "你已定"
    : stale
      ? "可能卡住"
      : STATUS_LABEL[t.status];
  const actions: { label: string; run: () => void; primary?: boolean }[] =
    bucket === "gate"
      ? [
          { label: "去拍板", run: onGoDecision, primary: true },
          { label: "打开完整页", run: () => onOpen(t) },
        ]
      : bucket === "doing"
        ? [
            {
              label: "催办",
              run: () => onComposeTask(t, "催一下这件的进度，现在到哪了、卡在哪？"),
              primary: true,
            },
            { label: "问总指挥", run: () => onTalk(t) },
            { label: "打开完整页", run: () => onOpen(t) },
          ]
        : bucket === "verify"
          ? [
              {
                label: "验收",
                run: () =>
                  onComposeTask(t, "这件交上来了，验收一下：做到什么样算过、证据够不够？"),
                primary: true,
              },
              { label: "打开完整页", run: () => onOpen(t) },
            ]
          : bucket === "waiting"
            ? [
                {
                  label: "派活",
                  run: () => onComposeTask(t, "把这件派出去做，派给谁、什么时候交？"),
                  primary: true,
                },
                { label: "打开完整页", run: () => onOpen(t) },
              ]
            : [{ label: "打开完整页", run: () => onOpen(t) }];
  return (
    <article className="task-card compact-task-row">
      <button
        type="button"
        aria-haspopup="dialog"
        aria-label={`查看任务：${plainTaskTitle(t)}`}
        onClick={() => setOpen(true)}
        className="compact-task-trigger"
      >
        <StatusDot status={t.status} stale={stale} />
        <span className="task-row-title compact-task-title line-clamp-2">{plainTaskTitle(t)}</span>
        <span className="task-row-meta compact-task-meta">{t.owner ? displayName(t.owner) : "统筹在派"}{lastMs !== null ? ` · ${ageText(now - lastMs)}` : ""}</span>
        <span className={`status-word compact-task-status ${/没做成|失败|驳回/.test(statusWord) ? "fail" : bucket === "gate" || stale || /停住|等待|待/.test(statusWord) ? "wait" : bucket === "doing" ? "run" : bucket === "done" ? "done" : ""}`}>{statusWord}</span>
        <span
          aria-hidden="true"
          className="shrink-0 text-[var(--faint)]"
        >
          ›
        </span>
      </button>
      {open && (
        <HomeSubpage title={plainTaskTitle(t)} onClose={() => setOpen(false)}>
        <div className="grp px-4 py-3 space-y-2"><p className="text-[16px] font-semibold break-words">{plainTaskTitle(t)}</p><p className="text-sm text-[var(--dim)]">{t.owner ? displayName(t.owner) : "统筹在派"} · {statusWord}</p></div>
        <div className="grp compact-task-body px-4 py-3">
          {(() => { const story = plainTaskStory({ title: plainTaskTitle(t), ownerCn: t.owner ? displayName(t.owner) : "", status: t.status, statusWord, stale, acceptance: t.acceptance ? cleanRecordText(t.acceptance) : "", evidence: t.evidence ? cleanRecordText(t.evidence) : "", statusNote: t.statusNote ? cleanRecordText(t.statusNote) : "", decided }); return (
          <div className="space-y-1 text-[15px] leading-6">
            <p className="text-[var(--dim)]">{story.cause}</p>
            <p className="text-[var(--text)]">{story.progress}</p>
            <p className={story.hers ? "font-semibold text-[var(--accent)]" : "text-[var(--dim)]"}>{story.decision}</p>
          </div> ); })()}
          <div aria-label={`现在到哪一步：${stages[stageIdx]?.label ?? statusWord}`} className="flex items-center gap-1 pt-1">
            {stages.map((s, i) => (
              <span key={s.id} className="flex min-w-0 flex-1 flex-col items-center gap-1">
                <span aria-hidden="true" className="h-1.5 w-full rounded-full" style={{ background: i <= stageIdx ? "var(--accent)" : "var(--surface-alt)" }} />
                <span className={`whitespace-nowrap text-[11px] leading-4 ${i === stageIdx ? "font-bold text-[var(--accent)]" : "text-[var(--faint)]"}`}>{s.label}</span>
              </span>
            ))}
          </div>
          <div className="rounded-2xl bg-[var(--surface-alt)] px-3.5 py-3">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[14px] leading-6">
              <span className="text-[var(--dim)]">负责</span>
              <b className="text-[var(--text)]">{t.owner ? displayName(t.owner) : "还没派人"}</b>
              {t.reviewer && <><span aria-hidden="true" className="text-[var(--faint)]">→</span><span className="text-[var(--dim)]">验收</span><b className="text-[var(--text)]">{displayName(t.reviewer)}</b></>}
              <button type="button" aria-expanded={assignOpen} aria-label={`${t.owner ? "换人派" : "派给谁"}：${plainTaskTitle(t)}`} onClick={() => { setAssignOpen((v) => !v); setPendingAssignee(""); }} className="ml-auto flex min-h-[48px] items-center rounded-full bg-[var(--surface)] px-4 py-2 text-[14px] font-medium text-[var(--text)]">
                {assignOpen ? "收起" : t.owner ? "换人派" : "派给谁"}
              </button>
            </div>
            {assignOpen && (
              <div className="mt-1">
                <div className="flex flex-wrap gap-2" role="group" aria-label="选派给谁">
                  {bots.filter((b) => b.name !== t.owner).slice(0, 12).map((b) => (
                    <button key={b.name} type="button" aria-pressed={pendingAssignee === b.name} aria-label={`拟派给${displayName(b.name)}${b.fn ? `，${b.fn}` : ""}${b.running ? "，正在干" : b.stale ? "，可能卡住" : ""}`} onClick={() => setPendingAssignee(b.name)} className={`flex min-h-[48px] items-center gap-1.5 rounded-full px-4 py-2 text-[14px] font-medium ${pendingAssignee === b.name ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text)]"}`}>
                      <span aria-hidden="true" style={{ color: b.running ? "var(--green, #2e9e5b)" : b.stale ? "var(--amber, #c98a1b)" : "var(--faint)" }}>●</span>
                      {displayName(b.name)}{b.fn ? <span className="text-[12px] opacity-70">{b.fn}</span> : null}
                    </button>
                  ))}
                  <button type="button" aria-pressed={pendingAssignee === "__chief__"} aria-label="交给负责人定派给谁" onClick={() => setPendingAssignee("__chief__")} className={`flex min-h-[48px] items-center rounded-full px-4 py-2 text-[14px] font-medium ${pendingAssignee === "__chief__" ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text)]"}`}>交给负责人定</button>
                </div>
                {pendingAssignee && (
                  <button type="button" aria-label={pendingAssignee === "__chief__" ? "确认：交给负责人定派给谁" : `确认派给${displayName(pendingAssignee)}`} onClick={() => { setOpen(false); onComposeTask(t, pendingAssignee === "__chief__" ? "这件派给谁由负责人定，定了告诉我派给了谁、什么时候交。" : `把这件${t.owner ? `从${displayName(t.owner)}改派` : "派"}给${displayName(pendingAssignee)}，交接清楚：做到什么样、什么时候交，派完回我一句。`); }} className="mt-2 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-5 py-3 text-[16px] font-medium text-[var(--on-accent)]">
                    {pendingAssignee === "__chief__" ? "确认：交给负责人定" : `确认派给${displayName(pendingAssignee)}`}
                  </button>
                )}
                <p className="mt-1.5 text-[12px] leading-5 text-[var(--faint)]">确认后发给总指挥去派，派完负责人才会变。</p>
              </div>
            )}
          </div>
          {bucket === "gate" && !decided && (
            <div aria-label="直接拍板" className="rounded-2xl ring-1 ring-[var(--accent)] px-3.5 py-3">
              {sentChoice ? (
                <>
                  <p className="text-[15px] font-medium text-[var(--text)]">已定：{sentChoice}。存好了，也发给总指挥了。</p>
                  <button type="button" disabled={choiceBusy} aria-label={`撤销决定：${sentChoice}（${plainTaskTitle(t)}）`} onClick={() => void undoChoice()} className="mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-60">{choiceBusy ? "撤销中…" : "点错了，撤销"}</button>
                </>
              ) : pendingChoice ? (
                <>
                  <p className="text-[15px] font-medium text-[var(--text)]">拟提交：{pendingChoice}。点了确认才生效。</p>
                  <div className="mt-2 flex gap-2">
                    <button type="button" disabled={choiceBusy} aria-label={`确认提交决定：${pendingChoice}`} onClick={() => void submitChoice()} className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-5 py-3 text-[16px] font-medium text-[var(--on-accent)] disabled:opacity-60">{choiceBusy ? "保存中…" : "确认提交"}</button>
                    <button type="button" disabled={choiceBusy} aria-label="再想想，先不提交" onClick={() => setPendingChoice("")} className="flex min-h-[52px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-5 py-3 text-[16px] font-medium text-[var(--text)] disabled:opacity-60">再想想</button>
                  </div>
                </>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {[{ value: "就按这个做", label: "批准 · 就按这个做" }, { value: "先别做", label: "先别做" }, { value: "先放着，我再想想", label: "先放着" }, { value: "交给负责人定", label: "交给负责人定" }].map((o) => (
                    <button key={o.value} type="button" aria-label={`决定：${o.label}（${plainTaskTitle(t)}）`} onClick={() => setPendingChoice(o.value)} className={`flex min-h-[52px] flex-1 items-center justify-center whitespace-nowrap rounded-full px-4 py-3 text-[15px] font-medium ${o.value === "就按这个做" ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"}`}>{o.label}</button>
                  ))}
                </div>
              )}
              {choiceError && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{choiceError}</p>}
            </div>
          )}
          <details className="compact-detail"><summary>派发与模型规则</summary><RouteLine snap={snap} t={t} /></details>
          {t.acceptance && (
            <div>
              <p className="text-[13px] font-semibold text-[var(--faint)]">要做什么 · 目标</p>
              <ExpandableText text={cleanRecordText(t.acceptance)} />
            </div>
          )}
          {t.evidence && (
            <div>
              <p className="text-[13px] font-semibold text-[var(--faint)]">完成了什么</p>
              <ExpandableText text={cleanRecordText(t.evidence)} />
            </div>
          )}
          {t.statusNote && (
            <div>
              <p className="text-[13px] font-semibold text-[var(--faint)]">备注</p>
              <ExpandableText text={cleanRecordText(t.statusNote)} />
            </div>
          )}
          {t.reviewer && (
            <p className="text-[14px] leading-6 text-[var(--dim)]">
              验收人：{displayName(t.reviewer)}
            </p>
          )}
          <div className="compact-actions">
            {actions.map((a) => (
              <button
                key={a.label}
                type="button"
                aria-label={`${a.label}：${plainTaskTitle(t)}`}
                onClick={() => {setOpen(false); a.run();}}
                className={`compact-action ${
                  a.primary
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}
              >
                {a.label}
              </button>
            ))}
          </div>
        </div>
        </HomeSubpage>
      )}
    </article>
  );
}

const mobileTaskListState:{bucket:TaskBucket|"all";query:string;caps:Record<string,number>;owner:string}={bucket:"all",query:"",caps:{},owner:""};
let mobileLensMode: LensMode = "list";
function MobileTasks({
  snap,
  bots,
  chiefName,
  onOpenTask,
  onTalkTask,
  onGoDecision,
  onComposeTask,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onQuickAsk,
}: {
  snap: Snapshot;
  bots: Bot[];
  chiefName: string;
  onOpenTask: (t: Task) => void;
  onTalkTask: (t: Task) => void;
  onGoDecision: () => void;
  onComposeTask: (t: Task, verb: string) => void;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onQuickAsk: (text: string) => void;
}) {
  const [lensMode,setLensMode] = useState<LensMode>(()=>mobileLensMode);
  const now = useNow(30000);
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden, decided } = useDecisionsCtx();
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  const [bucket, setBucket] = useState<TaskBucket | "all">(()=>mobileTaskListState.bucket);
  const [query, setQuery] = useState(()=>mobileTaskListState.query);
  const [caps, setCaps] = useState<Record<string, number>>(()=>mobileTaskListState.caps);
  const [ownerFilter, setOwnerFilter] = useState(()=>mobileTaskListState.owner);
  useEffect(()=>{Object.assign(mobileTaskListState,{bucket,query,caps,owner:ownerFilter});},[bucket,query,caps,ownerFilter]);
  const bucketOf = (t: Task): TaskBucket => {
    if (t.status === "待拍板" && !decidedHidden.has(t.id)) return "gate";
    const g = taskGroup(t, now);
    if (g === "done") return "done";
    if (g === "verify") return "verify";
    if (g === "running" || g === "stuck") return "doing";
    return "waiting";
  };
  const q = query.trim().toLowerCase();
  const matches = (t: Task) =>
    (!ownerFilter || (t.owner || "__none__") === ownerFilter) &&
    (!q ||
      `${plainTaskTitle(t)} ${t.title} ${t.owner ? displayName(t.owner) : ""}`
        .toLowerCase()
        .includes(q));
  // 新增：按人看分配——谁手上有几件、谁还没派，一点只看他的。
  const ownerCounts = (() => {
    const m = new Map<string, number>();
    for (const t of snap.tasks) if (bucketOf(t) !== "done") m.set(t.owner || "__none__", (m.get(t.owner || "__none__") ?? 0) + 1);
    return [...m.entries()].sort((a, b) => b[1] - a[1]);
  })();
  const byActivity = (list: Task[]) =>
    [...list].sort(
      (x, y) =>
        (parseTime(y.lastActivityAt) ?? 0) - (parseTime(x.lastActivityAt) ?? 0),
    );
  const groups: { id: TaskBucket; label: string; cap: number }[] = [
    { id: "gate", label: "待我定", cap: 15 },
    { id: "doing", label: "进行中", cap: 15 },
    { id: "verify", label: "等验收", cap: 15 },
    { id: "waiting", label: "还没开始", cap: 15 },
    { id: "done", label: "已完成", cap: 10 },
  ];
  const inBucket = (id: TaskBucket) =>
    byActivity(snap.tasks.filter((t) => bucketOf(t) === id && matches(t)));
  const countOf = (id: TaskBucket | "all") =>
    id === "all"
      ? snap.tasks.length
      : snap.tasks.filter((t) => bucketOf(t) === id).length;
  const visibleGroups = groups.filter(
    (g) => bucket === "all" || bucket === g.id,
  );
  const anyShown = visibleGroups.some((g) => inBucket(g.id).length > 0);
  return (
    <div>
      <WorkLensTabs mode={lensMode} onChange={v=>{mobileLensMode=v;setLensMode(v)}} />
      {lensMode !== "list" ? <WorkLens mode={lensMode} snap={snap} titleOf={plainTaskTitle} displayName={displayName} onOpenTask={onOpenTask}/> : <>
      <p className="page-lede pb-3">
        共 {snap.tasks.length} 件 · 做完 {countOf("done")} 件
        {waiting > 0 ? ` · ${waiting} 等你定` : ""}
        {countOf("doing") > 0 ? ` · ${countOf("doing")} 进行中` : ""}
      </p>
      <div className="sticky top-0 z-10 -mx-1 bg-[var(--bg)] px-1 pb-2.5 pt-1">
        <input
          type="search"
          aria-label="找任务"
          placeholder="找任务，或找负责的人"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="min-h-[52px] w-full bg-[var(--surface)] px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        <div
          className="chips-scroll mt-1.5 flex gap-2 overflow-x-auto pb-0.5"
          role="group"
          aria-label="按状态筛选任务"
        >
          {(
            [
              { id: "all" as const, label: "全部" },
              ...groups.map((g) => ({ id: g.id, label: g.label })),
            ] as { id: TaskBucket | "all"; label: string }[]
          )
            .filter((g) => g.id === "all" || g.id === bucket || countOf(g.id) > 0)
            .map((g) => (
              <button
                key={g.id}
                type="button"
                aria-pressed={bucket === g.id}
                aria-label={`只看${g.label}的任务，共 ${countOf(g.id)} 件`}
                onClick={() => setBucket(g.id)}
                className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
                  bucket === g.id
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface)] text-[var(--dim)]"
                }`}
              >
                {g.label} {countOf(g.id)}
              </button>
            ))}
        </div>
        {ownerCounts.length > 1 && (
          <div className="chips-scroll mt-1 flex gap-2 overflow-x-auto pb-0.5" role="group" aria-label="按负责人筛选任务">
            <button type="button" aria-pressed={!ownerFilter} aria-label="看所有人的任务" onClick={() => setOwnerFilter("")} className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${!ownerFilter ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--dim)]"}`}>所有人</button>
            {ownerCounts.map(([owner, n]) => (
              <button key={owner} type="button" aria-pressed={ownerFilter === owner} aria-label={`只看${owner === "__none__" ? "还没派人" : displayName(owner)}手上的任务，共 ${n} 件`} onClick={() => setOwnerFilter(ownerFilter === owner ? "" : owner)} className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${ownerFilter === owner ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--dim)]"}`}>
                {owner === "__none__" ? "还没派人" : displayName(owner)} {n}
              </button>
            ))}
          </div>
        )}
      </div>
      <div className="space-y-3">
        {visibleGroups.map((g) => {
          const list = inBucket(g.id);
          if (list.length === 0) return null;
          const cap = caps[g.id] ?? g.cap;
          const shown = list.slice(0, cap);
          return (
            <section key={g.id} aria-label={`${g.label}的任务`}>
              <h2 className="px-1 pb-2 text-[17px] font-bold leading-6 text-[var(--text)]">
                {g.label}
                <span className="ml-1.5 text-[13px] font-normal tabular-nums text-[var(--faint)]">
                  {list.length} 件
                </span>
              </h2>
              <div className="compact-list task-list">
                {shown.map((t) => (
                  <MobileTaskCard
                    key={t.id}
                    snap={snap}
                    t={t}
                    now={now}
                    bucket={g.id}
                    decided={decidedHidden.has(t.id)}
                    bots={bots}
                    onOpen={onOpenTask}
                    onTalk={onTalkTask}
                    onGoDecision={onGoDecision}
                    onComposeTask={onComposeTask}
                    onChooseDecision={onChooseDecision}
                    onUndoDecision={onUndoDecision}
                  />
                ))}
                {list.length > shown.length && (
                  <button
                    type="button"
                    aria-label={`展开${g.label}其余 ${list.length - shown.length} 件任务`}
                    onClick={() =>
                      setCaps((prev) => ({ ...prev, [g.id]: cap + 20 }))
                    }
                    className="compact-more"
                  >
                    还有 {list.length - shown.length} 件，展开看
                  </button>
                )}
              </div>
            </section>
          );
        })}
        <details aria-label="任务依赖图" className="fold grp">
          <summary className="fold-head">依赖关系</summary>
          <div className="fold-body space-y-3">
          <TaskDag
            snap={snap}
            now={now}
            chiefName={chiefName}
            onChooseDecision={onChooseDecision}
            onUndoDecision={onUndoDecision}
            onWriteOwn={onWriteOwn}
            onOpenTask={onOpenTask}
          />
          <BrowserTaskCard snap={snap} onAsk={onQuickAsk} />
          </div>
        </details>
      <details className="rounded-[20px] bg-[var(--surface)] px-4 ring-1 ring-[var(--border)]">
        <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--text)]">
          背景：处置区、主动待办、任务树（统筹在处理）
        </summary>
        <div className="pb-3">
          <DispositionCards snap={snap} bots={bots} chiefCn={displayName(chiefName)} />
          <div className="pb-3">
            <OrcaStatusCard snap={snap} />
          </div>
          <InfraTodoSection snap={snap} onGoDecision={onGoDecision} />
          <section aria-label="任务树" className="grp mb-3 px-2 py-2.5">
            <TaskTree snap={snap} onOpenTask={onOpenTask} />
          </section>
        </div>
      </details>
        {!anyShown && (
          <div className="py-12 text-center">
            <p role="status" className="text-[15px] text-[var(--dim)]">
              {q || bucket !== "all" ? "当前筛选没有符合的任务。" : "这里没有任务。"}
            </p>
            {(q || bucket !== "all") && (
              <button
                type="button"
                aria-label="清除任务搜索和状态筛选"
                onClick={() => { setQuery(""); setBucket("all"); setOwnerFilter(""); }}
                className="mt-2 min-h-[48px] rounded-full bg-[var(--surface)] px-4 py-2 text-sm font-medium text-[var(--text)]"
              >
                清除筛选
              </button>
            )}
          </div>
        )}
      </div>
      </>}
    </div>
  );
}

// ---------- 实时搜查（realtime_watch 状态） ----------
// 数据来自后端 realtime_search.py 读 realtime_watch 的账本后写出的快照；
// 「谁在干」放摘要卡，「更多 → 实时搜查」放全部源与变化事件。
type RealtimeSource = {
  name: string;
  url: string;
  type: string;
  interval: number;
  status: "ok" | "nochange" | "error" | "never" | string;
  rawStatus?: string;
  lastCheckedAt: string;
  lastCheckedAgeSec: number | null;
  items: number;
  fails: number;
  lastError: string;
  hub: string;
  nextCheckAt: string;
  baseline: boolean;
  stale: boolean;
  latestEventAt: string;
  latestEventTitle: string;
};
type RealtimeEvent = {
  seq: number;
  at: string;
  source: string;
  sourceUrl?: string;
  kind: string;
  title: string;
  link: string;
  updated: string;
  summaryLen: number;
  diff: string;
};
type RealtimeData = {
  schema: string;
  generatedAt: string;
  stateDir?: string;
  wired?: boolean;
  readError?: string;
  daemon: { running: boolean; pid: number | null; startedAt?: string; logAgeSec?: number | null };
  seq?: number;
  pending?: number;
  counts: {
    sources: number;
    ok: number;
    noChange: number;
    errors: number;
    newEntries: number;
    pageChanges: number;
    hubPushes: number;
  };
  eventsTotal?: number;
  eventsShown?: number;
  lastCheckedAt?: string;
  lastCheckedAgeSec?: number | null;
  sources: RealtimeSource[];
  events: RealtimeEvent[];
  errors: { source: string; error: string }[];
};
const RT_STATUS: Record<string, { text: string; cls: string }> = {
  ok: { text: "正常", cls: "bg-[var(--surface-alt)] text-[var(--green)]" },
  nochange: { text: "没变化", cls: "bg-[var(--surface-alt)] text-[var(--dim)]" },
  error: { text: "失败", cls: "bg-[var(--accent-soft)] text-[var(--red)]" },
  never: { text: "还没查", cls: "bg-[var(--surface-alt)] text-[var(--faint)]" },
};
const RT_KIND: Record<string, string> = {
  new_entry: "新条目",
  page_changed: "页面变化",
  hub_push: "推送到达",
};
const rtStatus = (s: string) => RT_STATUS[s] ?? RT_STATUS.never;
const rtChecked = (iso: string, now: number) => {
  const ms = parseTime(iso);
  return ms === null ? "还没查过" : `${listTimeLabel(iso)} · ${ageText(Math.max(0, now - ms))}`;
};


import { GoalRuntimePanel } from "./ui/GoalRuntimePanel";
import { normalizeGoalRuntime } from "./goalRuntimePolicy";
import { resourceSummary } from "./sanshengPolicy";
const GoalControls=lazy(()=>import("./GoalControls"));
function GoalEntry({resources=false,snapshot}:{resources?:boolean;snapshot?:SanshengData|null}){
  const [open,setOpen]=useState(false);
  const title=resources?"职能保底与资源":"目标指挥台";
  return <div className="grp mb-3 overflow-hidden">
    <HomePageRow title={title} value={resources?"席位 · 线路 · 并发":"计划 · 待办 · 成果 · 终端"} onClick={()=>setOpen(true)}/>
    {open&&<HomeSubpage title={title} onClose={()=>setOpen(false)}>
      <Suspense fallback={<p>正在打开…</p>}><GoalControls resources={resources}/></Suspense>
      {snapshot&&<div className="grp p-4"><GoalRuntimePanel runtime={normalizeGoalRuntime(snapshot.goalRuntime,snapshot.generatedAt)}/></div>}
    </HomeSubpage>}
  </div>
}
// ---------- 三省六部（调度管家制度看板） ----------
// 数据来自后端 sansheng.py 快照；「更多 → 三省六部」看角色/流转/封驳/管家巡检。
type SanshengData = {
  goalRuntime?:unknown; resources?:unknown;
  schema: string; generatedAt: string; wired?: boolean;
  readError?: string; stuckMin?: number;
  roles: { role: string; duty: string; who: string }[];
  departments: { dept: string; duty: string; who: string }[];
  stages: { key: string; label: string; count: number }[];
  tasks: { id: string; title: string; stage: string; dept: string; who: string;
           lastActivityAt: string; rejections?: { reason: string; at: string }[] }[];
  rejections: { task: string; reason: string; at: string }[];
  patrol: { task: string; kind: string; text: string }[];
};
const SS_STAGE: Record<string,string> = { triage:"太子分拣", planning:"中书规划",
  review:"门下审查", dispatch:"尚书派发", executing:"六部执行",
  acceptance:"验收", done:"已完成" };
function SanshengPanel({ data, onRefresh, refreshing }: {
  data: SanshengData | null; onRefresh: () => void; refreshing: boolean;
}) {
  const [stage,setStage]=useState(""); const [tab,setTab]=useState("flow");
  const resources=resourceSummary(data?.resources);
  if (!data) return (
    <section aria-label="三省六部" className="grp px-5 py-4">
      <p className="text-[17px] font-semibold text-[var(--text)]">三省六部</p>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">暂无流转数据。</p>
    </section>);
  return (
    <section aria-label="三省六部" className="grp px-5 py-4">
      <div className="flex items-baseline gap-2">
        <p className="min-w-0 flex-1 text-[17px] font-bold leading-6 text-[var(--text)]">三省六部</p>
        
        <button type="button" onClick={onRefresh} disabled={refreshing}
          className={`ss-refresh shrink-0 text-[13px] font-medium text-[var(--dim)]${refreshing?" ss-refreshing":""}`}>{refreshing ? "刷新中" : "刷新"}</button>
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        太子分拣 → 中书规划 → 门下封驳 → 尚书派发 → 六部执行 → 验收
        
      </p>
      {resources.state==="configured"&&<p className="wx3-meta">已绑定 {resources.boundSeatCount} 席 · 来源 {resources.sourceCount} 个 · 冷却池 {resources.coolingPoolCount} 个 · 临时并发上限 {resources.agentLimit}</p>}
      {data.readError && <details className="wx4-disclosure"><summary>读取失败 · 查看原因<span aria-hidden="true">›</span></summary><p className="wx4-detail text-[13px] text-[var(--dim)]">{data.readError}</p></details>}
      <ApprovedTabs label="组织流转视图" value={tab} onChange={setTab} items={[{id:"flow",label:"流转"},{id:"review",label:`封驳 ${data.rejections.length}`},{id:"patrol",label:`巡检 ${data.patrol.length}`},{id:"roles",label:"职责"}]}/>
      {tab==="flow"&&<><div role="group" aria-label="流转阶段" style={{display:"grid",gridTemplateColumns:"repeat(3,minmax(0,1fr))",gap:8,marginTop:12}}>{data.stages.map((st,i)=><button key={st.key} type="button" className={`ss-stage${stage===st.key?" ss-stage-on":""}`} aria-pressed={stage===st.key} onClick={()=>setStage(stage===st.key?"":st.key)} style={{position:"relative",minHeight:64,padding:8,animationDelay:`${i*60}ms`,border:"1px solid var(--border)",borderRadius:10,background:stage===st.key?"var(--accent)":"var(--surface-alt)",color:stage===st.key?"var(--on-accent)":"var(--text)"}}><span style={{display:"block",fontSize:12}}>{st.label}</span><b key={st.count} className="ss-count" style={{fontSize:22}}>{st.count}</b>{i<data.stages.length-1&&i%3!==2&&<span aria-hidden="true" className="ss-arrow" style={{position:"absolute",right:-9,top:"36%",color:"var(--dim)",zIndex:1,animationDelay:`${i*180}ms`}}>›</span>}</button>)}</div><button className="min-h-[44px] text-sm text-[var(--accent)]" type="button" onClick={()=>setStage("")}>全部阶段</button>
      <p className="mt-4 text-[15px] font-semibold text-[var(--text)]">任务流转</p>
      {data.tasks.filter(t=>!stage||t.stage===stage).length === 0 && <p className="mt-1 text-[14px] text-[var(--dim)]">暂无任务。</p>}
      {data.tasks.filter(t=>!stage||t.stage===stage).map((t,ti) => (
        <div key={t.id} className="ss-task-row mt-2 text-[14px] leading-6" style={{animationDelay:`${Math.min(ti,8)*45}ms`}}>
          <span className="font-medium text-[var(--text)]">{t.title}</span>
          <span className="text-[var(--dim)]"> · {SS_STAGE[t.stage] ?? t.stage} · {t.dept} · {t.who}</span>
        </div>))}
      </>}{tab==="review"&&<><p className="mt-4 text-[15px] font-semibold text-[var(--text)]">门下封驳</p>
      {data.rejections.length === 0 && <p className="mt-1 text-[14px] text-[var(--dim)]">暂无封驳。</p>}
      {data.rejections.map((r, i) => (
        <p key={i} className="mt-1 text-[14px] leading-6 text-[var(--dim)]">{r.task}：{r.reason}</p>))}
      </>}{tab==="patrol"&&<><p className="mt-4 text-[15px] font-semibold text-[var(--text)]">尚书管家巡检</p>
      {data.patrol.length === 0
        ? <p className="mt-1 text-[14px] text-[var(--dim)]">没有卡住的任务。</p>
        : data.patrol.map((n, i) => (
            <p key={i} className="mt-1 text-[14px] leading-6 text-[var(--red)]">{n.task}：{n.text}</p>))}
</>}{tab==="roles"&&<div>      <p className="mt-4 text-[15px] font-semibold text-[var(--text)]">三省与管家</p>
      {data.roles.map((r,ri) => (
        <div key={r.role} className="ss-seat-row mt-2 flex flex-wrap gap-x-2 text-[14px] leading-6" style={{animationDelay:`${Math.min(ri,8)*45}ms`}}>
          <span className="w-12 shrink-0 font-semibold text-[var(--text)]">{r.role}</span>
          <span className="min-w-[52%] flex-1 text-[var(--dim)]">{r.duty}</span>
          <span className="w-full pl-14 text-[var(--dim)]">{r.who}</span>
        </div>))}
      <p className="mt-4 text-[15px] font-semibold text-[var(--text)]">六部专长</p>
      {data.departments.map((d,di) => (
        <div key={d.dept} className="ss-seat-row mt-2 flex flex-wrap gap-x-2 text-[14px] leading-6" style={{animationDelay:`${Math.min(di,8)*45}ms`}}>
          <span className="w-12 shrink-0 font-semibold text-[var(--text)]">{d.dept}</span>
          <span className="min-w-[52%] flex-1 text-[var(--dim)]">{d.duty}</span>
          <span className="w-full pl-14 text-[var(--dim)]">{d.who}</span>
        </div>))}
</div>}
    </section>);
}

function RealtimeSearchCard({
  data,
  now,
  onOpen,
}: {
  data: RealtimeData | null;
  now: number;
  onOpen: () => void;
}) {
  if (!data) {
    return (
      <section aria-label="实时搜查" className="grp px-5 py-4">
        <p className="text-[17px] font-bold leading-6 text-[var(--text)]">实时搜查</p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          暂无搜查数据。
        </p>
      </section>
    );
  }
  const c = data.counts;
  const recent = [...data.events].slice(-3).reverse();
  return (
    <section aria-label="实时搜查" className="grp px-5 py-4">
      <div className="flex items-baseline gap-2">
        <p className="min-w-0 flex-1 text-[17px] font-bold leading-6 text-[var(--text)]">
          实时搜查
        </p>
        <span
          className={`shrink-0 rounded-full px-2.5 py-1 text-[12px] font-medium ${
            data.daemon.running
              ? "rt-daemon-running bg-[var(--surface-alt)] text-[var(--green)]"
              : "bg-[var(--accent-soft)] text-[var(--red)]"
          }`}
        >
          <span aria-hidden="true" className="rt-daemon-dot">●</span>
          {data.daemon.running ? "常驻在跑" : "常驻没在跑"}
        </span>

      </div>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
        {c.sources} 个源 · 最后查 {rtChecked(data.lastCheckedAt ?? "", now)} ·{" "}
        {data.eventsTotal ?? c.newEntries + c.pageChanges + c.hubPushes} 条变化
        {c.errors > 0 ? ` · ${c.errors} 个源失败` : ""}
      </p>
      {data.sources.length > 0 && (
        <ul className="grp-divide mt-2 border-t border-[var(--border)]">
          {data.sources.slice(0, 5).map((s, si) => {
            const st = rtStatus(s.status);
            return (
              <li
                key={s.url}
                className="rt-card-row flex items-baseline gap-2 py-1.5 text-[14px] leading-5"
                style={{ animationDelay: `${Math.min(si, 8) * 45}ms` }}
              >
                <span className="one-line min-w-0 flex-1 font-medium text-[var(--text)]">
                  {s.name}
                </span>
                <span className="shrink-0 text-[12px] tabular-nums text-[var(--dim)]">
                  {rtChecked(s.lastCheckedAt, now)}
                </span>
                <span
                  className={`shrink-0 rounded-full px-2 py-0.5 text-[12px] font-medium ${st.cls}`}
                >
                  {st.text}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {recent.length > 0 && (
        <div className="mt-2 border-t border-[var(--border)] pt-2">
          <p className="text-[13px] font-semibold text-[var(--text)]">最近变化</p>
          {recent.map((e) => (
            <p
              key={`${e.seq}-${e.source}-${e.at}`}
              className="one-line mt-0.5 text-[13px] leading-5 text-[var(--dim)]"
            >
              <span className="font-medium text-[var(--text)]">{e.source}</span>
              {" · "}
              {e.title || RT_KIND[e.kind] || e.kind}
              {" · "}
              {listTimeLabel(e.at)}
            </p>
          ))}
        </div>
      )}
      <button
        type="button"
        onClick={onOpen}
        className="rt-open-btn mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 text-[15px] font-medium text-[var(--accent)]"
      >
        看全部搜查源和变化
      </button>
    </section>
  );
}

function RealtimeSearchPanel({
  data,
  onRefresh,
  refreshing,
}: {
  data: RealtimeData | null;
  onRefresh: () => void;
  refreshing: boolean;
}) {
  const [tab,setTab]=useState("sources"); const [filter,setFilter]=useState("all"); const [source,setSource]=useState("");
  // 2026-12-18 增补（只增加）：刷新动作真结束（或快照生成时间变了）才报
  // 「已刷新」，不拿点击冒充刷新成功；没新数据也只报已刷新。
  const [justUpdated,setJustUpdated]=useState(false);
  const prevGen=useRef<string|undefined>(undefined);
  const wasRefreshing=useRef(false);
  useEffect(()=>{
    const g=data?.generatedAt;
    const genChanged=Boolean(g&&prevGen.current&&prevGen.current!==g);
    const refreshDone=wasRefreshing.current&&!refreshing;
    prevGen.current=g;
    wasRefreshing.current=refreshing;
    if(genChanged||refreshDone){
      setJustUpdated(true);
      const t=setTimeout(()=>setJustUpdated(false),3200);
      return ()=>clearTimeout(t);
    }
  },[data?.generatedAt,refreshing]);
  if (!data) {
    return (
      <section aria-label="实时搜查" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">实时搜查</p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          还没读到搜查数据，稍后再看。
        </p>
      </section>
    );
  }
  const c = data.counts;
  const now = Date.now();
  return (
    <div className="space-y-3">
      <section aria-label="实时搜查概况" className="grp px-5 py-4">
        <div className="flex items-start gap-3">
          <div className="min-w-0 flex-1">
            <p className="text-[17px] font-semibold text-[var(--text)]">实时搜查</p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              {data.daemon.running
                ? `常驻在跑${data.daemon.pid ? ` · pid ${data.daemon.pid}` : ""}`
                : "常驻没在跑"}
              {data.daemon.startedAt ? ` · ${listTimeLabel(data.daemon.startedAt)} 起` : ""}
              {" · "}
              {c.sources} 个源
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              最后查 {rtChecked(data.lastCheckedAt ?? "", now)} ·{" "}
              {data.eventsTotal ?? 0} 条变化
              {data.pending ? ` · ${data.pending} 条待插件取走` : ""}
              {data.seq ? ` · 事件序号到 ${data.seq}` : ""}
            </p>
            {!data.wired && (
              <p
                role="status"
                className="mt-1 text-[13px] leading-5 text-[var(--amber)]"
              >
                暂无实时数据
              </p>
            )}
            {data.readError && <details className="wx4-disclosure"><summary>查看连接失败原因<span aria-hidden="true">›</span></summary><p className="wx4-detail text-[13px] text-[var(--dim)]">{data.readError}</p></details>}
          </div>
          <button
            type="button"
            aria-label="刷新实时搜查"
            aria-busy={refreshing || undefined}
            disabled={refreshing}
            onClick={onRefresh}
            className={`rt-refresh flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--accent)]${refreshing ? " rt-refreshing" : ""}${justUpdated && !refreshing ? " rt-updated" : ""}`}
          >
            <span aria-hidden="true" className="rt-refresh-ico">↻</span>
            {refreshing ? "刷新中" : justUpdated ? "已刷新" : "刷新"}
          </button>
        </div>
      </section>

      <ApprovedTabs label="实时搜查视图" value={tab} onChange={setTab} items={[{id:"sources",label:`监控源 ${data.sources.length}`},{id:"events",label:`变化 ${data.events.length}`},{id:"errors",label:`失败 ${data.errors.length}`}]}/>
      {tab==="sources"&&<section aria-label="搜查源" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">搜查源</p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          每个源的最后查时间、状态和条目数。
        </p>
        {data.sources.length === 0 ? (
          <p className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
            还没有搜查源。
          </p>
        ) : (
          <div><ApprovedTabs label="监控状态筛选" value={filter} onChange={setFilter} items={[{id:"all",label:"全部"},{id:"bad",label:"异常"},{id:"unknown",label:"未知"}]}/><div style={{display:"grid",gridTemplateColumns:"repeat(2,minmax(0,1fr))",gap:8,marginTop:12}}>{data.sources.filter(s=>filter==="all"||(filter==="bad"&&(s.status==="error"||s.stale))||(filter==="unknown"&&!['ok','nochange','error'].includes(s.status))).map((s,si)=>{const rtCls=s.stale?"rt-stale":s.status==="error"?"rt-error":s.status==="ok"?"rt-ok":s.status==="nochange"?"rt-nochange":"rt-never";const freshPct=s.lastCheckedAgeSec===null||!s.interval?0:Math.max(4,Math.min(100,100*(1-s.lastCheckedAgeSec/(3*s.interval))));return <button key={s.url} type="button" onClick={()=>setSource(s.url)} aria-label={`监控源 ${s.name}`} aria-pressed={source===s.url} className={`rt-source-card ${rtCls}`} style={{minHeight:76,textAlign:"left",border:"1px solid var(--border)",borderRadius:10,padding:10,animationDelay:`${Math.min(si,8)*55}ms`}}><span style={{color:s.status==="error"?"var(--red)":s.stale?"var(--amber)":s.status==="ok"?"var(--green)":"var(--dim)"}}><span aria-hidden="true" className="rt-dot">●</span> {s.stale?"可能过期":rtStatus(s.status).text}</span><b style={{display:"block",overflowWrap:"anywhere"}}>{s.name}</b><span className="rt-source-meta">{rtChecked(s.lastCheckedAt,now)}</span><span aria-hidden="true" className="rt-fresh"><span className={`rt-fresh-fill ${rtCls}`} style={{width:`${freshPct}%`}}/></span></button>;})}</div>{!data.sources.some(s=>filter==="all"||(filter==="bad"&&(s.status==="error"||s.stale))||(filter==="unknown"&&!['ok','nochange','error'].includes(s.status)))&&<p className="wx3-meta">此分类没有监控源。</p>}{data.sources.filter(s=>s.url===source).map(s=><HomeSubpage key={s.url} title={s.name} onClose={()=>setSource("")} nested><section className="grp px-4 py-3"><DetailLine label="状态" value={rtStatus(s.status).text}/><DetailLine label="最后检查" value={rtChecked(s.lastCheckedAt,now)}/><DetailLine label="间隔（秒）" value={String(s.interval??"未知")}/><DetailLine label="条目" value={String(s.items??"未知")}/><DetailLine label="连续失败" value={String(s.fails??"未知")}/>{s.hub&&<DetailLine label="推送 hub" value={s.hub}/>}<DetailLine label="错误" value={s.lastError||"未记录"}/>{s.stale&&<p>超过三个间隔没查，可能卡住。</p>}</section></HomeSubpage>)}</div>
        )}
      </section>}

      {tab==="events"&&<section aria-label="变化事件" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">变化事件</p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          最近的在前。
        </p>
        {data.events.length === 0 ? (
          <p className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
            还没有变化事件。源有更新时这里会出现。
          </p>
        ) : (
          <ol className="mt-2 border-t border-[var(--border)]">
            {[...data.events].reverse().map((e, ei) => (
              <li
                key={`${e.seq}-${e.source}-${e.at}`}
                className="rt-event-row border-b border-[var(--border)] py-2.5 last:border-b-0"
                style={{ animationDelay: `${Math.min(ei, 8) * 45}ms` }}
              >
                <div className="flex items-baseline gap-2">
                  <span className="min-w-0 flex-1 text-[15px] font-semibold leading-5 text-[var(--text)]">
                    {e.title || RT_KIND[e.kind] || e.kind}
                  </span>
                  <span className="shrink-0 text-[12px] tabular-nums text-[var(--dim)]">
                    {listTimeLabel(e.at)}
                  </span>
                </div>
                <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
                  {e.source} · {RT_KIND[e.kind] ?? (e.kind || "事件")}
                  {e.seq ? ` · #${e.seq}` : ""}
                </p>
                {e.link && (
                  <a
                    href={e.link}
                    target="_blank"
                    rel="noreferrer"
                    className="mt-0.5 block min-h-[32px] truncate text-[13px] leading-5 text-[var(--accent)]"
                  >
                    {e.link}
                  </a>
                )}
                {e.diff && (
                  <details className="mt-1">
                    <summary className="min-h-[32px] cursor-pointer text-[13px] leading-5 text-[var(--accent)]">
                      看改动
                    </summary>
                    <pre className="mt-1 max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-[12px] bg-[var(--surface-alt)] p-3 text-[12px] leading-5 text-[var(--text)]">
                      {e.diff}
                    </pre>
                  </details>
                )}
              </li>
            ))}
          </ol>
        )}
        {data.events.length > 0 && data.eventsTotal && data.eventsTotal > data.events.length && (
          <p className="mt-2 text-[13px] leading-5 text-[var(--faint)]">
            只显示最近 {data.events.length} 条，共 {data.eventsTotal} 条。
          </p>
        )}
      </section>}

      {tab==="errors" && (
        <section aria-label="搜查错误" className="grp px-5 py-4">
          <p className="text-[17px] font-semibold text-[var(--text)]">失败的源</p>
          {data.errors.length===0&&<p className="wx3-meta">没有失败的源。</p>}<ul className="grp-divide mt-2 border-t border-[var(--border)]">
            {data.errors.map((e, i) => (
              <li key={`${e.source}-${i}`} className="rt-error-row py-2 text-[14px] leading-6" style={{ animationDelay: `${Math.min(i, 8) * 45}ms` }}>
                <span className="font-semibold text-[var(--text)]">{e.source}</span>
                <span className="text-[var(--red)]"> · {e.error}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function MobileAgents({
  snap,
  bots,
  chief,
  fnOrder,
  honors,
  tasks,
  rooms,
  dataMs,
  now,
  pushMode,
  realtime,
  onOpenRealtime,
  onSingle,
  onProfile,
  onOpenRoom,
  onOpenHonors,
}: {
  snap: Snapshot;
  bots: Bot[];
  chief: Bot | null;
  fnOrder: string[];
  honors: Map<string, HonorRow>;
  tasks: Task[];
  rooms: RoomListItem[];
  // 数据本身的更新时间（心跳/文件时间取新），不是页面读取时间。
  dataMs: number | null;
  now: number;
  // SSE 推送真状态：live=推送中，fallback=SSE 没接上明标轮询，off=自动关。
  pushMode?: "live" | "fallback" | "off";
  realtime: RealtimeData | null;
  onOpenRealtime: () => void;
  onSingle: (bot: Bot) => void;
  onProfile: (bot: Bot) => void;
  onOpenRoom: (room: RoomRef) => void;
  onOpenHonors: () => void;
}) {
  const { displayName } = usePrefsCtx();
  void onSingle;
  const [query, setQuery] = useState("");
  const [backstage,setBackstage]=useState(false);
  const [backTab,setBackTab]=useState("run");
  const [onlyRunning, setOnlyRunning] = useState(false);
  const [showAllStuck, setShowAllStuck] = useState(false);
  // 2026-12-18 增补（只增加）：状态筛选片 + 最近活动优先，原列表/群行原样。
  const [statusFilter, setStatusFilter] = useState<"" | "running" | "stuck" | "idle">("");
  const [sortRecent, setSortRecent] = useState(false);
  // 首屏汇总口径（与下面列表同一套三档，buildBots 算好）：10 分钟内
  // 有活动 = 在干；10–30 分钟 = 可能卡住；超 30 分钟/没记录 = 已停，
  // 不算在干。等验收 = VERIFYING 任务件数。
  const runningBots = bots.filter((b) => b.running);
  // 首屏在干以实时会话为准（sessions-live 30 秒一更）；名册口径只作补充，
  // 不再让历史名册的「0 人在干」盖住真正在干的会话。
  const liveRunning = snap.sessionsLive.counts.running;
  const stuckBots = bots
    .filter((b) => b.stale)
    .sort((a, b) => (parseTime(a.last) ?? 0) - (parseTime(b.last) ?? 0));
  const verifyingTasks = tasks.filter((t) => t.status === "VERIFYING");
  const shownStuck = showAllStuck ? stuckBots : stuckBots.slice(0, 3);
  // Member lists fold by default: first screen is one row per cluster
  // （群名 + 人数 + 在干活几人）, tap to see the people.
  const q = query.trim().toLowerCase();
  const statusOf = (b: Bot) => b.running ? "running" : b.stale ? "stuck" : "idle";
  const matches = (b: Bot) =>
    (!onlyRunning || b.running) &&
    (!statusFilter || statusOf(b) === statusFilter) &&
    (!q || `${displayName(b.name)} ${b.fn}`.toLowerCase().includes(q));
  const clusters = clusterGroups(bots.filter(matches), fnOrder);
  const flatBots = clusters.flatMap((c) => c.bots);
  const shownBots = sortRecent
    ? [...flatBots].sort((a, b) => (parseTime(b.last) ?? 0) - (parseTime(a.last) ?? 0))
    : flatBots;
  const filtering = Boolean(q || onlyRunning || statusFilter || sortRecent);
  const clearFilters = () => { setQuery(""); setOnlyRunning(false); setStatusFilter(""); setSortRecent(false); };
  const row = (b: Bot) => {
    const line = b.running && b.task
      ? `正在干活：${cleanRecordText(b.task)}`
      : b.stale
        ? "可能卡住了，10 分钟以上没动静"
        : b.stopped
          ? "已停 · 旧记录，不算在干"
          : b.latest || b.thinking
          ? cleanRecordText(b.latest || b.thinking)
          : `做${fnLabel(b.fn)}这块`;
    const h = honors.get(b.name);
    const mc = h ? h.autoMedals.length + h.medals.length : 0;
    return (
      <button
        key={b.name}
        type="button"
        aria-label={`看${displayName(b.name)}的档案`}
        onClick={() => onProfile(b)}
        className="person-row flex w-full items-center text-left hover:bg-[var(--surface-alt)]"
      >
        <Avatar name={b.name} running={b.running} chief={b.name === chief?.name} size={44} />
        <span className="min-w-0 flex-1">
          <span className="compact-person-head">
            <span className="one-line min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
              {displayName(b.name)}
              {b.name === chief?.name && (
                <span className="ml-1.5 text-[13px] font-normal text-[var(--faint)]">总指挥</span>
              )}
              {h && !(h.tier === "新手" && mc === 0) && (
                <span className="ml-1.5 rounded-full bg-[var(--surface-alt)] px-2 py-0.5 align-middle text-xs font-medium text-[var(--accent)]">
                  <TierTag tier={h.tier} /> · {h.total} 分{mc > 0 ? ` · ${mc} 章` : ""}
                </span>
              )}
            </span>
            <span className={`person-status ${b.running ? "run" : b.stale ? "stuck" : b.stopped ? "stop" : ""}`}>
              {b.running ? "在干" : b.stale ? "可能卡住" : b.stopped ? "已停" : "待命"}
            </span>
          </span>
          <span className="one-line mt-0.5 block text-[14px] leading-5 text-[var(--dim)]">
            {fnLabel(b.fn)} · {line}
          </span>
          {b.last && <span className="compact-meta block">最近活动 {listTimeLabel(b.last)}</span>}
          {(() => {
            const lastMs = parseTime(b.last);
            if (lastMs === null) return null;
            const ageMin = Math.max(0, (now - lastMs) / 60000);
            const pct = ageMin <= 10 ? 100 - ageMin * 3 : ageMin <= 30 ? 70 - (ageMin - 10) * 2 : Math.max(8, 30 - (ageMin - 30) / 6);
            return <span aria-hidden="true" className="fresh-track"><span
              className={`fresh-fill ${ageMin <= 10 ? "run" : ageMin <= 30 ? "stuck" : "stop"}`}
              style={{ width: `${pct}%` }} /></span>;
          })()}
        </span>
      </button>
    );
  };
  const topHonor = [...honors.values()].sort((a, b) => b.total - a.total)[0];
  return (
    <div>
      <div className="mb-3 space-y-3">
        <QueueBoard bots={bots} />
        <section className="grp"><HomePageRow title="统筹后台情况" value={`${liveRunning} 个会话在干`} onClick={()=>setBackstage(true)}/></section>
        {backstage&&<HomeSubpage title="统筹后台情况" onClose={()=>setBackstage(false)}><ApprovedTabs label="后台情况分类" value={backTab} onChange={setBackTab} items={[{id:"run",label:"运行"},{id:"resource",label:"资源"},{id:"event",label:"巡检与动态"}]}/>
          {backTab==="run"&&<><SessionsLiveCard snap={snap}/><AgentMsgSection bots={bots}/><OrcaStatusCard snap={snap}/></>}
          {backTab==="resource"&&<><ContextPolicyCard snap={snap}/><ContextLogCard snap={snap}/></>}
          {backTab==="event"&&<><PatrolCard snap={snap} pushMode={pushMode}/><RealtimeSearchCard data={realtime} now={now} onOpen={()=>{setBackstage(false);onOpenRealtime();}}/></>}
        </HomeSubpage>}

      </div>
      {/* 首屏先给结论：几人在干、几人可能卡住、几人等验收；
          可能卡住的人紧跟置顶，一行一人，标最后活动时间。 */}
      <section aria-label="谁在干汇总" className="grp mb-3 px-4 py-3.5">
        <p className="text-[17px] font-bold leading-6 text-[var(--text)]">
          {liveRunning} 个会话在干
          {runningBots.length > 0 ? ` · ${runningBots.length} 个名册在干` : ""}
          {stuckBots.length > 0 ? ` · ${stuckBots.length} 人可能卡住` : ""}
          {verifyingTasks.length > 0 ? ` · ${verifyingTasks.length} 件等验收` : ""}
        </p>
        <p
          role="status"
          className="mt-0.5 text-[13px] leading-5 tabular-nums text-[var(--dim)]"
        >
          {dataMs !== null
            ? `数据更新 ${clockText(new Date(dataMs).toISOString())} · ${ageText(now - dataMs)} · ${pushMode === "live" ? "实时更新中" : pushMode === "off" ? "自动更新已关" : "20 秒刷新一次"}`
            : `数据更新时间未知 · ${pushMode === "live" ? "实时更新中" : pushMode === "off" ? "自动更新已关" : "20 秒刷新一次"}`}
        </p>
        {stuckBots.length > 0 && (
          <div className="grp-divide mt-2 border-t border-[var(--border)]">
            {shownStuck.map((b) => {
              const lastMs = parseTime(b.last);
              return (
                <button
                  key={b.name}
                  type="button"
                  aria-label={`看${displayName(b.name)}的档案，他可能卡住了`}
                  onClick={() => onProfile(b)}
                  className="flex min-h-[56px] w-full items-center gap-3 py-2 text-left"
                >
                  <Avatar
                    name={b.name}
                    running={false}
                    chief={b.name === chief?.name}
                    size={40}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5 text-[15px] font-semibold leading-5 text-[var(--text)]">
                      <span className="shrink-0 whitespace-nowrap">{displayName(b.name)}</span>
                      <span className="shrink-0 whitespace-nowrap rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--amber)]">
                        可能卡住
                      </span>
                    </span>
                    <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
                      {b.task
                        ? cleanRecordText(b.task)
                        : b.latest || b.thinking
                          ? cleanRecordText(b.latest || b.thinking)
                          : `做${fnLabel(b.fn)}这块`}
                    </span>
                  </span>
                  <span className="shrink-0 text-right text-[12px] leading-4 tabular-nums text-[var(--dim)]">
                    <span className="block">最后活动</span>
                    <span className="block font-medium text-[var(--text)]">
                      {lastMs !== null
                        ? `${chatTimeLabel(b.last)} · ${ageText(Date.now() - lastMs)}`
                        : "没记录"}
                    </span>
                  </span>
                </button>
              );
            })}
            {stuckBots.length > 3 && (
              <button
                type="button"
                aria-label={
                  showAllStuck
                    ? "收起可能卡住的人"
                    : `展开其余 ${stuckBots.length - 3} 个可能卡住的人`
                }
                aria-expanded={showAllStuck}
                onClick={() => setShowAllStuck((v) => !v)}
                className="flex min-h-[48px] w-full items-center justify-center py-2 text-[15px] font-medium text-[var(--accent)]"
              >
                {showAllStuck
                  ? "收起"
                  : `还有 ${stuckBots.length - 3} 人可能卡住，展开看`}
              </button>
            )}
          </div>
        )}
      </section>
      <button
        type="button"
        aria-label="打开奖惩榜：积分排行榜、授勋章、扣分"
        onClick={onOpenHonors}
        className="grp mb-3 flex min-h-[60px] w-full items-center gap-3 px-4 py-2.5 text-left"
      >
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-[var(--accent)] text-[var(--on-accent)]">
          <Icon d={ICON.medal} size={22} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block text-[16px] font-bold leading-6 text-[var(--text)]">
            奖惩榜
          </span>
          <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
            {topHonor
              ? `第一 ${displayName(topHonor.bot.name)} ${topHonor.total} 分 · 点开授勋章`
              : "积分排行榜 · 点开授勋章"}
          </span>
        </span>
        <Icon d={ICON.chevRight} size={18} />
      </button>
      <div className="flex items-center gap-2">
        <input
          type="search"
          aria-label="按名字找人"
          placeholder="按名字找人"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="min-h-[48px] min-w-0 flex-1 bg-[var(--surface)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        {query && (
          <button type="button" aria-label="清空找人" onClick={() => setQuery("")}
            className="grid h-12 w-11 shrink-0 place-items-center rounded-full bg-[var(--surface)] text-[var(--dim)]">
            <Icon d={ICON.x} size={18} />
          </button>
        )}
        <button
          type="button"
          aria-pressed={onlyRunning}
          onClick={() => { setOnlyRunning((v) => !v); setStatusFilter(""); }}
          className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-3.5 py-2 text-sm font-medium ${
            onlyRunning
              ? "bg-[var(--accent)] text-[var(--on-accent)]"
              : "bg-[var(--surface)] text-[var(--dim)]"
          }`}
        >
          只看在干活的
        </button>
      </div>
      <div className="chips-scroll dyn-chips" role="group" aria-label="按状态筛选">
        {([
          ["", "全部", bots.length],
          ["running", "在干", bots.filter((b) => statusOf(b) === "running").length],
          ["stuck", "可能卡住", bots.filter((b) => statusOf(b) === "stuck").length],
          ["idle", "待命", bots.filter((b) => statusOf(b) === "idle").length],
        ] as const).map(([id, label, count]) => (
          <button key={label} type="button" aria-pressed={statusFilter === id && !onlyRunning}
            onClick={() => { setStatusFilter(id); setOnlyRunning(false); }}
            className={`dyn-chip ${statusFilter === id && !onlyRunning ? "on" : ""}`}>
            {label}<span className="dyn-chip-n">{count}</span>
          </button>
        ))}
        <button type="button" aria-pressed={sortRecent} onClick={() => setSortRecent((v) => !v)}
          className={`dyn-chip ${sortRecent ? "on" : ""}`}>最近活动优先</button>
      </div>
      {filtering && (
        <p role="status" className="dyn-result-count">
          显示 {shownBots.length} 人
          <button type="button" onClick={clearFilters} className="dyn-clear">清除筛选</button>
        </p>
      )}
      <div className="grp grp-divide mt-3">
        {filtering
          ? shownBots.map(row)
          : clusters.map((c) => {
          const room = rooms.find((r) => r.id === `cluster:${c.fn}`);
          const pv = groupPreview(c.bots, room, displayName);
          return (
            <GroupRow
              key={c.fn}
              title={`${fnLabel(c.fn)}群`}
              count={
                c.bots.length -
                (chief && c.bots.some((b) => b.name === chief.name) ? 1 : 0)
              }
              faces={c.bots.map((b) => b.name)}
              running={c.bots.some((b) => b.running)}
              preview={pv.text}
              at={pv.at}
              unreplied={room?.unreplied ?? 0}
              onOpen={() =>
                onOpenRoom(
                  clusterRoomRef(
                    c.fn,
                    bots.filter((b) => b.fn === c.fn),
                    displayName,
                  ),
                )
              }
            />
          );
        })}
        {clusters.length === 0 && (
          <div className="py-10 text-center">
            <p className="text-[15px] text-[var(--dim)]">没有这样的人。</p>
            {filtering && <button type="button" onClick={clearFilters}
              className="mt-3 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-5 text-[15px] font-medium text-[var(--accent)]">
              清除筛选，看全部</button>}
          </div>
        )}
      </div>
    </div>
  );
}

// ---------- 奖惩制度：积分 / 勋章 / 排行榜 ----------
// 基础分按真实记录实时算，不落库、不编造：
//   交付：每件做完（他负责）+30；已交、等验收 +10
//   质量：每件他验收且已做完 +15，最多算 90（总指挥验收几十件不爆表）
//   贡献：想法路线记录每条 +1，最多算 120（防刷屏，交付才是大头）
// 亲授分：我亲手授勋章/加分/扣分，存服务端、带理由、可查可撤销。
// 总分 = 基础分 + 亲授分；等级随总分升降，扣分只降分降级，不羞辱。
type Award = ApiResponse<typeof api, "getAwards">["awards"][number];

const GRANT_MEDALS = [
  { id: "gongxun", name: "功勋章", char: "功", points: 50, hint: "大事办成了" },
  { id: "qiaosi", name: "巧思章", char: "巧", points: 30, hint: "办法想得妙" },
  { id: "jiuhuo", name: "救火章", char: "救", points: 30, hint: "关键时刻顶上" },
  { id: "dandang", name: "担当章", char: "担", points: 20, hint: "主动扛事" },
  { id: "xixin", name: "细心章", char: "细", points: 20, hint: "查得细、没漏" },
] as const;
const grantMedalOf = (id: string) => GRANT_MEDALS.find((m) => m.id === id);

type AutoMedal = { id: string; name: string; char: string; hint: string };
const AUTO_MEDALS: (AutoMedal & { earned: (h: HonorRow) => boolean })[] = [
  { id: "shoujiao", name: "首交付", char: "交", hint: "做完第一件事", earned: (h) => h.doneCount >= 1 },
  { id: "nengshou", name: "交付能手", char: "能", hint: "做完 3 件事", earned: (h) => h.doneCount >= 3 },
  { id: "dingliang", name: "顶梁章", char: "梁", hint: "做完 6 件事", earned: (h) => h.doneCount >= 6 },
  { id: "baguan", name: "严把关", char: "关", hint: "验收通过 3 件", earned: (h) => h.reviewCount >= 3 },
  { id: "xiangfa", name: "想法多", char: "想", hint: "记录满 100 条", earned: (h) => h.bot.count >= 100 },
  { id: "xiangfawang", name: "想法王", char: "王", hint: "记录满 300 条", earned: (h) => h.bot.count >= 300 },
];

const tierOf = (total: number): string =>
  total >= 180 ? "主干" : total >= 110 ? "骨干" : total >= 60 ? "干将" : total >= 25 ? "帮手" : "新手";

type HonorRow = {
  bot: Bot;
  doneCount: number;
  reviewCount: number;
  delivery: number;
  quality: number;
  contribution: number;
  granted: number;
  total: number;
  tier: string;
  autoMedals: AutoMedal[];
  medals: Award[];
};

const isCollectiveKey = (name: string) =>
  /未逐目录|未记录|汇总|审计口径|查不到|未署名/.test(name);

function computeHonors(bots: Bot[], snap: Snapshot, awards: Award[]): HonorRow[] {
  const rows = bots
    .filter((bot) => !isCollectiveKey(bot.name))
    .map((bot) => {
    const mine = snap.tasks.filter((t) => t.owner === bot.name);
    const doneCount = mine.filter((t) => t.status === "DONE").length;
    const waitingCount = mine.filter((t) => t.status === "VERIFYING").length;
    const reviewCount = snap.tasks.filter(
      (t) => t.reviewer === bot.name && t.status === "DONE",
    ).length;
    const delivery = Math.min(doneCount * 30 + waitingCount * 10, 180);
    const quality = Math.min(reviewCount * 15, 90);
    const contribution = Math.min(bot.count, 120);
    const myAwards = awards.filter((a) => a.botKey === bot.name);
    const granted = myAwards.reduce((s, a) => s + a.points, 0);
    const total = delivery + quality + contribution + granted;
    const row: HonorRow = {
      bot,
      doneCount,
      reviewCount,
      delivery,
      quality,
      contribution,
      granted,
      total,
      tier: tierOf(total),
      autoMedals: [],
      medals: myAwards.filter((a) => a.kind === "medal"),
    };
    row.autoMedals = AUTO_MEDALS.filter((m) => m.earned(row)).map(
      ({ id, name, char, hint }) => ({ id, name, char, hint }),
    );
    return row;
  });
  return rows.sort((a, b) => b.total - a.total || b.bot.count - a.bot.count);
}

// 一枚勋章币：米黄白里靠填充深浅分亲授（实心深棕）与自动（浅底描边）。
const MEDAL_ICON: Record<string, string> = {
  功: "mdGongxun", 巧: "mdQiaosi", 救: "mdJiuhuo", 担: "mdDandang", 细: "mdXixin",
  交: "mdShoujiao", 能: "mdNengshou", 梁: "mdDingliang", 关: "mdBaguan", 想: "mdXiangfa", 王: "mdXiangfawang",
};
const TIER_ICON: Record<string, string> = {
  新手: "tierXinshou", 帮手: "tierBangshou", 干将: "tierGanjiang", 骨干: "tierGugan", 主干: "tierZhugan",
};
function TierTag({ tier }: { tier: string }) {
  return (
    <span className="inline-flex items-center gap-1 align-middle">
      {TIER_ICON[tier] && <Icon d={TIER_ICON[tier]} size={13} />}
      {tier}
    </span>
  );
}

function MedalCoin({
  char,
  name,
  granted,
  size = 34,
}: {
  char: string;
  name: string;
  granted?: boolean;
  size?: number;
}) {
  return (
    <span
      role="img"
      aria-label={name}
      title={name}
      className={`relative grid shrink-0 place-items-center rounded-full font-bold ${
        granted
          ? "bg-[var(--accent)] text-[var(--on-accent)]"
          : "bg-[var(--surface-alt)] text-[var(--accent)] shadow-[inset_0_0_0_1.5px_var(--border)]"
      }`}
      style={{ width: size, height: size, fontSize: Math.round(size * 0.44) }}
    >
      {MEDAL_ICON[char] ? <Icon d={MEDAL_ICON[char]} size={Math.round(size * 0.52)} /> : char}
      <span
        aria-hidden="true"
        className="absolute rounded-full border border-current opacity-50"
        style={{ inset: Math.max(2, Math.round(size * 0.09)) }}
      />
    </span>
  );
}

function HonorsPanel({
  snap,
  bots,
  chief,
  awards,
  score,
  onBot,
}: {
  snap: Snapshot;
  bots: Bot[];
  chief: Bot | null;
  awards: Award[];
  score?: { wired: boolean; autoCount: number; readError?: string } | null;
  onBot: (name: string) => void;
}) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const [grantOpen,setGrantOpen]=useState(false);
  const [expanded, setExpanded] = useState<string>("");
  const [showAll, setShowAll] = useState(false);
  const [rulesOpen, setRulesOpen] = useState(false);
  // 授奖表单
  const [pick, setPick] = useState<Bot | null>(null);
  const [pickQuery, setPickQuery] = useState("");
  const [mode, setMode] = useState<"medal" | "points" | "deduct">("medal");
  const [medalId, setMedalId] = useState<(typeof GRANT_MEDALS)[number]["id"]>("gongxun");
  const [points, setPoints] = useState(20);
  const [reason, setReason] = useState("");
  const [formError, setFormError] = useState("");
  const [doneNote, setDoneNote] = useState("");
  const formRef = useRef<HTMLDivElement | null>(null);

  const rows = useMemo(() => computeHonors(bots, snap, awards), [bots, snap, awards]);
  const visible = showAll ? rows : rows.slice(0, 10);
  const pickMatches = pickQuery.trim()
    ? bots
        .filter((b) => !isCollectiveKey(b.name))
        .filter((b) =>
          `${displayName(b.name)} ${fnLabel(b.fn)}`
            .toLowerCase()
            .includes(pickQuery.trim().toLowerCase()),
        )
        .slice(0, 8)
    : [];

  const grant = useMutation({
    mutationFn: (args: Parameters<typeof api.grantAward>[0]) => api.grantAward(args),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["awards"] });
      setReason("");
      setFormError("");
    },
    onError: (e) =>
      setFormError(e instanceof Error ? e.message : "没授上，稍后再试。"),
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api.revokeAward({ id }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["awards"] }),
    onError: () => setFormError("没撤销成，稍后再试。"),
  });

  const startGrant = (bot: Bot) => {
    setPick(bot);
    setPickQuery("");
    setDoneNote("");
    setExpanded(""); setGrantOpen(true);
  };
  const submitGrant = () => {
    if (!pick) {
      setFormError("先选授给谁。");
      return;
    }
    if (!reason.trim()) {
      setFormError("写一句理由，他和大家都看得见为什么。");
      return;
    }
    const id =
      typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `award-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    const medal = grantMedalOf(medalId);
    grant.mutate(
      {
        id,
        botKey: pick.name,
        botCn: displayName(pick.name),
        kind: mode,
        medal: mode === "medal" ? medalId : "",
        points: mode === "medal" ? 0 : mode === "points" ? points : -points,
        reason: reason.trim(),
      },
      {
        onSuccess: () =>
          setDoneNote(
            mode === "medal"
              ? `已给${displayName(pick.name)}授${medal?.name ?? "勋章"}（+${medal?.points ?? 0} 分），记录在下面。`
              : mode === "points"
                ? `已给${displayName(pick.name)}加 ${points} 分，记录在下面。`
                : `已给${displayName(pick.name)}扣 ${points} 分，记录在下面。`,
          ),
      },
    );
  };

  const chipBtn = (active: boolean) =>
    `flex min-h-[48px] items-center justify-center rounded-full px-3.5 py-2 text-[15px] font-medium ${
      active
        ? "bg-[var(--accent)] text-[var(--on-accent)]"
        : "bg-[var(--surface-alt)] text-[var(--text)]"
    }`;

  return (
    <div className="space-y-3">
      {/* 排行榜在前，进化账本在页尾 */}
      <section aria-label="积分排行榜" className="grp">
        <div className="flex items-baseline gap-2 px-4 pb-1 pt-4">
          <h3 className="sec-title">排行榜</h3><button className="min-h-[44px] text-sm text-[var(--accent)]" onClick={()=>setGrantOpen(true)}>授奖 +</button>
          <span className="text-sm text-[var(--dim)]">
            {rows.length} 个人 · 按总分排
          </span>
          <button
            type="button"
            aria-expanded={rulesOpen}
            aria-label={rulesOpen ? "收起积分规则" : "看积分规则"}
            onClick={() => setRulesOpen((v) => !v)}
            className="ml-auto flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-2 text-sm font-medium text-[var(--text)]"
          >
            规则
          </button>
        </div>
        {rulesOpen && (
          <div className="obs-panel mx-4 mb-3 rounded-[20px] bg-[var(--surface-alt)] px-4 py-3 text-[15px] leading-7 text-[var(--text)]">
            <p>交付：做完一件事 +30、已交等验收 +10，最多算 180。没署名的集体成果不算到个人头上。</p>
            <p>质量：验收通过一件 +15，最多算 90。</p>
            <p>贡献：想法记录每条 +1，最多算 120。</p>
            <p>你亲授的勋章和加分另算，扣分只扣分、可能降级。</p>
            <p>等级：主干 180 分起 · 骨干 110 · 干将 60 · 帮手 25 · 新手。</p>
            <p>自动勋章：首交付、交付能手、顶梁章、严把关、想法多、想法王。</p>
          </div>
        )}
        <div className="grp-divide">
          {visible.map((r, i) => {
            const isOpen = expanded === r.bot.name;
            const medalCount = r.autoMedals.length + r.medals.length;
            return (
              <div key={r.bot.name}>
                <div className={`rank-row aw-rank-row flex items-center ${i < 3 ? "top3" : ""} ${i === 0 ? "top1" : ""}`} style={{ animationDelay: `${Math.min(i, 9) * 55}ms` }}>
                  <span
                    aria-label={`第 ${i + 1} 名`}
                    className="rank-no aw-rank-no"
                    style={{ animationDelay: `${Math.min(i, 9) * 55 + 120}ms` }}
                  >
                    {i + 1}
                  </span>
                  <span aria-hidden="true" className="aw-score-bar"><span className="aw-score-fill" style={{ width: `${Math.max(0, Math.min(100, (r.total / Math.max(1, rows[0]?.total ?? 1)) * 100))}%`, animationDelay: `${Math.min(i, 9) * 55 + 160}ms` }} /></span>
                  <Avatar
                    name={r.bot.name}
                    running={r.bot.running}
                    chief={r.bot.name === chief?.name}
                    size={46}
                  />
                  <button
                    type="button"
                    aria-expanded={isOpen}
                    aria-label={`看${displayName(r.bot.name)}的积分明细`}
                    onClick={() => setExpanded(isOpen ? "" : r.bot.name)}
                    className="min-h-[52px] min-w-0 flex-1 py-1 text-left"
                  >
                    <span className="one-line block text-[15px] font-semibold leading-5 text-[var(--text)]">
                      {displayName(r.bot.name)}
                      <span className="ml-1.5 rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--accent)]">
                        <TierTag tier={r.tier} />
                      </span>
                      {medalCount > 0 && (
                        <span className="ml-1.5 text-[13px] font-normal text-[var(--dim)]">
                          {medalCount} 枚章
                        </span>
                      )}
                    </span>
                    <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
                      {fnLabel(r.bot.fn)} · 做完 {r.doneCount} 件 · 记录 {r.bot.count} 条
                    </span>
                  </button>
                  <span className="rank-score aw-rank-score" style={{ animationDelay: `${Math.min(i, 9) * 55 + 200}ms` }}><b>{r.total}</b><span>分</span></span>
                  <button
                    type="button"
                    aria-label={`给${displayName(r.bot.name)}授奖或扣分`}
                    onClick={() => startGrant(r.bot)}
                    className="compact-text-action inline-flex items-center gap-1"
                  >
                    <Icon d={ICON.medal} size={15} />
                    授奖
                  </button>
                </div>
                {isOpen && (
                  <BottomSheet open={true} title={`${displayName(r.bot.name)} · 积分明细`} onClose={()=>setExpanded("")}><div className="obs-panel space-y-3 py-3">
                    <div className="text-3xl font-semibold tabular-nums">{r.total} <span className="text-sm">分</span></div>
                    {[["交付",r.delivery],["质量",r.quality],["贡献",r.contribution],["亲授净分",r.granted]].map(([label,value])=><div key={label}><div className="flex justify-between text-sm"><span>{label}</span><span className="tabular-nums">{value}</span></div><div className="h-2 rounded-full bg-[var(--surface-alt)] overflow-hidden"><div className="aw-detail-fill h-full rounded-full" style={{background:Number(value)<0?"var(--red)":"var(--accent)",width:`${Math.abs(Number(value))/Math.max(1,r.delivery,r.quality,r.contribution,Math.abs(r.granted))*100}%`,transition:"width 220ms"}}/></div></div>)}
                    {awards.filter(a=>a.botKey===r.bot.name).length>0&&<div className="space-y-1 border-t border-[var(--border)] pt-2"><b className="text-sm">亲授积分变动</b>{awards.filter(a=>a.botKey===r.bot.name).map(a=><div key={a.id} className="flex justify-between gap-2 text-sm"><span className="min-w-0 break-words">{clockText(a.createdAt)} · {a.reason}</span><span className="tabular-nums shrink-0">{a.points>0?"+":""}{a.points}</span></div>)}</div>}
                    <p className="text-[14px] leading-6 text-[var(--dim)]">
                      交付 {r.delivery} 分 · 质量 {r.quality} 分 · 贡献 {r.contribution} 分
                      {r.granted !== 0
                        ? ` · 你亲授 ${r.granted > 0 ? "+" : ""}${r.granted} 分`
                        : ""}
                    </p>
                    {medalCount > 0 ? (
                      <div className="mt-2 flex flex-wrap gap-2">
                        {r.medals.map((a) => {
                          const m = grantMedalOf(a.medal);
                          return (
                            <span
                              key={a.id}
                              className="flex items-center gap-1.5 py-1 text-[13.5px] font-medium text-[var(--text)]"
                            >
                              <MedalCoin char={m?.char ?? "章"} name={m?.name ?? "勋章"} granted size={24} />
                              {m?.name ?? "勋章"}
                            </span>
                          );
                        })}
                        {r.autoMedals.map((m) => (
                          <span
                            key={m.id}
                            className="flex items-center gap-1.5 py-1 text-[13.5px] font-medium text-[var(--text)]"
                          >
                            <MedalCoin char={m.char} name={m.name} size={24} />
                            {m.name}
                          </span>
                        ))}
                      </div>
                    ) : (
                      <p className="mt-1 text-[14px] text-[var(--faint)]">
                        还没有勋章，做完事会自动发，你也可以亲授。
                      </p>
                    )}
                    <button
                      type="button"
                      aria-label={`跟${displayName(r.bot.name)}单聊`}
                      onClick={() => onBot(r.bot.name)}
                      className="mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
                    >
                      跟他说话
                    </button>
                  </div></BottomSheet>
                )}
              </div>
            );
          })}
        </div>
        {rows.length > 10 && (
          <button
            type="button"
            aria-label={showAll ? "只看前 10 名" : `看全部 ${rows.length} 个人`}
            onClick={() => setShowAll((v) => !v)}
            className="flex min-h-[52px] w-full items-center justify-center border-t border-[var(--border)] text-[15px] font-medium text-[var(--accent)]"
          >
            {showAll ? "只看前 10 名" : `看全部 ${rows.length} 个人`}
          </button>
        )}
        {rows.length === 0 && (
          <p className="px-4 py-8 text-center text-[15px] text-[var(--dim)]">
            名单还没加载出来，稍等一下。
          </p>
        )}
      </section>

      {/* 你来授奖 / 扣分 */}
      <BottomSheet open={grantOpen} title="授奖与积分调整" onClose={()=>setGrantOpen(false)}><section aria-label="授奖" className="px-1 py-3" ref={formRef}>
        <h3 className="sec-title">你来授奖</h3>
        <p className="mt-1 text-sm leading-6 text-[var(--dim)]">
          选人、选勋章或分数、写一句理由，点下去立刻进排行榜，记录在下面可查。
        </p>
        {pick ? (
          <div className="award-target mt-3">
            <Avatar name={pick.name} running={pick.running} chief={pick.name === chief?.name} size={38} />
            <span className="min-w-0 flex-1">
              <span className="one-line block text-[15px] font-semibold text-[var(--text)]">
                {displayName(pick.name)}
              </span>
              <span className="one-line block text-[13px] text-[var(--dim)]">
                {fnLabel(pick.fn)} · 现在 {rows.find((r) => r.bot.name === pick.name)?.total ?? 0} 分
              </span>
            </span>
            <button
              type="button"
              aria-label="换一个人"
              onClick={() => setPick(null)}
              className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface)] px-3.5 py-2 text-sm font-medium text-[var(--text)]"
            >
              换人
            </button>
          </div>
        ) : (
          <div className="mt-3">
            <input
              type="search"
              aria-label="找要授奖的人：按名字找"
              placeholder="找要授奖的人：按名字找"
              value={pickQuery}
              onChange={(e) => setPickQuery(e.target.value)}
              className="min-h-[52px] w-full px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
            />
            {pickMatches.length > 0 && (
              <div className="grp-divide mt-2 rounded-[20px] bg-[var(--surface-alt)]">
                {pickMatches.map((b) => (
                  <button
                    key={b.name}
                    type="button"
                    aria-label={`选${displayName(b.name)}授奖`}
                    onClick={() => startGrant(b)}
                    className="flex min-h-[52px] w-full items-center gap-2.5 px-3 py-1.5 text-left"
                  >
                    <Avatar name={b.name} running={b.running} chief={b.name === chief?.name} size={34} />
                    <span className="one-line min-w-0 flex-1 text-[15px] font-medium text-[var(--text)]">
                      {displayName(b.name)}
                      <span className="ml-1.5 text-[13px] font-normal text-[var(--dim)]">
                        {fnLabel(b.fn)}
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        <div className="mt-3 grid grid-cols-3 compact-tabs" role="group" aria-label="授奖方式">
          <button type="button" aria-pressed={mode === "medal"} onClick={() => setMode("medal")} className={chipBtn(mode === "medal")}>
            授勋章
          </button>
          <button type="button" aria-pressed={mode === "points"} onClick={() => setMode("points")} className={chipBtn(mode === "points")}>
            <span className="inline-flex items-center justify-center gap-1"><Icon d="ptPlus" size={16} />加分</span>
          </button>
          <button type="button" aria-pressed={mode === "deduct"} onClick={() => setMode("deduct")} className={chipBtn(mode === "deduct")}>
            <span className="inline-flex items-center justify-center gap-1"><Icon d="ptMinus" size={16} />扣分</span>
          </button>
        </div>

        {mode === "medal" ? (
          <div className="mt-3 grid grid-cols-2 gap-2" role="group" aria-label="选勋章">
            {GRANT_MEDALS.map((m) => (
              <button
                key={m.id}
                type="button"
                aria-pressed={medalId === m.id}
                aria-label={`${m.name}，加 ${m.points} 分，${m.hint}`}
                onClick={() => setMedalId(m.id)}
className="medal-chip flex items-center gap-2.5"
              >
                <MedalCoin char={m.char} name={m.name} granted={medalId === m.id} size={36} />
                <span className="min-w-0">
                  <span className="block text-[15px] font-semibold leading-5 text-[var(--text)]">
                    {m.name} +{m.points}
                  </span>
                  <span className="block text-[13px] leading-5 text-[var(--dim)]">{m.hint}</span>
                </span>
              </button>
            ))}
          </div>
        ) : (
          <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label={mode === "points" ? "加多少分" : "扣多少分"}>
            {[10, 20, 30, 50].map((p) => (
              <button
                key={p}
                type="button"
                aria-pressed={points === p}
                aria-label={`${mode === "points" ? "加" : "扣"} ${p} 分`}
                onClick={() => setPoints(p)}
                className={`${chipBtn(points === p)} min-w-[72px] flex-1 tabular-nums`}
              >
                {mode === "points" ? "+" : "−"}
                {p} 分
              </button>
            ))}
          </div>
        )}

        <input
          type="text"
          aria-label="理由"
          placeholder={mode === "deduct" ? "理由：这次哪里没做好" : "理由：这次哪里干得好"}
          value={reason}
          {...FIELDS.grantAward.reason}
          onChange={(e) => setReason(e.target.value)}
          className="mt-3 min-h-[52px] w-full rounded-full bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        {formError && (
          <p role="alert" className="mt-2 text-sm font-medium text-[var(--red)]">
            {formError}
          </p>
        )}
        {doneNote && (
          <p role="status" className="mt-2 text-sm font-medium text-[var(--accent)]">
            {doneNote}
          </p>
        )}
        {(
          <p className="award-summary mt-3" role="status">
            {pick && <Avatar name={pick.name} size={30} />}
            <span>{pick ? `${displayName(pick.name)} · ${mode === "medal" ? `${grantMedalOf(medalId)?.name ?? "勋章"} · +${grantMedalOf(medalId)?.points ?? 0}分` : mode === "points" ? `加分 · +${points}分` : `扣分 · −${points}分`}` : "还没选人 · 先在上面选授给谁"}</span>
          </p>
        )}
        <button
          type="button"
          aria-label={
            pick
              ? mode === "medal"
                ? `给${displayName(pick.name)}授${grantMedalOf(medalId)?.name ?? "勋章"}`
                : mode === "points"
                  ? `给${displayName(pick.name)}加 ${points} 分`
                  : `给${displayName(pick.name)}扣 ${points} 分`
              : "先选人再授奖"
          }
          disabled={grant.isPending}
          onClick={submitGrant}
          className="mt-3 flex min-h-[48px] w-full items-center justify-center gap-2 rounded-xl bg-[var(--accent)] text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
        >
          <Icon d={ICON.medal} size={19} />
          {grant.isPending
            ? "正在记…"
            : !pick
              ? "先选人"
              : mode === "medal"
                ? `授${grantMedalOf(medalId)?.name ?? "勋章"}给${displayName(pick.name)}`
                : mode === "points"
                  ? `给${displayName(pick.name)}加 ${points} 分`
                  : `给${displayName(pick.name)}扣 ${points} 分`}
        </button>
      </section></BottomSheet>

      {/* 奖惩记录：自动记分账本（回执落盘程序记账）+ 亲授记录。 */}
      <section aria-label="奖惩记录" className="grp">
        <div className="flex items-baseline gap-2 px-4 pb-1 pt-4">
          <h3 className="sec-title">奖惩记录</h3>
          <span className="text-sm text-[var(--dim)]">
            {awards.length > 0
              ? `亲授 ${awards.filter((a) => !a.auto).length} 条 · 自动记分 ${awards.filter((a) => a.auto).length} 条`
              : "还没有你亲授的"}
          </span>
        </div>
        {score && !score.wired && score.readError ? (
          <p className="px-4 pb-1 text-[13px] leading-6 text-[var(--dim)]">自动记分暂不可用：{score.readError}</p>
        ) : null}
        {awards.length === 0 ? (
          <p className="px-4 pb-5 pt-1 text-[15px] leading-7 text-[var(--dim)]">
            谁干得好，就在上面给他授一枚章；没做好扣分也行，只扣分、不羞辱。授过的都记在这里。
          </p>
        ) : (
          <div className="grp-divide pb-2">
            {awards.map((a, ai) => {
              const m = a.kind === "medal" ? grantMedalOf(a.medal) : undefined;
              const when = parseTime(a.createdAt);
              return (
                <div key={a.id} className="aw-record-row flex items-center gap-2.5 px-4 py-2" style={{ animationDelay: `${Math.min(ai, 9) * 45}ms` }}>
                  {a.kind === "medal" ? (
                    <MedalCoin char={m?.char ?? "章"} name={m?.name ?? "勋章"} granted size={36} />
                  ) : (
                    <span
                      aria-hidden="true"
                      className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-[var(--surface-alt)] text-[15px] font-bold tabular-nums text-[var(--accent)]"
                    >
                      {a.points > 0 ? `+${a.points}` : a.points}
                    </span>
                  )}
                  <span className="min-w-0 flex-1">
                    <span className="block text-[15px] font-semibold leading-5 text-[var(--text)]">
                      {a.botCn}
                      {a.kind === "medal"
                        ? ` · ${m?.name ?? "勋章"} +${a.points} 分`
                        : a.kind === "points"
                          ? ` · 加 ${a.points} 分`
                          : ` · 扣 ${-a.points} 分`}
                    </span>
                    <span className="block text-[14px] leading-6 text-[var(--dim)]">
                      {a.reason}
                      {when !== null ? ` · ${ageText(Date.now() - when)}` : ""}
                    </span>
                  </span>
                  <button
                    type="button"
                    aria-label={`撤销这条记录：${a.botCn} ${a.reason}`}
                    disabled={revoke.isPending}
                    onClick={() => revoke.mutate(a.id)}
                    className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-2 text-sm font-medium text-[var(--dim)] disabled:opacity-50"
                  >
                    撤销
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </section>
      <EvolutionSection snap={snap} />
    </div>
  );
}

const DISPUTE_WORDS = ["红", "缺陷", "待核", "分歧", "裁决", "假测试", "不过门", "失败", "冲突", "质疑", "复核"];

function DisputesPanel({ snap, onBot }: { snap: Snapshot; onBot: (name: string) => void }) {
  const { displayName } = usePrefsCtx(); const [status,setStatus]=useState("VERIFYING");
  const verifying = snap.tasks.filter((t) => t.status === "VERIFYING" || t.status === "FAILED");
  const flagged = snap.messages.filter(
    (m) =>
      m.kind === "review-request" ||
      m.kind === "ruling" ||
      m.kind === "review" ||
      DISPUTE_WORDS.some((w) => m.text.includes(w)),
  );
  return (
    <div>
      <ApprovedTabs label="验收状态分类" value={status} onChange={setStatus} items={[{id:"VERIFYING",label:`待验收 ${verifying.filter(t=>t.status==="VERIFYING").length}`},{id:"FAILED",label:`失败 ${verifying.filter(t=>t.status==="FAILED").length}`},{id:"BLOCKED",label:`等前置 ${snap.tasks.filter(t=>t.status==="BLOCKED").length}`},{id:"records",label:`复核 ${flagged.length}`}]}/>
      {status!=="records" && (
        <>
          <h3 className="mt-7 text-base font-semibold text-[var(--text)]">等裁决的任务</h3>
          <div className="grp grp-divide mt-1">
            {snap.tasks.filter(t=>t.status===status).map((t) => (
              <div key={t.id} className="px-3 py-3">
                <p className="text-[16px] font-bold leading-6 text-[var(--text)]">{plainTaskTitle(t)}</p>
                <p className="verdict wait mt-0.5">结论：{t.status === "FAILED" ? "没通过，等裁决" : t.status==="BLOCKED"?"等待前置任务":"等验收过关"}</p>
                {t.evidence && (
                  <ApprovedDetail title="查看验收"><ExpandableText text={t.evidence}/></ApprovedDetail>
                )}
                <p className="mt-1 pl-6 text-[13px] text-[var(--dim)]">
                  {t.owner && (
                    <button type="button" onClick={() => onBot(t.owner)} className="hover:underline">
                      负责 {displayName(t.owner)}
                    </button>
                  )}
                  {t.reviewer && (
                    <>
                      {" · "}
                      <button type="button" onClick={() => onBot(t.reviewer)} className="hover:underline">
                        验收 {displayName(t.reviewer)}
                      </button>
                    </>
                  )}
                </p>
              </div>
            ))}
          </div>
        </>
      )}
      {status!=="records"&&!snap.tasks.some(t=>t.status===status)&&<p className="wx3-meta">此状态暂无任务</p>}{status==="records"&&<><h3 className="mt-7 text-base font-semibold text-[var(--text)]">复核 / 裁决记录</h3>
      {flagged.length === 0 ? (
        <p className="py-8 text-center text-sm text-[var(--dim)]">暂无复核记录。</p>
      ) : (
        <div>
          {flagged.slice(0, 60).map((m) => (
            <MessageRow key={m.id} m={m} onBot={onBot} />
          ))}
        </div>
      )}</>}
    </div>
  );
}

function ReplayPanel({
  snap,
  history,
  onBot,
}: {
  snap: Snapshot;
  history: HistoryPoint[];
  onBot: (name: string) => void;
}) {
  const stream = useMemo(() => {
    const events = [...snap.events].reverse().map((e, i) => ({
      key: `e-${i}`,
      time: e.time,
      from: "总指挥",
      text: e.text,
      kind: "广播",
    }));
    const msgs = [...snap.messages]
      .filter((m) => m.source === "直发记录")
      .sort((a, b) => (parseTime(a.time) ?? 0) - (parseTime(b.time) ?? 0))
      .map((m) => ({ key: `m-${m.id}`, time: m.time, from: m.from, text: m.text, kind: m.kind }));
    return [...events, ...msgs].sort((a,b)=>(parseTime(a.time) ?? 0)-(parseTime(b.time) ?? 0));
  }, [snap]);
  const [index, setIndex] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const current = index === null ? stream.length : Math.min(index, stream.length);

  useEffect(() => {
    if (!playing) return;
    const timer = setInterval(() => {
      setIndex((v) => {
        const next = (v === null ? 0 : v) + 1;
        if (next >= stream.length) {
          setPlaying(false);
          return stream.length;
        }
        return next;
      });
    }, 1100);
    return () => clearInterval(timer);
  }, [playing, stream.length]);

  const visible = stream.slice(Math.max(0, current - 30), current);
  const hist = [...history].sort((a,b)=>(parseTime(b.at) ?? 0)-(parseTime(a.at) ?? 0));
  const last = hist[0];
  const sentence = (h: HistoryPoint) =>
    `做完 ${h.done} 件（共 ${h.total}）${h.running ? `，${h.running} 件在做` : ""}${h.blocked ? `，${h.blocked} 件在等别人` : ""}`;
  const [more, setMore] = useState(20);
  const [replayTab,setReplayTab]=useState("snap");
  const [snapPos,setSnapPos]=useState<number|null>(null);
  const snapshotIndex=Math.min(snapPos??0,Math.max(0,hist.length-1));
  const selectedSnapshot=hist[snapshotIndex];
  // 连续相同状态合并成区间：看事情怎么发展，不重复读同一句；原始快照可展开。
  const ranges: { key: string; items: HistoryPoint[]; text: string; change: string }[] = [];
  for (const [i,h] of hist.entries()) {
    const text = sentence(h);
    const prev = ranges[ranges.length - 1];
    if (prev && prev.text === text && prev.items[0].at.slice(0,10) === h.at.slice(0,10)) prev.items.push(h);
    else {
      const older = hist[i + 1];
      const change = !older ? text
        : h.done !== older.done ? `完成数从 ${older.done} 件变成 ${h.done} 件，现在${text}`
        : h.blocked !== older.blocked ? `等别人的从 ${older.blocked} 件变成 ${h.blocked} 件，现在${text}`
        : h.running !== older.running ? `在做的从 ${older.running} 件变成 ${h.running} 件，现在${text}`
        : text;
      ranges.push({ key: h.at, items: [h], text, change });
    }
  }
  const dayOf = (iso: string) => iso.slice(0, 10);
  let lastDay = "";
  return (
    <div>
      <ApprovedTabs label="历史回放分类" value={replayTab} onChange={v=>{setPlaying(false);setReplayTab(v);}} items={[{id:"snap",label:"当时情况"},{id:"events",label:"事件回放"}]}/>
      {replayTab==="snap"&&<>
      {selectedSnapshot&&<section className="grp px-4 py-3" aria-label="历史位置"><p className="text-sm text-[var(--dim)]">{clockText(selectedSnapshot.at)}</p><p className="text-[24px] font-semibold tabular-nums">{selectedSnapshot.done} / {selectedSnapshot.total}</p><p className="text-sm text-[var(--dim)]">在做 {selectedSnapshot.running} · 等待 {selectedSnapshot.blocked}</p><input type="range" aria-label="当时情况位置" min={0} max={Math.max(0,hist.length-1)} value={hist.length-1-snapshotIndex} onChange={e=>setSnapPos(hist.length-1-Number(e.target.value))} className="w-full accent-[var(--accent)]"/><p className="text-sm text-[var(--dim)]">{hist.length-snapshotIndex} / {hist.length} 条</p></section>}
      <div className="grp wx3-history-head"><span className="wx3-meta">最近一次 {last ? clockText(last.at) : "暂无"}</span><b>{last ? sentence(last) : "还没有历史记录"}</b><span className="wx3-meta">{history.length} 条记录 · {ranges.length} 段变化</span></div>
      {ranges.length > 0 && (
        <section aria-label="以前的时间点" className="wx3-history mt-2">
          {ranges.slice(0, more).map((r) => {
            const day = dayOf(r.items[0].at);
            const head = day !== lastDay ? day : "";
            lastDay = day;
            const from = r.items[r.items.length - 1];
            return (
              <div key={r.key}>
                {head && <p className="hist-date">{head}</p>}
                <div className="hist-range wx3-history-row">
                  <p className="chg">{r.change}</p>
                  <p className="meta">
                    {clockText(from.at)}{r.items.length > 1 ? ` – ${clockText(r.items[0].at)} · 含 ${r.items.length} 条原始记录` : ""}
                  </p>
                  {r.items.length > 1 && (
                    <details>
                      <summary>展开这 {r.items.length} 条原始记录</summary>
                      <div>
                        {r.items.map((h, i) => (
                          <ActivityRow key={`${h.at}-${i}`} time={h.at}
                            label={<span className="text-[var(--text)]">{sentence(h)}</span>}
                            text={h.latestEvent ? humanizeLog(h.latestEvent) : "这个时间点没有别的说明。"} />
                        ))}
                      </div>
                    </details>
                  )}
                </div>
              </div>
            );
          })}
          {ranges.length > more && (
            <button type="button" onClick={() => setMore((v) => v + 30)}
              className="flex min-h-[48px] w-full items-center justify-center text-[14px] font-medium text-[var(--accent)]">
              再看早一点的（还有 {ranges.length - more} 段变化）
            </button>
          )}
        </section>
      )}
      </>}
      {replayTab==="events"&&<section className="grp mt-3 py-3" aria-label="事件回放">
        <div className="px-4 pb-4">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          aria-label={playing ? "暂停回放" : "播放回放"}
          aria-pressed={playing}
          onClick={() => {
            if (!playing && current >= stream.length) setIndex(0);
            setPlaying((v) => !v);
          }}
          className="flex items-center gap-1.5 rounded-full bg-[var(--accent)] px-4 py-2 text-sm font-medium text-[var(--on-accent)]"
        >
          <Icon d={playing ? ICON.pause : ICON.play} size={15} />
          {playing ? "暂停" : "播放"}
        </button>
        <button
          type="button"
          onClick={() => {
            setPlaying(false);
            setIndex(Math.min(stream.length, current + 1));
          }}
          className="rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
        >
          下一步
        </button>
        <button
          type="button"
          onClick={() => {
            setPlaying(false);
            setIndex(0);
          }}
          className="rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
        >
          回到开头
        </button>
        <button
          type="button"
          onClick={() => {
            setPlaying(false);
            setIndex(null);
          }}
          className="rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
        >
          最新
        </button>
        <span className="ml-auto">
          <CapBar shown={current} total={stream.length} label="步" />
        </span>
      </div>
      <input
        type="range"
        aria-label="回放进度"
        min={0}
        max={stream.length}
        value={current}
        onChange={(e) => {
          setPlaying(false);
          setIndex(Number(e.target.value));
        }}
        className="mt-3 w-full accent-[var(--accent)]"
      />
      {stream.length === 0 ? (
        <p className="py-12 text-center text-sm text-[var(--dim)]">还没有可回放的记录。</p>
      ) : current === 0 ? (
        <p className="py-12 text-center text-sm text-[var(--dim)]">在开头。点播放，逐条重现。</p>
      ) : (
        <div className="mt-2">
          {visible.map((s) => (
            <div key={s.key} className="obs-item flex gap-3 py-2">
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-center gap-x-1.5 text-[13px]">
                  <button type="button" onClick={() => onBot(s.from)} className="font-semibold text-[var(--text)] hover:underline">
                    {s.from}
                  </button>
                  {s.kind !== "广播" && <KindChip kind={s.kind} />}
                  <span className="tabular-nums text-[var(--faint)]">{clockText(s.time)}</span>
                </p>
                <ExpandableText text={humanizeLog(s.text)} />
              </div>
            </div>
          ))}
        </div>
      )}
        </div>
      </section>}
    </div>
  );
}

// 机器日志 → 人话：去掉时间戳、英文状态码换中文、去掉无意义的统计口径。
function humanizeLog(raw: string): string {
  return cleanRecordText(raw)
    .replace(/\d{4}-\d{2}-\d{2}T[\d:.]+Z/g, "")
    .replace(/[（(]\s*[)）]/g, "")
    .replace(/\bDONE\b/g, "做完")
    .replace(/\bREADY\b/g, "可以开工")
    .replace(/\bBLOCKED\b/g, "在等别人")
    .replace(/\bRUNNING\b/g, "在做")
    .replace(/\bVERIFYING\b/g, "等验收")
    .replace(/\bcomms\b/gi, "消息")
    .replace(/\bfeed\b/gi, "名单")
    .replace(/\bAgent\b/g, " 个 AI")
    .replace(/\s+([，。；：、])/g, "$1")
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}

// ---------- CrewVela toolbox: templates / daily / search / feishu ----------
// Design borrowed from CrewVela (token-hunter/CrewVela, MIT): session-top
// toolbox with cross-session search, task templates with {{占位符}}
// parameters previewed into the draft (never sent directly), Bot daily
// report, and Feishu group questions. Feishu is unbound until a real
// binding exists and says so.
type TemplateItem = ApiResponse<typeof api, "getTemplates">["templates"][number];
type DailyReportItem = ApiResponse<typeof api, "getDailyReports">["reports"][number];
type SearchHitItem = ApiResponse<typeof api, "searchHistory">["hits"][number];

const templateParams = (body: string): string[] => {
  const out: string[] = [];
  for (const m of body.matchAll(/\{\{\s*([^}]+?)\s*\}\}/g)) {
    const name = m[1]?.trim() ?? "";
    if (name && !out.includes(name)) out.push(name);
  }
  return out;
};
const fillTemplate = (body: string, values: Record<string, string>): string =>
  body.replace(/\{\{\s*([^}]+?)\s*\}\}/g, (_all, name: string) => {
    const v = values[name.trim()]?.trim();
    return v ? v : `{{${name.trim()}}}`;
  });

function TemplatesPanel({
  onUse,
  targetLabel,
}: {
  onUse: (text: string) => void;
  targetLabel: string;
}) {
  const queryClient = useQueryClient();
  const templatesQ = useQuery({
    queryKey: ["templates"],
    queryFn: () => api.getTemplates({}),
  });
  const templates = templatesQ.data?.templates ?? [];
  const [using, setUsing] = useState<TemplateItem | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [editing, setEditing] = useState<{ id: string; title: string; body: string } | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["templates"] });
  const save = useMutation({
    mutationFn: (args: { id: string; title: string; body: string; source: "preset" | "mine" | "favorite" }) =>
      api.saveTemplate(args),
    onSuccess: () => {
      invalidate();
      setEditing(null);
      setNotice("模板存好了。");
    },
    onError: (e) => setError(e instanceof Error ? e.message : "模板没存上，再试一次。"),
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.deleteTemplate({ id }),
    onSuccess: invalidate,
    onError: (e) => setError(e instanceof Error ? e.message : "模板没删掉，再试一次。"),
  });
  const preview = using ? fillTemplate(using.body, values) : "";
  const selected = templates.find(t => t.id === expandedId);
  const [templateSearch, setTemplateSearch] = useState("");
  const visibleTemplates = templates.filter(t => `${t.title} ${t.body}`.toLowerCase().includes(templateSearch.trim().toLowerCase()));
  const openUse = (t: TemplateItem) => { setExpandedId(null); setEditing(null); setUsing(t); setValues({}); setNotice(""); setError(""); };
  const openEdit = (t: TemplateItem) => { setExpandedId(null); setUsing(null); setEditing({id:t.id,title:t.title,body:t.body}); setError(""); };
  return (
    <div className="space-y-3">
      <div className="compact-section-head"><span>任务模板</span><span className="compact-meta">{templates.length} 个</span></div>
      <p className="compact-meta">使用模板只填入{targetLabel}草稿，不直接发送。</p>
      <details className="compact-detail compact-help"><summary>如何使用模板</summary><p>带 {"{{占位符}}"} 的模板先填参数、预览，再填草稿。聊天中也可长按消息收藏为模板。</p></details>
      {notice && <p role="status" className="px-1 text-sm font-medium text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="px-1 text-sm text-[var(--red)]">{error}</p>}
      <div className="micro-search-field"><Icon d={ICON.search} size={18}/><input aria-label="搜索模板" placeholder="搜索模板" value={templateSearch} onChange={e=>setTemplateSearch(e.target.value)}/>{templateSearch && <button type="button" aria-label="清空模板搜索" onClick={()=>setTemplateSearch("")}>×</button>}</div>
      <BottomSheet open={!!using} title={using ? `使用模板 · ${using.title}` : "使用模板"} onClose={()=>setUsing(null)}>
      {using && (
        <section id="template-use-editor" aria-label={`使用模板 ${using.title}`} className="micro-template-editor">
          {templateParams(using.body).map((name) => (
            <label key={name} className="mt-2.5 block text-sm text-[var(--dim)]">
              {name}
              <input
                type="text"
                aria-label={`模板参数 ${name}`}
                placeholder={`填${name}`}
                value={values[name] ?? ""}
                onChange={(e) => setValues((v) => ({ ...v, [name]: e.target.value }))}
                className="mt-1 min-h-[52px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
              />
            </label>
          ))}
          <p className="mt-3 text-sm font-medium text-[var(--dim)]">预览</p>
          <p className="mt-1 whitespace-pre-wrap break-words rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[15px] leading-6 text-[var(--text)]">
            {preview}
          </p>
          <div className="mt-3 flex gap-1.5">
            <button
              type="button"
              aria-label={`把模板「${using.title}」填入草稿`}
              onClick={() => { setUsing(null); onUse(preview); }}
              className="flex min-h-[56px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)]"
            >
              填入草稿（不直接发）
            </button>
            <button
              type="button"
              aria-label="取消使用模板"
              onClick={() => setUsing(null)}
              className="flex min-h-[56px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-5 py-3 text-[15px] font-medium text-[var(--text)]"
            >
              取消
            </button>
          </div>
        </section>
      )}
      </BottomSheet>
      <div className="compact-list">
        {templatesQ.isPending && <p className="compact-row-detail">正在打开模板库…</p>}
        {visibleTemplates.map((t) => {
          const params = templateParams(t.body);
          return <div key={t.id} className="compact-catalog-row">
            <div className="compact-template-line">
              <button type="button" className="compact-catalog-trigger" aria-haspopup="dialog" aria-label={`查看模板 ${t.title} 全文`} onClick={() => setExpandedId(t.id)}>
                <span className="compact-template-icon"><Icon d={ICON.template} size={20} /></span>
                <span className="compact-catalog-copy"><span className="compact-row-title">{t.title}</span><span className="compact-meta">{t.source === "preset" ? "预置" : t.source === "favorite" ? "收藏" : "我建的"}{params.length ? ` · ${params.join("、")}` : ""}</span></span>
                <span aria-hidden="true" className="compact-chevron">›</span>
              </button>
              <button type="button" aria-label={`使用模板 ${t.title}`} className="compact-text-action" onClick={() => openUse(t)}>使用</button>
            </div>

          </div>;
        })}
        {!!templateSearch && visibleTemplates.length === 0 && <p className="micro-ledger-empty">没有匹配的模板</p>}
        {!templatesQ.isPending && templates.length === 0 && (
          <p className="py-4 text-[15px] text-[var(--dim)]">模板库是空的，在下面新建一个。</p>
        )}
      </div>
      <BottomSheet open={!!selected} title={selected?.title ?? "模板详情"} onClose={()=>setExpandedId(null)}>
        {selected && <div className="micro-template-editor"><p className="compact-meta">{selected.source === "preset" ? "预置模板" : selected.source === "favorite" ? "收藏模板" : "自建模板"}</p><p className="micro-template-preview">{selected.body}</p><div className="micro-template-actions"><button type="button" className="micro-template-primary" onClick={()=>openUse(selected)}>使用模板</button><button type="button" aria-label={`编辑模板 ${selected.title}`} onClick={()=>openEdit(selected)}>编辑</button><button type="button" aria-label={`删除模板 ${selected.title}`} disabled={remove.isPending} onClick={()=>{if(window.confirm(`删除模板「${selected.title}」？`)){remove.mutate(selected.id,{onSuccess:()=>setExpandedId(null)});}}}>删除</button></div>{error && <p role="alert">{error}</p>}</div>}
      </BottomSheet>
      <BottomSheet open={!!editing} title={editing?.id ? "编辑模板" : "新建模板"} onClose={()=>{if(!save.isPending)setEditing(null);}}>
      {editing && (
        <section id="template-edit-editor" aria-label="编辑模板" className="micro-template-editor">
          <p className="text-[16px] font-semibold text-[var(--text)]">
            {editing.id ? "编辑模板" : "新建模板"}
          </p>
          <label className="mt-2.5 block text-sm text-[var(--dim)]">
            模板名
            <input
              {...FIELDS.saveTemplate.title}
              type="text"
              aria-label="模板名"
              placeholder="比如：派活"
              value={editing.title}
              onChange={(e) => setEditing({ ...editing, title: e.target.value })}
              className="mt-1 min-h-[52px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
            />
          </label>
          <label className="mt-2.5 block text-sm text-[var(--dim)]">
            模板内容（{"{{版本}}"} 这样写就是要填的参数）
            <textarea
              {...FIELDS.saveTemplate.body}
              aria-label="模板内容"
              placeholder="比如：把 {{版本}} 推上测试站并验活…"
              rows={4}
              value={editing.body}
              onChange={(e) => setEditing({ ...editing, body: e.target.value })}
              className="mt-1 w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
            />
          </label>
          {error && <p role="alert" className="text-sm text-[var(--red)]">{error}</p>}
          <div className="mt-3 flex gap-1.5">
            <button
              type="button"
              aria-label="存下模板"
              disabled={save.isPending || !editing.title.trim() || !editing.body.trim()}
              onClick={() => {
                setError("");
                save.mutate({
                  id: editing.id || `tpl-${newRoomMsgId()}`,
                  title: editing.title.trim(),
                  body: editing.body.trim(),
                  source: editing.id.startsWith("preset-") ? "preset" : "mine",
                });
              }}
              className="flex min-h-[56px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
            >
              存下模板
            </button>
            <button
              type="button"
              aria-label="取消编辑模板"
              onClick={() => setEditing(null)}
              className="flex min-h-[56px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-5 py-3 text-[15px] font-medium text-[var(--text)]"
            >
              取消
            </button>
          </div>
        </section>
      )}
      </BottomSheet>
        <button
          type="button"
          aria-label="新建模板"
          onClick={() => setEditing({ id: "", title: "", body: "" })}
          className="flex min-h-[56px] w-full items-center justify-center gap-2 rounded-full bg-[var(--surface)] px-4 py-3 text-[16px] font-semibold text-[var(--text)] ring-1 ring-[var(--border)]"
        >
          <Icon d={ICON.plus} size={18} />
          新建模板
        </button>
    </div>
  );
}

function DailySection({ title, lines, open }: { title: string; lines: string[]; open?: boolean }) {
  if (lines.length === 0) return null;
  return (
    <details open={open} className="fold grp">
      <summary className="fold-head">
        {title}
        <span className="ml-2 text-[13px] font-normal tabular-nums text-[var(--faint)]">{lines.length}</span>
      </summary>
      <ul className="daily-list">
        {lines.map((line, i) => (
          <li key={i}>{humanizeLog(line)}</li>
        ))}
      </ul>
    </details>
  );
}

function DailyPanel() {
  const queryClient = useQueryClient();
  const today = new Date().toLocaleDateString("en-CA");
  const [date, setDate] = useState(today);
  const [dailyTab,setDailyTab]=useState("done");
  const [error, setError] = useState("");
  const reportsQ = useQuery({
    queryKey: ["daily-reports"],
    queryFn: () => api.getDailyReports({}),
  });
  const reports = reportsQ.data?.reports ?? [];
  const current: DailyReportItem | undefined = reports.find((r) => r.date === date);
  const generate = useMutation({
    mutationFn: (d: string) => api.generateDailyReport({ date: d }),
    onSuccess: () => {
      setError("");
      queryClient.invalidateQueries({ queryKey: ["daily-reports"] });
    },
    onError: (e) => setError(e instanceof Error ? e.message : "日报没生成，再试一次。"),
  });
  // 最近 7 天做成横滑日期条，像日历 App；有日报的日子下面带个点。
  const days = Array.from({ length: 7 }, (_, i) => {
    const d = new Date();
    d.setDate(d.getDate() - i);
    const key = d.toLocaleDateString("en-CA");
    const label = i === 0 ? "今天" : i === 1 ? "昨天" : `周${"日一二三四五六"[d.getDay()]}`;
    return { key, label, day: d.getDate(), has: reports.some((r) => r.date === key) };
  });
  const dayWord = date === today ? "今天" : `${Number(date.slice(5, 7))}月${Number(date.slice(8, 10))}日`;
  return (
    <div className="space-y-3">
      <div className="day-strip" role="group" aria-label="选日子">
        {days.map((d) => (
          <button
            key={d.key}
            type="button"
            aria-pressed={d.key === date}
            aria-label={`看${d.label}的日报`}
            onClick={() => setDate(d.key)}
            className="day-chip"
          >
            <span className="day-chip-l">{d.label}</span>
            <span className="day-chip-n">{d.day}</span>
            <span className={`day-chip-dot ${d.has ? "on" : ""}`} />
          </button>
        ))}
      </div>
      {error && <p role="alert" className="px-1 text-sm text-[var(--red)]">{error}</p>}
      {current ? (
        <>
          <section aria-label={`${current.date} 日报结论`} className="grp px-4 py-4">
            <p className="text-[12px] tabular-nums text-[var(--faint)]">
              {dayWord} · {clockText(current.generatedAt)} 生成
            </p>
            <p className="mt-1 text-[17px] font-semibold leading-7 text-[var(--text)]">{humanizeLog(current.headline)}</p>
            <p className="mt-2 flex flex-wrap gap-x-3 text-[13px] text-[var(--dim)]">
              <span>做完 {current.done.length}</span>
              {current.anomalies.length > 0 && <span className="text-[var(--amber)]">要留意 {current.anomalies.length}</span>}
              {current.gates.length > 0 && <span>等你定 {current.gates.length}</span>}
              {current.pending.length > 0 && <span>没办完 {current.pending.length}</span>}
            </p>
          </section>
          <ApprovedTabs label="日报分类" value={dailyTab} onChange={setDailyTab} items={[{id:"done",label:`成果 ${current.done.length}`},{id:"pending",label:`待办 ${current.pending.length}`},{id:"anomaly",label:`异常 ${current.anomalies.length}`},{id:"gate",label:`决策 ${current.gates.length}`},{id:"cost",label:`费用 ${current.costs.length}`}]} />
          <section className="grp px-4 py-3" aria-label="日报分类正文">{(()=>{const lines=dailyTab==="done"?current.done:dailyTab==="pending"?current.pending:dailyTab==="anomaly"?current.anomalies:dailyTab==="gate"?current.gates:current.costs;return lines.length?<ul className="daily-list">{lines.map((line,i)=><li key={i}>{humanizeLog(line)}</li>)}</ul>:<p className="text-sm text-[var(--dim)]">此分类暂无记录。</p>})()}</section>
          <button
            type="button"
            disabled={generate.isPending}
            onClick={() => generate.mutate(date)}
            className="flex min-h-[44px] w-full items-center justify-center text-[14px] text-[var(--dim)] disabled:opacity-50"
          >
            {generate.isPending ? "正在重算…" : "按最新记录重算一份"}
          </button>
        </>
      ) : (
        <section className="grp flex flex-col items-center px-6 py-8 text-center">
          <p className="text-[16px] font-semibold text-[var(--text)]">{dayWord}还没有日报</p>
          <p className="mt-1 text-[14px] text-[var(--dim)]">做完什么、哪里卡住、什么等你定，一页看完。</p>
          <button
            type="button"
            aria-label={`生成 ${date} 的日报`}
            disabled={generate.isPending}
            onClick={() => generate.mutate(date)}
            className="mt-4 flex min-h-[44px] items-center rounded-full bg-[var(--accent)] px-6 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-60"
          >
            {generate.isPending ? "生成中…" : `生成${dayWord}的日报`}
          </button>
        </section>
      )}
    </div>
  );
}

const SEARCH_KIND_LABEL: Record<SearchHitItem["kind"], string> = {
  chat: "聊天",
  record: "往来记录",
  task: "任务",
  idea: "想法",
  queue: "消息队列",
};

function SearchPanel({ onJump }: { onJump: (hit: SearchHitItem) => void }) {
  const [query, setQuery] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [kind, setKind] = useState<"all" | SearchHitItem["kind"]>("all");
  const [error, setError] = useState("");
  const searchQ = useQuery({
    queryKey: ["history-search", submitted],
    queryFn: () => api.searchHistory({ query: submitted, limit: 60 }),
    enabled: submitted.length > 0,
  });
  const hits = searchQ.data?.hits ?? [];
  const submit = () => {
    const q = query.trim();
    if (!q) {
      setError("先写要找的词。");
      return;
    }
    setError("");
    setSubmitted(q);
    setKind("all");
  };
  return (
    <div className="space-y-3">

      <form
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
        className="flex gap-1.5"
      >
        <input
          type="search"
          aria-label="搜索历史"
          {...FIELDS.searchHistory.query}
          placeholder="搜一句话、一个人、一个文件名…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="min-h-[56px] min-w-0 flex-1 px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        <button
          type="submit"
          aria-label="开始搜索"
          disabled={searchQ.isFetching}
          className="flex min-h-[56px] shrink-0 items-center rounded-full bg-[var(--accent)] px-5 py-3 text-[16px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
        >
          {searchQ.isFetching ? "搜着…" : "搜索"}
        </button>
      </form>
      {error && <p role="alert" className="px-1 text-sm text-[var(--red)]">{error}</p>}
      {searchQ.isError && <p role="alert" className="wx3-empty">搜索失败，请重新搜索。</p>}
      {submitted && !searchQ.isFetching && !searchQ.isError && (
        <p className="px-1 text-sm tabular-nums text-[var(--dim)]" role="status">
          「{submitted}」找到 {searchQ.data?.total ?? 0} 条
          {(searchQ.data?.total ?? 0) > hits.length ? `，先看最近 ${hits.length} 条` : ""}
        </p>
      )}
      {hits.length > 0 && <div className="compact-tabs flex overflow-x-auto" role="group" aria-label="搜索结果类型">{(["all", ...new Set<SearchHitItem["kind"]>(hits.map(h=>h.kind))] as const).map(k=><button key={k} type="button" aria-pressed={kind===k} onClick={()=>setKind(k)}>{k==="all"?"全部":SEARCH_KIND_LABEL[k]} {k==="all"?hits.length:hits.filter(h=>h.kind===k).length}</button>)}</div>}
      {!submitted && <p className="wx3-empty">搜索聊天、任务、人员记录和文件名</p>}
      <div className="grp grp-divide px-3">
        {hits.filter(h=>kind==="all"||h.kind===kind).map((hit, i) => (
          <button
            key={`${hit.kind}-${hit.messageId}-${hit.taskId}-${i}`}
            type="button"
            aria-label={`跳回原处：${hit.who}在${hit.where}说的「${hit.snippet.slice(0, 40)}」`}
            onClick={() => onJump(hit)}
            className="block w-full py-3 text-left"
          >
            <span className="flex flex-wrap items-baseline gap-x-2">
              <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--dim)]">
                {SEARCH_KIND_LABEL[hit.kind]}
              </span>
              <span className="text-[15px] font-semibold text-[var(--text)]">{hit.who}</span>
              <span className="min-w-0 flex-1 truncate text-[13px] text-[var(--dim)]">{hit.where}</span>
              <span className="shrink-0 text-[13px] tabular-nums text-[var(--faint)]">
                {hit.at ? clockText(hit.at) : ""}
              </span>
            </span>
            <span className="mt-1 block break-words text-[14px] leading-6 text-[var(--dim)]">
              {hit.snippet}
            </span>
          </button>
        ))}
        {submitted && !searchQ.isFetching && !searchQ.isError && hits.length === 0 && (
          <p className="py-4 text-[15px] text-[var(--dim)]">
            没找到「{submitted}」。换个词试试，或确认这句话真的说过。
          </p>
        )}
      </div>
    </div>
  );
}

function FeishuPanel({ bots, chiefName }: { bots: Bot[]; chiefName: string }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const feishuQ = useQuery({
    queryKey: ["feishu"],
    queryFn: () => api.getFeishu({}),
  });
  const saved = feishuQ.data;
  const [groupName, setGroupName] = useState<string | null>(null);
  const [responder, setResponder] = useState<string | null>(null);
  const [draft, setDraft] = useState<string | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const group = groupName ?? saved?.groupName ?? "";
  const responderCn = responder ?? saved?.responderCn ?? chiefName;
  const draftText =
    draft ??
    saved?.draft ??
    `@机器人 现在什么情况？做完几件、谁在干活、有没有等我定的？`;
  const bound = saved?.status === "bound";
  const send = useMutation({
    mutationFn: () => api.feishuSend({ text: draftText.trim() }),
    onSuccess: (r) => {
      setError("");
      setNotice(r.message);
    },
    onError: (e) => {
      setNotice("");
      setError(e instanceof Error ? e.message : "飞书没发出去。");
    },
  });
  const save = useMutation({
    mutationFn: () =>
      api.saveFeishu({ groupName: group.trim(), responderCn, draft: draftText }),
    onSuccess: () => {
      setError("");
      setNotice(bound ? "存好了。" : "存好了。还没绑定。");
      queryClient.invalidateQueries({ queryKey: ["feishu"] });
    },
    onError: (e) => setError(e instanceof Error ? e.message : "没存上，再试一次。"),
  });
  const copyDraft = async () => {
    try {
      await navigator.clipboard.writeText(draftText);
      setError("");
      setNotice("测试提问复制好了，粘到飞书群里就能用。");
    } catch {
      setError("复制没成，长按选中文字手动复制。");
    }
  };
  const sectionStyle = { background: "var(--surface)", borderRadius: 8, overflow: "hidden" };
  const rowStyle = { display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, minHeight: 52, padding: "8px 14px" };
  const lineStyle = { borderTop: "1px solid var(--surface-alt)" };
  const fieldStyle = { background: "transparent", border: 0, minWidth: 0, width: "55%", fontSize: 15, color: "var(--text)", textAlign: "right" as const, minHeight: 36 };
  const labelStyle = { fontSize: 13, color: "var(--dim)", margin: "0 14px 7px" };
  const buttonStyle = { minHeight: 44, borderRadius: 6, flex: 1, padding: "8px 12px", fontSize: 15 };
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 16 }}>
      <section aria-label="飞书绑定状态" style={sectionStyle}>
        <details>
          <summary style={{ ...rowStyle, listStyle: "none", cursor: "pointer" }}>
            <span style={{ fontWeight: 600 }}>飞书连接</span>
            <span style={{ color: feishuQ.isError ? "var(--red)" : bound ? "var(--accent)" : "var(--dim)", fontSize: 14 }}>{feishuQ.isError ? "查询失败" : feishuQ.isPending ? "查询中" : bound ? "已绑定" : "未绑定"}　›</span>
          </summary>
          <div style={{ ...lineStyle, padding: "10px 14px", fontSize: 13, color: "var(--dim)", lineHeight: 1.65 }}>
            <p>{bound ? "已绑定，可以往飞书群发消息。" : "未绑定。"}</p>
            {!feishuQ.isPending && !feishuQ.isError && <div style={{ marginTop: 8 }}>{[["应用编号", saved?.hasAppId], ["应用密钥", saved?.hasAppSecret], ["群编号", saved?.hasChatId]].map(([label, ready]) => <div key={String(label)} style={{ display: "flex", justifyContent: "space-between", padding: "4px 0" }}><span>{label}</span><span>{ready ? "已注入" : "未注入"}</span></div>)}</div>}
          </div>
        </details>
      </section>
      <div>
        <p style={labelStyle}>群聊设置</p>
        <section aria-label="飞书预留设置" style={sectionStyle}>
          <label style={rowStyle}><span>飞书群名</span><input {...FIELDS.saveFeishu.groupName} type="text" aria-label="飞书群名" placeholder="未填写" value={group} onChange={(e) => setGroupName(e.target.value)} style={fieldStyle} /></label>
          <label style={{ ...rowStyle, ...lineStyle }}><span>负责回复的人</span><select aria-label="飞书负责回复的人" value={responderCn} onChange={(e) => setResponder(e.target.value)} style={fieldStyle}>{[chiefName, ...bots.map((b) => displayName(b.name))].filter((v,i,arr) => arr.indexOf(v) === i).slice(0,60).map(name => <option key={name} value={name}>{name}</option>)}</select></label>
        </section>
      </div>
      <div>
        <p style={labelStyle}>测试提问</p>
        <section style={{ ...sectionStyle, padding: 14 }}>
          <textarea {...FIELDS.saveFeishu.draft} aria-label="飞书测试提问草稿" placeholder="输入想在飞书群里测试的问题" rows={3} value={draftText} onChange={e => setDraft(e.target.value)} style={{ display: "block", width: "100%", minHeight: 84, resize: "vertical", background: "transparent", fontSize: 15, lineHeight: 1.6, color: "var(--text)" }} />
          <div style={{ ...lineStyle, display: "flex", gap: 8, paddingTop: 10, marginTop: 6 }}>
            <button type="button" aria-label="复制测试提问" disabled={!draftText.trim()} onClick={() => void copyDraft()} className="disabled:opacity-50" style={{ ...buttonStyle, background: "var(--surface-alt)", color: "var(--text)" }}>复制提问</button>
            {bound && <button type="button" aria-label="把草稿发到飞书群" disabled={send.isPending || !draftText.trim()} onClick={() => send.mutate()} className="disabled:opacity-50" style={{ ...buttonStyle, background: "var(--accent)", color: "var(--on-accent)" }}>{send.isPending ? "发送中…" : "发到飞书群"}</button>}
          </div>
        </section>
      </div>
      <button type="button" aria-label="存下飞书预留设置" disabled={save.isPending} onClick={() => save.mutate()} className="disabled:opacity-50" style={{ ...buttonStyle, flex: "none", width: "100%", background: "var(--accent)", color: "var(--on-accent)", fontWeight: 600 }}>{save.isPending ? "保存中…" : "保存设置"}</button>
      {notice && <p role="status" className="text-sm text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="text-sm text-[var(--red)]">{error}</p>}
      <section style={sectionStyle}>
        <details aria-label="绑定步骤"><summary style={{ ...rowStyle, listStyle: "none", cursor: "pointer" }}><span>绑定步骤</span><span style={{ color: "var(--dim)" }}>›</span></summary><div style={{ ...lineStyle, padding: "0 14px 14px" }}>
        <ol className="mt-2 list-decimal space-y-2 pl-5 text-[15px] leading-6 text-[var(--dim)]">
          <li>在飞书开放平台建一个企业自建应用，开启机器人能力，拿到应用编号和密钥。</li>
          <li>把机器人拉进要提问的飞书群，取到群编号；群名填到下面。</li>
          <li>凭据存放在安全保管中。</li>
          <li>事件订阅二选一：长连接常驻进程，或公网回调转发进控制台消息队列。收到的提问进现有队列状态机，不另建一套待我定。</li>
          <li>负责回复的人在下面选好（按中文名）；绑好后这里能直接发测试消息到群里。</li>
        </ol>
        </div></details>
      </section>
    </div>
  );
}


// ---------- 愿景思维导图 / 平台清单 / 费用额度 ----------
// Vision is a real mind map: one centre, six branch lines, two child
// nodes per branch, dashed cross-line dependencies. Drag to pan, pinch
// or +/- to zoom, tap any node for its detail card. Platform and cost
// data are the recorded facts from the brief (2026-12-14); anything not
// recorded says 未记录 / 未连接 — numbers are never invented.

type PlatformInfo = {
  name: string;
  tier: string;
  model: string;
  effort: string;
  who: string;
  status: string;
  costBig: string;
  costNote: string;
  costUsed: string;
  costUpdated: string;
  costBarPct: number | null;
  costBarLabel: string;
};
const PLATFORMS: PlatformInfo[] = [
  {
    name: "Muse",
    tier: "高端",
    model: "Muse Spark",
    effort: "思考未记录",
    who: "小总（总指挥）",
    status: "在用 · 总指挥调度、派活、汇总",
    costBig: "未记录",
    costNote: "额度暂未自动刷新",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Codex CLI",
    tier: "高端（6.2 Terra 中端）",
    model: "GPT Plus · 6.3 Astra 优先，6.2 Terra 少用",
    effort: "思考按额度压低",
    who: "按需派 GPT 的活（名单里对上的人列在下面）",
    status: "在用 · 曾撞 Plus 上限，6.3 已重置可用",
    costBig: "未记录",
    costNote: "Plus 剩余额度百分比未记录",
    costUsed: "近 24 小时消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Claude Code",
    tier: "高端",
    model: "Sonnet 5 主力（经中转通道，折扣分组）",
    effort: "思考未记录",
    who: "审美与提示词把关（名单里对上的人列在下面）",
    status: "在用 · 审美把关、提示词、研究线",
    costBig: "未记录",
    costNote: "接上账单后显示余额",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无",
  },
  {
    name: "OpenCode",
    tier: "中端/有限（DeepSeek 中端，免费小模型有限）",
    model: "Go 订阅 + 免费模型（DeepSeek V4.1 Flash / SubQ Savant 1.4 Free / Muse Ember 1.1 Free 等）",
    effort: "思考未记录",
    who: "免费模型小弟（名单里对上的人列在下面）",
    status: "在用 · 免费共用每日额度，Go 共用池按 5 小时 / 周 / 月窗口",
    costBig: "未公布",
    costNote: "免费共用每日额度数量官方未公布；Go 共用池 5 小时 / 周 / 月窗口",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "DeepSeek",
    tier: "中端",
    model: "DeepSeek V4.1 Flash（经 OpenCode）",
    effort: "思考未记录",
    who: "暂无固定执行者 · 控制台聊天改造按需调用",
    status: "在用 · 经 OpenCode 免费额度",
    costBig: "未记录",
    costNote: "跟 OpenCode 免费共用每日额度，单独剩多少未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Qoder 国际版",
    tier: "中端（常规模型；Flash 轻量档有限）",
    model: "Qwen / DeepSeek / GLM / Kimi 等常规模型，扣 Credits",
    effort: "思考未记录",
    who: "暂无固定执行者 · 杂活按需调用（免费额度）",
    status: "在用 · 免费额度自己看着用",
    costBig: "未记录",
    costNote: "Credits 剩余未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Qoder CN",
    tier: "中端（常规模型；Flash 轻量档有限）",
    model: "Qwen / DeepSeek / GLM / Kimi 等常规模型，扣 Credits",
    effort: "思考未记录",
    who: "暂无固定执行者 · 杂活按需调用（CN 账号）",
    status: "在用 · 升级价 Pro 59 元/月、Pro+ 169 元/月、Ultra 559 元/月，都没买",
    costBig: "未记录",
    costNote: "Credits 剩余未记录；升级价 Pro 59 / Pro+ 169 / Ultra 559 元每月，未买",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "ZCode",
    tier: "中端",
    model: "GLM",
    effort: "思考未记录",
    who: "暂无固定执行者 · 7 天体验中，按需调用",
    status: "CLI 通道故障待修 · 体验期内",
    costBig: "未记录",
    costNote: "7 天体验，剩余额度未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "MiniMax Code",
    tier: "中端",
    model: "MiniMax-M4（mcode，国内站订阅）",
    effort: "思考未记录",
    who: "暂无固定执行者 · 复核与杂活按需调用",
    status: "在用 · 国内站订阅已登录",
    costBig: "未记录",
    costNote: "订阅内具体剩余额度未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "GLM API",
    tier: "中端",
    model: "glm-5.3 直连",
    effort: "思考未记录",
    who: "按需直连调用（名单里对上的人列在下面）",
    status: "已连接",
    costBig: "未记录",
    costNote: "订阅内具体剩余额度未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Gemini CLI",
    tier: "中端",
    model: "Gemini（API Key）",
    effort: "思考 high，不用 ultra",
    who: "暂无固定执行者 · 搜索与杂活按需调用",
    status: "在用 · 额度还满，直接用到完",
    costBig: "未记录",
    costNote: "API Key 剩余额度未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Today",
    tier: "高端",
    model: "Kimi K3.1 Pro（网页已登录）",
    effort: "思考未记录",
    who: "暂无固定执行者 · 遇到难题时按需调用",
    status: "在用 · 网页会话已登录，遇到难题直接用",
    costBig: "未记录",
    costNote: "免费额度剩多少未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "未连接",
    costBarPct: null,
    costBarLabel: "暂无额度",
  },
  {
    name: "Orca",
    tier: "不适用（编排层）",
    model: "编排层本身免费，成本在 Agent 额度",
    effort: "不适用（编排层）",
    who: "六条线路的执行层",
    status: "按需启停 · 闲时不开，不常驻吃内存",
    costBig: "免费",
    costNote: "编排层本身不花钱，花的钱算在各 Agent 平台额度里",
    costUsed: "本身零消耗",
    costUpdated: "不用刷新",
    costBarPct: 0,
    costBarLabel: "本身不占额度",
  },
];

const VISION_LINES: Record<
  string,
  { vision: string; stage: string; next: string; platform: string; sStage: string; sNext: string }
> = {
  "main-project": {
    vision: "通用开放世界小说运行时，模型原生表达、界面退到不可见",
    stage: "测试站持续迭代，创角闭环与表达自主权在攻",
    sStage: "创角闭环在攻",
    sNext: "真机验收",
    next: "第一个完整创角闭环真机验收",
    platform: "多平台协作 · 小总调度",
  },
  egi: {
    vision: "模型自己创造交互，不是套固定组件",
    stage: "解除历史表达限制，认知与可发现性实验中",
    sStage: "解除表达限制",
    sNext: "无预制组合实验",
    next: "无预制组合的真实多模型实验",
    platform: "Claude Code · Sonnet 5",
  },
  k3: {
    vision: "生成与传输的表达内核，模型像写正文一样用组件",
    stage: "内核研发推进中，渲染器已换新",
    sStage: "渲染器已换新",
    sNext: "能力矩阵验证",
    next: "内核能力矩阵与等价性验证",
    platform: "首席科学家带队 · Muse 子代理",
  },
  stream: {
    vision: "边生成边出界面，生成与呈现同步",
    stage: "复刻流式机制，两边同时研发",
    sStage: "两边同时研发",
    sNext: "编译器进生产",
    next: "增量界面编译器落地生产",
    platform: "多平台协作 · 小总调度",
  },
  console: {
    vision: "你看得见、点得动、派得了活的工程控制台",
    stage: "聊天式 + Orca 融入，愿景导图与平台费用补齐中",
    sStage: "导图平台费用",
    sNext: "自动刷新接通",
    next: "数据自动刷新",
    platform: "DeepSeek / Claude Code",
  },
  infra: {
    vision: "Orca 编排、工具与通道稳稳托住六条线",
    stage: "Orca 按需启停，多集群工程制度已立",
    sStage: "工程制度已立",
    sNext: "六线登记补齐",
    next: "六线任务登记与 Git 仓补齐",
    platform: "Orca 编排层",
  },
};
// Phone-first mind map geometry: portrait stage (390x516 design units),
// centre on top, six branches in two columns of three, each branch card
// carries its 当前阶段 / 下一目标 rows inside the card. The stage scales
// uniformly to the container width (aspect-ratio + container-query font
// sizes), so at 320/360/390/430px nothing overflows, clips or truncates.
// Zoom controls live below the stage in normal flow — never overlaid,
// never cut off.
const VISION_LAYOUT: Record<string, { col: 0 | 1; row: 0 | 1 | 2 }> = {
  "main-project": { col: 0, row: 0 },
  egi: { col: 0, row: 1 },
  stream: { col: 0, row: 2 },
  k3: { col: 1, row: 0 },
  console: { col: 1, row: 1 },
  infra: { col: 1, row: 2 },
};
const VISION_W = 390;
const VISION_H = 516;
const VISION_COL_X = [98, 292];
const VISION_ROW_Y = [146, 294, 442];
const VISION_DEPS: { from: string; to: string; label: string; lx: number; ly: number }[] = [
  { from: "k3", to: "egi", label: "内核供表达", lx: 195, ly: 220 },
  { from: "egi", to: "main-project", label: "表达进游戏", lx: 98, ly: 220 },
  { from: "stream", to: "main-project", label: "流式进游戏", lx: 195, ly: 368 },
  { from: "infra", to: "console", label: "数据供控制台", lx: 292, ly: 368 },
];

type VisionDetail = { label: string; value: string }[];
type VisionChild = { id: string; title: string; short: string; detail: VisionDetail };
type VisionBranch = {
  id: string;
  title: string;
  sub: string;
  x: number;
  y: number;
  detail: VisionDetail;
  children: VisionChild[];
};

function VisionMap({
  snap,
  bots,
}: {
  snap: Snapshot;
  bots: Bot[];
  compact?: boolean;
}) {
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden } = useDecisionsCtx();
  const now = useNow(60000);
  const [selected, setSelected] = useState<string>("centre");
  const [view, setView] = useState({ scale: 1, x: 0, y: 0 });
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<{ dist: number; scale: number } | null>(null);
  const dragged = useRef(false);

  const centreDetail = useMemo<VisionDetail>(() => {
    const done = snap.tasks.filter((t) => t.status === "DONE").length;
    return [
      { label: "总愿景", value: "通用开放世界小说运行时，模型原生表达、界面退到不可见" },
      { label: "进度", value: `任务做完 ${done}/${snap.tasks.length} 件` },
      { label: "负责人", value: "小总（总指挥）" },
      { label: "平台模型", value: "Muse · Muse Spark" },
    ];
  }, [snap]);

  const branches = useMemo<VisionBranch[]>(() => {
    const out: VisionBranch[] = [];
    for (const line of LINES) {
      const v = VISION_LINES[line.id];
      const pos = VISION_LAYOUT[line.id];
      if (!v || !pos) continue;
      const tasks = snap.tasks.filter((t) => t.line === line.id);
      const lineDone = tasks.filter((t) => t.status === "DONE").length;
      const running = tasks.filter((t) => taskGroup(t, now) === "running").length;
      const gates = openGates(tasks, decidedHidden).length;
      const owners = [...new Set<string>(tasks.map((t) => t.owner).filter(Boolean))].map(
        (o) => displayName(o),
      );
      const status =
        tasks.length === 0
          ? "还没任务登记到这条线"
          : `${tasks.length} 件任务 · 做完 ${lineDone}${running ? ` · 正在做 ${running}` : ""}${gates ? ` · ${gates} 件等你拍板` : ""}`;
      const ownerText = owners.length
        ? owners.slice(0, 4).join("、") + (owners.length > 4 ? ` 等 ${owners.length} 人` : "")
        : "还没登记负责人";
      out.push({
        id: line.id,
        title: line.name,
        sub: line.desc,
        x: VISION_COL_X[pos.col] ?? 98,
        y: VISION_ROW_Y[pos.row] ?? 146,
        detail: [
          { label: "愿景", value: v.vision },
          { label: "当前阶段", value: v.stage },
          { label: "下一目标", value: v.next },
          { label: "状态", value: status },
          { label: "负责人", value: ownerText },
          { label: "平台模型", value: v.platform },
        ],
        children: [
          {
            id: `${line.id}-stage`,
            title: "当前阶段",
            short: v.sStage,
            detail: [
              { label: "属于", value: line.name },
              { label: "当前阶段", value: v.stage },
              { label: "状态", value: status },
              { label: "负责人", value: ownerText },
              { label: "平台模型", value: v.platform },
            ],
          },
          {
            id: `${line.id}-next`,
            title: "下一目标",
            short: v.sNext,
            detail: [
              { label: "属于", value: line.name },
              { label: "下一目标", value: v.next },
              { label: "状态", value: status },
              { label: "负责人", value: ownerText },
              { label: "平台模型", value: v.platform },
            ],
          },
        ],
      });
    }
    return out;
  }, [snap, now, decidedHidden, displayName]);

  const byId = new Map(branches.map((b) => [b.id, b]));
  const selTitle =
    selected === "centre"
      ? "主线项目"
      : (byId.get(selected)?.title ??
        branches.flatMap((b) => b.children).find((c) => c.id === selected)?.title ??
        "主线项目");
  const selDetail =
    selected === "centre"
      ? centreDetail
      : (byId.get(selected)?.detail ??
        branches.flatMap((b) => b.children).find((c) => c.id === selected)?.detail ??
        centreDetail);

  const clampScale = (v: number) => Math.min(2.4, Math.max(1, v));
  const clampPan = (v: number) => Math.min(220, Math.max(-220, v));
  const zoom = (factor: number) =>
    setView((v) => {
      const scale = clampScale(v.scale * factor);
      return scale === 1 ? { scale: 1, x: 0, y: 0 } : { ...v, scale };
    });

  const onPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    // Touch: never capture — a vertical finger swipe must scroll the page
    // (touch-action: pan-y hands it to the browser, which cancels our
    // pointer). Capture only mouse/pen drags; pinch still arrives as two
    // pointers because pan-y does not claim pinch-zoom.
    if (e.pointerType !== "touch")
      (e.target as HTMLElement).setPointerCapture?.(e.pointerId);
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    dragged.current = false;
    if (pointers.current.size === 2) {
      const [a, b] = [...pointers.current.values()];
      if (a && b)
        gesture.current = {
          dist: Math.hypot(a.x - b.x, a.y - b.y),
          scale: view.scale,
        };
    }
  };
  const onPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const prev = pointers.current.get(e.pointerId);
    if (!prev) return;
    const dx = e.clientX - prev.x;
    const dy = e.clientY - prev.y;
    pointers.current.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (Math.abs(dx) + Math.abs(dy) > 3) dragged.current = true;
    if (pointers.current.size === 2 && gesture.current) {
      const [a, b] = [...pointers.current.values()];
      if (a && b && gesture.current.dist > 0) {
        const dist = Math.hypot(a.x - b.x, a.y - b.y);
        const g = gesture.current;
        setView((v) => ({ ...v, scale: clampScale(g.scale * (dist / g.dist)) }));
      }
    } else if (pointers.current.size === 1 && view.scale > 1) {
      setView((v) => ({ ...v, x: clampPan(v.x + dx), y: clampPan(v.y + dy) }));
    }
  };
  const endPointer = (e: React.PointerEvent<HTMLDivElement>) => {
    pointers.current.delete(e.pointerId);
    if (pointers.current.size < 2) gesture.current = null;
  };
  const pick = (id: string) => {
    if (!dragged.current) setSelected(id);
  };

  return (
    <div className="mx-auto w-full max-w-[560px]">
      <p className="px-1 pb-2 text-[13px] leading-5 text-[var(--dim)]">
        点卡片看详情 · 虚线是跨线依赖 · 上下滑动翻页，双指捏合放大
      </p>
      <div
        role="application"
        aria-label="愿景思维导图，点节点看详情，上下滑动翻页，可双指缩放"
        className="vision-stage relative touch-pan-y select-none overflow-hidden rounded-2xl border border-[var(--border)] bg-[var(--sidebar)]"
        style={{ aspectRatio: `${VISION_W} / ${VISION_H}` }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endPointer}
        onPointerCancel={endPointer}
      >
        <div
          className="absolute inset-0"
          style={{
            transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})`,
            transformOrigin: "center center",
          }}
        >
          <svg
            className="absolute inset-0 h-full w-full"
            viewBox={`0 0 ${VISION_W} ${VISION_H}`}
            preserveAspectRatio="none"
            aria-hidden="true"
          >
            {branches.map((b) => (
              <path
                key={`c-${b.id}`}
                d={`M 195 62 L 195 ${b.y - 14} Q 195 ${b.y} ${b.x < 195 ? 181 : 209} ${b.y} L ${b.x < 195 ? 186 : 204} ${b.y}`}
                fill="none"
                stroke="var(--accent)"
                strokeWidth={2.5}
                vectorEffect="non-scaling-stroke"
                opacity={0.7}
              />
            ))}
            {VISION_DEPS.map((d) => {
              const a = byId.get(d.from);
              const b = byId.get(d.to);
              if (!a || !b) return null;
              return (
                <path
                  key={`${d.from}-${d.to}`}
                  d={`M ${a.x} ${a.y} Q 195 ${(a.y + b.y) / 2} ${b.x} ${b.y}`}
                  fill="none"
                  stroke="var(--amber)"
                  strokeWidth={2}
                  strokeDasharray="5 4"
                  vectorEffect="non-scaling-stroke"
                  opacity={0.85}
                />
              );
            })}
          </svg>
          {VISION_DEPS.map((d) => (
            <span
              key={`label-${d.from}-${d.to}`}
              aria-hidden="true"
              className="vision-dep-label pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-1/2 whitespace-nowrap rounded-full bg-[var(--sidebar)] px-1.5 py-px font-medium text-[var(--amber)]"
              style={{
                left: `${(d.lx / VISION_W) * 100}%`,
                top: `${(d.ly / VISION_H) * 100}%`,
              }}
            >
              {d.label}
            </span>
          ))}
          <button
            type="button"
            aria-label="看节点详情：主线项目总愿景"
            aria-pressed={selected === "centre"}
            onClick={() => pick("centre")}
            className="absolute z-20 flex -translate-x-1/2 -translate-y-1/2 flex-col items-center justify-center rounded-2xl ring-1 ring-[var(--accent)] bg-[var(--accent)] px-2 text-center text-[var(--on-accent)] shadow-sm"
            style={{
              left: "50%",
              top: `${(35 / VISION_H) * 100}%`,
              width: `${(168 / VISION_W) * 100}%`,
              height: `${(54 / VISION_H) * 100}%`,
            }}
          >
            <span className="vision-centre-title block font-bold leading-tight">主线项目</span>
            <span className="vision-centre-sub block leading-tight opacity-90">
              通用开放世界小说运行时
            </span>
          </button>
          {branches.map((b) => {
            const branchSelected =
              selected === b.id || b.children.some((c) => c.id === selected);
            return (
              <div
                key={b.id}
                className={`absolute z-10 flex -translate-x-1/2 -translate-y-1/2 flex-col rounded-2xl border bg-[var(--surface)] shadow-sm ${
                  branchSelected
                    ? "border-[var(--accent)] ring-1 ring-[var(--accent)]"
                    : "border-[var(--border)]"
                }`}
                style={{
                  left: `${(b.x / VISION_W) * 100}%`,
                  top: `${(b.y / VISION_H) * 100}%`,
                  width: `${(176 / VISION_W) * 100}%`,
                  height: `${(132 / VISION_H) * 100}%`,
                  padding: "2cqw",
                }}
              >
                <button
                  type="button"
                  aria-label={`看节点详情：${b.title}`}
                  aria-pressed={selected === b.id}
                  onClick={() => pick(b.id)}
                  className="w-full text-left"
                >
                  <span className="vision-branch-title block font-semibold leading-tight text-[var(--text)]">
                    {b.title}
                  </span>
                  <span className="vision-branch-sub mt-[0.6cqw] block leading-snug text-[var(--dim)]">
                    {b.sub}
                  </span>
                </button>
                <div className="mt-auto border-t border-[var(--border)] pt-[1.2cqw]">
                  {b.children.map((c) => (
                    <button
                      key={c.id}
                      type="button"
                      aria-label={`看节点详情：${b.title}${c.title}`}
                      aria-pressed={selected === c.id}
                      onClick={() => pick(c.id)}
                      className={`flex w-full items-baseline gap-[1.2cqw] rounded-lg px-[1cqw] py-[0.7cqw] text-left leading-snug ${
                        selected === c.id ? "bg-[var(--surface-alt)]" : ""
                      }`}
                    >
                      <span className="vision-child-label shrink-0 text-[var(--faint)]">
                        {c.title === "当前阶段" ? "阶段" : "目标"}
                      </span>
                      <span className="vision-child-text min-w-0 font-medium text-[var(--text)]">
                        {c.short}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      </div>
      <div className="mt-2 grid grid-cols-3 gap-2">
        <button
          type="button"
          aria-label="导图缩小"
          onClick={() => zoom(0.8)}
          className="flex min-h-[48px] items-center justify-center gap-1 rounded-full bg-[var(--surface)] text-[15px] font-semibold text-[var(--text)]"
        >
          <span aria-hidden="true" className="text-xl leading-none">−</span> 缩小
        </button>
        <button
          type="button"
          aria-label="导图放大"
          onClick={() => zoom(1.25)}
          className="flex min-h-[48px] items-center justify-center gap-1 rounded-full bg-[var(--surface)] text-[15px] font-semibold text-[var(--text)]"
        >
          <span aria-hidden="true" className="text-xl leading-none">+</span> 放大
        </button>
        <button
          type="button"
          aria-label="导图回到全图"
          onClick={() => setView({ scale: 1, x: 0, y: 0 })}
          className="flex min-h-[48px] items-center justify-center rounded-full bg-[var(--surface)] text-[15px] font-semibold text-[var(--text)]"
        >
          全图
        </button>
      </div>
      <div className="obs-item mt-2.5 rounded-[24px] bg-[var(--surface)] px-4 py-3">
        <h3 className="text-base font-semibold text-[var(--text)]">{selTitle}</h3>
        <div className="mt-1.5 space-y-1">
          {selDetail.map((d) => (
            <DetailLine key={d.label} label={d.label} value={d.value} />
          ))}
        </div>
      </div>
      <p className="mt-2 px-1 text-[13px] leading-5 text-[var(--faint)]">
        在干活的人 {bots.filter((b) => b.running).length} 个 · 六条线任务登记到线后，状态和负责人会自动跟上。
      </p>
    </div>
  );
}

function VisionPanel({ snap, bots }: { snap: Snapshot; bots: Bot[] }) {
  return (
    <div>
      <p className="px-1 pb-2.5 text-[15px] leading-6 text-[var(--dim)]">
        中心是总愿景，六条线各一条主枝，每枝挂当前阶段和下一目标，虚线是跨线依赖。一屏看全貌，点任何节点看详情。
      </p>
      <VisionMap snap={snap} bots={bots} />
    </div>
  );
}

function PlatformsPanel({ bots, snap }: { bots: Bot[]; snap: Snapshot }) {
  const { displayName } = usePrefsCtx();
  const [open, setOpen] = useState<string>(""); const [detailTab,setDetailTab]=useState("model");
  const inUse = PLATFORMS.filter((p) => p.status.startsWith("在用")).length;
  return (
    <div>
      <p className="page-lede">
        {PLATFORMS.length} 个平台，{inUse} 个在用。点一行看模型、额度和谁在用。
      </p>
      <div className="grp grp-divide mt-3">
        {PLATFORMS.map((p) => {
          const users = bots.filter((b) => platformOf(b.model, b.name, b.fn) === p.name);
          const running = users.filter((b) => b.running).length;
          const [state = "", ...restParts] = p.status.split(" · ");
          const rest = restParts.join(" · ");
          const live = state.startsWith("在用");
          const { provider, pending } = quotaForPlatform(snap, p.name);
          const lane = provider?.lanes[0];
          const remain = lane?.remain5hPct ?? null;
          const quotaText = provider
            ? quotaSummaryLine(snap, p.name).replace(/^额度：/, "")
            : pending
              ? "未连接"
              : "没记录";
          const isOpen = open === p.name;
          const logo = PLATFORM_LOGO[p.name];
          return (
            <section key={p.name} aria-label={`平台 ${p.name}`}>
              <button
                type="button"
                aria-expanded={isOpen}
                onClick={() => {setOpen(p.name);setDetailTab("model");}}
                className="row-btn plat-row"
              >
                <span aria-hidden="true" className="plat-logo">
                  {logo ? <img src={logo} alt="" width={26} height={26} /> : <b>{p.name.slice(0, 1)}</b>}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <span className="one-line text-[16px] font-semibold leading-6 text-[var(--text)]">{p.name}</span>
                    <span className="plat-tier">{p.tier.slice(0, 2)}</span>
                  </span>
                  <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
                    <span className={`plat-dot ${live ? "on" : ""}`} />
                    {state}
                    {users.length > 0 ? ` · ${users.length} 人${running ? `，${running} 人在干活` : ""}` : ""}
                  </span>
                </span>
                {remain !== null && (
                  <span className="shrink-0 text-[13px] tabular-nums text-[var(--dim)]">剩 {remain}%</span>
                )}
                <span aria-hidden="true" className={`chevron shrink-0 text-[var(--faint)] ${isOpen ? "open" : ""}`}>›</span>
              </button>
              {isOpen && (
                <HomeSubpage title={p.name} onClose={()=>setOpen("")}><section className="grp px-4 py-3 space-y-2"><p className="text-base font-semibold">{p.name} · {state}</p><ApprovedTabs label="平台详情分类" value={detailTab} onChange={setDetailTab} items={[{id:"model",label:"平台"},{id:"quota",label:"额度"},{id:"people",label:"成员"}]}/>{detailTab==="model"&&<>{rest&&<p>{rest}</p>}<DetailLine label="模型" value={p.model}/><DetailLine label="思考" value={p.effort}/></>}{detailTab==="quota"&&<>{remain!==null&&<div style={{height:12,background:"var(--surface-alt)",borderRadius:6,overflow:"hidden"}}><div className="quota-bar-fill" style={{height:"100%",width:`${Math.max(0,Math.min(100,remain))}%`,background:"var(--accent)"}}/></div>}<DetailLine label="额度" value={quotaText}/>{pending&&<p className="wx3-meta">{pending.note}</p>}</>}{detailTab==="people"&&<>{users.length?users.map(b=><DetailLine key={b.name} label={displayName(b.name)} value={b.running?"运行中":"未运行"}/>):<DetailLine label="登记用途" value={p.who}/>}</>}</section></HomeSubpage>
              )}
            </section>
          );
        })}
      </div>
    </div>
  );
}

// ---------- real quota (quota-live.json; agent-hud-open port) ----------
// MiniMax/GLM numbers come from snap.quota (direct file read or host
// write-back via saveSnapshot). Pending providers are labelled 待接入
// with the reason; no number is ever invented for them.
type QuotaData = Snapshot["quota"];
function quotaForPlatform(snap: Snapshot, platformName: string) {
  const q = snap.quota;
  if (platformName === "MiniMax Code")
    return { provider: q.providers.find((p) => p.provider === "minimax"), pending: undefined };
  if (platformName === "GLM API" || platformName === "ZCode")
    return {
      provider: platformName === "GLM API" ? q.providers.find((p) => p.provider === "glm") : undefined,
      pending: platformName === "ZCode" ? q.pending.find((p) => p.provider === "zcode") : undefined,
    };
  if (platformName === "OpenCode")
    return { provider: undefined, pending: q.pending.find((p) => p.provider === "opencode-go") };
  if (platformName.startsWith("Qoder"))
    return { provider: undefined, pending: q.pending.find((p) => p.provider === "qoder") };
  if (platformName === "Today")
    return { provider: undefined, pending: q.pending.find((p) => p.provider === "kimi") };
  return { provider: undefined, pending: undefined };
}
function quotaSummaryLine(snap: Snapshot, platformName: string): string {
  const { provider, pending } = quotaForPlatform(snap, platformName);
  if (provider) {
    const lane = provider.lanes[0];
    if (lane)
      return `额度：5小时剩余 ${lane.remain5hPct ?? "未记录"}% · 本周剩余 ${lane.remainWeekPct ?? "未记录"}%`;
    const week = provider.windows.find((w) => w.label === "周窗") ?? provider.windows[0];
    if (week)
      return `额度：${week.label}剩余 ${week.remaining ?? "未记录"}/${week.total ?? "未记录"}（已用 ${week.usedPct ?? "未记录"}%）`;
  }
  if (pending) return `额度未连接：${pending.note}`;
  return "";
}
// Agent HUD（jazzenchen/agent-hud-open，Apache-2.0）额度看板移植：
// 额度圆环（环心剩余百分比、70% 黄 / 90% 红）+ 卡片光晕随最高已用
// 比例变色 + 按天活动热力图。数字只来自 snap.quota 真数据与控制台
// 真实记录；待接入平台灰色虚线圆环占位，不编数字。
type QuotaWindow = {
  key: string;
  providerLabel: string;
  windowLabel: string;
  remainPct: number | null;
  usedPct: number | null;
  detail: string;
  resetText: string;
  resetAt: string;
};
function quotaWindows(q: QuotaData): QuotaWindow[] {
  const out: QuotaWindow[] = [];
  for (const p of q.providers) {
    for (const lane of p.lanes) {
      const tag = lane.model && lane.model !== "general" ? ` ${lane.model}` : "";
      out.push({
        key: `${p.provider}-5h${tag}`,
        providerLabel: p.label,
        windowLabel: `5小时窗${tag}`,
        remainPct: lane.remain5hPct,
        usedPct: lane.remain5hPct === null ? null : 100 - lane.remain5hPct,
        detail: lane.remain5hPct === null ? "未记录" : `已用 ${100 - lane.remain5hPct}%`,
        resetText: "重置时间待核对",
        resetAt: "",
      });
      out.push({
        key: `${p.provider}-week${tag}`,
        providerLabel: p.label,
        windowLabel: `本周窗${tag}`,
        remainPct: lane.remainWeekPct,
        usedPct: lane.remainWeekPct === null ? null : 100 - lane.remainWeekPct,
        detail: lane.remainWeekPct === null ? "未记录" : `已用 ${100 - lane.remainWeekPct}%`,
        resetText: "重置时间待核对",
        resetAt: "",
      });
    }
    for (const w of p.windows) {
      const remainPct =
        w.remaining !== null && w.total ? Math.round((w.remaining / w.total) * 100) : null;
      out.push({
        key: `${p.provider}-${w.label}`,
        providerLabel: p.label,
        windowLabel: w.label,
        remainPct,
        usedPct: w.usedPct,
        detail:
          w.remaining === null
            ? "未记录"
            : `剩 ${w.remaining}/${w.total ?? "未记录"} · 已用 ${w.usedPct === null ? "未记录" : Math.round(w.usedPct * 10) / 10}%`,
        resetText: w.nextResetAt ? `${clockText(w.nextResetAt)} 重置` : "重置时间待核对",
        resetAt: w.nextResetAt,
      });
    }
  }
  return out;
}
function quotaTone(usedPct: number | null): { ring: string; glow: string; word: string } {
  if (usedPct !== null && usedPct >= 90)
    return { ring: "var(--red)", glow: "rgba(217,45,32,0.16)", word: "快用完了" };
  if (usedPct !== null && usedPct >= 70)
    return { ring: "#d97706", glow: "rgba(217,119,6,0.16)", word: "有点紧" };
  return { ring: "var(--green)", glow: "rgba(14,159,110,0.13)", word: "还宽裕" };
}
function QuotaRing({
  remainPct,
  usedPct,
  label,
  pending = false,
  source, detail, updated, reset,
}: {
  remainPct: number | null;
  usedPct: number | null;
  label: string;
  pending?: boolean;
  source?:string; detail?:string; updated?:string; reset?:string;
}) {
  const [open,setOpen]=useState(false);
  const unknown=pending||remainPct===null||!Number.isFinite(remainPct);
  const r = 44;
  const c = 2 * Math.PI * r;
  const filled = unknown ? 0 : Math.max(0, Math.min(100, remainPct ?? 0));
  const [shown, setShown] = useState(0);
  useEffect(() => {
    const t = requestAnimationFrame(() => setShown(filled));
    return () => cancelAnimationFrame(t);
  }, [filled]);
  const tone = quotaTone(usedPct);
  return (
    <><button type="button" onClick={()=>setOpen(true)}
      className="relative grid h-[108px] w-[108px] shrink-0 place-items-center"
      aria-haspopup="dialog"
      aria-label={label}
    >
      <span
        aria-hidden="true"
        className="absolute inset-1 rounded-full"
        style={{
          background: unknown
            ? "transparent"
            : `radial-gradient(circle, ${tone.glow} 0%, transparent 70%)`,
        }}
      />
      <svg viewBox="0 0 108 108" className="h-[108px] w-[108px] -rotate-90" aria-hidden="true">
        <circle
          cx="54"
          cy="54"
          r={r}
          fill="none"
          stroke="var(--surface-alt)"
          strokeWidth="10"
          strokeDasharray={unknown ? "4 7" : undefined}
          strokeLinecap="round"
        />
        {!unknown && (
          <circle
            cx="54"
            cy="54"
            r={r}
            fill="none"
            stroke={tone.ring}
            strokeWidth="10"
            strokeLinecap="round"
            strokeDasharray={`${(shown / 100) * c} ${c}`}
            style={{ transition: "stroke-dasharray 900ms cubic-bezier(0.4,0,0.2,1)" }}
          />
        )}
      </svg>
      <span className="absolute text-center">
        <span
          className={`block text-[26px] font-bold leading-7 tabular-nums ${pending ? "text-[var(--faint)]" : "text-[var(--text)]"}`}
        >
          {unknown ? "—" : `${remainPct}%`}
        </span>
        <span className="block text-[11px] leading-4 text-[var(--dim)]">
          {pending ? "未连接" : unknown?"未获取":"剩余"}
        </span>
      </span>
    </button>{open&&<HomeSubpage title="额度详情" nested onClose={()=>setOpen(false)}><section className="grp p-4 space-y-3"><p className="font-semibold">{label}</p><DetailLine label="数据状态" value={pending?"未连接":unknown?"未取得剩余额度":"已有额度记录"}/><DetailLine label="来源" value={source||"未登记"}/><DetailLine label="更新时间" value={updated||"未知"}/><DetailLine label="重置" value={reset||"未知"}/><p className="wx3-meta">{detail||"未提供进一步说明"}</p></section></HomeSubpage>}</>
  );
}

// 按天活动热力图（Agent HUD Token 统计热力图移植）：只聚合控制台
// 真实记录（互发消息 + 事件），没有记录的日子是空格，不编历史用量。
function ActivityHeatmap({ snap, history }: { snap: Snapshot; history: HistoryPoint[] }) {
  const days = useMemo(() => {
    const counts = new Map<string, { msgs: number; events: number; snaps: number }>();
    const bump = (time: string, kind: "msgs" | "events" | "snaps") => {
      const ms = parseTime(time);
      if (ms === null) return;
      const d = new Date(ms);
      const key = `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
      const row = counts.get(key) ?? { msgs: 0, events: 0, snaps: 0 };
      row[kind] += 1;
      counts.set(key, row);
    };
    for (const m of snap.messages) bump(m.time, "msgs");
    for (const e of snap.events) bump(e.time, "events");
    for (const h of history) bump(h.at, "snaps");
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    // 15 周 × 7 天，最后一列是本周（周一起）
    const monday = new Date(today);
    monday.setDate(today.getDate() - ((today.getDay() + 6) % 7));
    const start = new Date(monday);
    start.setDate(monday.getDate() - 14 * 7);
    const cells: {
      key: string;
      date: Date;
      msgs: number;
      events: number;
      snaps: number;
      total: number;
      future: boolean;
    }[] = [];
    for (let i = 0; i < 15 * 7; i++) {
      const d = new Date(start);
      d.setDate(start.getDate() + i);
      const key = `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
      const row = counts.get(key) ?? { msgs: 0, events: 0, snaps: 0 };
      cells.push({
        key,
        date: d,
        msgs: row.msgs,
        events: row.events,
        snaps: row.snaps,
        total: row.msgs + row.events + row.snaps,
        future: d.getTime() > today.getTime(),
      });
    }
    return cells;
  }, [snap.messages, snap.events, history]);
  const [picked, setPicked] = useState<string>("");
  const max = Math.max(1, ...days.map((d) => d.total));
  const activeDays = days.filter((d) => d.total > 0).length;
  const totalRecords = days.reduce((s, d) => s + d.total, 0);
  const pickedCell = days.find((d) => d.key === picked);
  const shade = (total: number) =>
    total === 0
      ? "var(--surface-alt)"
      : `color-mix(in srgb, var(--green) ${Math.round(22 + (total / max) * 78)}%, var(--surface))`;
  const monthLabels: { col: number; label: string }[] = [];
  for (let col = 0; col < 15; col++) {
    const first = days[col * 7];
    const prev = col > 0 ? days[(col - 1) * 7] : undefined;
    if (first && (!prev || prev.date.getMonth() !== first.date.getMonth()))
      monthLabels.push({ col, label: `${first.date.getMonth() + 1}月` });
  }
  return (
    <section aria-label="活动热力图" className="grp px-5 py-5">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h3 className="text-[17px] font-semibold text-[var(--text)]">活动热力图</h3>
        <span className="text-[13px] text-[var(--dim)]">
          近 15 周 · {activeDays} 天有记录 · 共 {totalRecords} 条
        </span>
        {activeDays < 14 && (
          <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--dim)]">
            数据积累中
          </span>
        )}
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        点格子看当天。
      </p>
      <div className="relative mt-4">
        <div className="grid grid-cols-[repeat(15,minmax(0,1fr))] gap-[3px]" aria-hidden="true">
          {Array.from({ length: 15 }, (_, col) => (
            <span key={col} className="text-[11px] leading-4 text-[var(--faint)]">
              {monthLabels.find((m) => m.col === col)?.label ?? ""}
            </span>
          ))}
        </div>
        <div className="mt-1 grid grid-flow-col grid-cols-[repeat(15,minmax(0,1fr))] grid-rows-7 gap-[3px]">
          {days.map((d) => (
            <button
              key={d.key}
              type="button"
              disabled={d.future}
              aria-label={`${d.date.getMonth() + 1}月${d.date.getDate()}日，${d.total} 条记录`}
              onClick={() => setPicked(d.key)}
              className="heat-cell aspect-square w-full rounded-[4px] p-0"
              style={{
                background: d.future ? "transparent" : shade(d.total),
                outline: picked === d.key ? "2px solid var(--text)" : "none",
                outlineOffset: 1,
              }}
            />
          ))}
        </div>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[13px] text-[var(--dim)]">
        <span aria-live="polite" className="font-medium text-[var(--text)]">
          {pickedCell
            ? `${pickedCell.date.getMonth() + 1}月${pickedCell.date.getDate()}日：${pickedCell.total} 条（记录 ${pickedCell.snaps} · 消息 ${pickedCell.msgs} · 事件 ${pickedCell.events}）`
            : "点一个格子看当天条数"}
        </span>
        <span className="ml-auto flex items-center gap-1" aria-hidden="true">
          少
          {[0, 0.25, 0.5, 0.75, 1].map((f) => (
            <span
              key={f}
              className="inline-block h-3 w-3 rounded-[3px]"
              style={{ background: shade(Math.round(f * max)) }}
            />
          ))}
          多
        </span>
      </div>
    </section>
  );
}

function resetCountdown(resetAt: string, now: number): string {
  const ms = parseTime(resetAt);
  if (ms === null) return "";
  const diff = ms - now;
  if (diff <= 0) return "已到重置时间，等下次抓取";
  const days = Math.floor(diff / 86400000);
  const hrs = Math.floor((diff % 86400000) / 3600000);
  const mins = Math.floor((diff % 3600000) / 60000);
  return days > 0 ? `还有 ${days} 天 ${hrs} 小时重置` : `还有 ${hrs} 小时 ${mins} 分重置`;
}

// ---------- 通道类型台账（bot-quota-live.json v2 channels 节） ----------
// 数据源 backend/hud/bot_quota.py：每条通道标类型（API密钥壳=填key即用/账号订阅=
// 需登录账号）、当前真测状态、操作入口（去哪登录/填key/换钥匙）。只上真读到的行；
// 读不到明标未接通，不编通道状态。席位换绑告警仍看上方额度圆环与 quota 节原样。
const LEDGER_STATUS_TONE: Record<string, string> = {
  可用: "var(--green)",
  真测可用: "var(--green)",
  没登录: "var(--red)",
  密钥失效: "var(--red)",
  无额度: "var(--red)",
  待注册: "var(--amber)",
  未核验: "var(--amber)",
};
function ChannelLedgerCard() {
  const q = useQuery({
    queryKey: ["channel-ledger"],
    queryFn: () => api.getChannelLedger(),
    refetchInterval: 60000,
  });
  const led = q.data;
  const [openRow, setOpenRow] = useState<string>("");
  const tone = (s: string) => LEDGER_STATUS_TONE[s] ?? "var(--dim)";
  return (
    <section aria-label="通道类型台账" className="grp px-5 py-5">
      <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className="text-[17px] font-semibold text-[var(--text)]">通道类型台账</span>
        <span className="text-[13px] text-[var(--dim)]">
          API密钥壳填key即用 · 账号订阅需登录
        </span>
      </p>
      {q.isPending && !led && (
        <p className="mt-2 text-[13px] text-[var(--dim)]">正在读取…</p>
      )}
      {led && !led.wired && (
        <p role="alert" className="mt-2 text-[13px] leading-5 text-[var(--dim)]">
          暂无通道数据。
        </p>
      )}
      {led?.wired && led.stale && (
        <p className="mt-2 text-[13px] leading-5 text-[var(--amber)]">
          数据已过期。
        </p>
      )}
      {led?.wired && led.channels.length === 0 && (
        <p className="mt-2 text-[13px] text-[var(--dim)]">暂无通道。</p>
      )}
      {led?.wired && led.channels.length > 0 && (
        <ul className="grp-divide mt-2">
          {led.channels.map((c) => (
            <li key={c.provider} className="py-1">
              <button
                type="button"
                className="ledger-row-head"
                aria-expanded={openRow === c.provider}
                aria-label={`${c.label} 通道详情${openRow === c.provider ? "收起" : "展开"}`}
                onClick={() => setOpenRow(openRow === c.provider ? "" : c.provider)}
              >
              <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                <span className="text-[15px] font-semibold text-[var(--text)]">{c.label}</span>
                <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs text-[var(--dim)]">
                  {c.channelTypeLabel}
                </span>
                <span
                  className="rounded-full px-2 py-0.5 text-xs font-semibold"
                  style={{ color: tone(c.statusLabel), border: `1px solid ${tone(c.statusLabel)}` }}
                >
                  {c.statusLabel}
                </span>
                {c.weekRemainPct !== null && (
                  <span className="text-[13px] tabular-nums text-[var(--dim)]">
                    周剩 {c.weekRemainPct}%
                  </span>
                )}
                <span aria-hidden="true" className={`ledger-chev${openRow === c.provider ? " open" : ""}`}>›</span>
              </p>
              {c.weekRemainPct !== null && (
                <span className="quota-bar-track" aria-hidden="true">
                  <span
                    className="quota-bar-fill"
                    style={{
                      width: `${Math.max(0, Math.min(100, c.weekRemainPct))}%`,
                      background: tone(c.statusLabel),
                    }}
                  />
                </span>
              )}
              </button>
              <div className={`ledger-detail${openRow === c.provider ? " open" : ""}`}>
                <div className="ledger-detail-inner">
              <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
                登录：{c.action.login || "未记录"} · 填key：{c.action.fillKey || "未记录"} ·
                换钥匙：{c.action.rotateKey || "未记录"}
              </p>
              {(c.statusBasis || c.note || c.quotaRead !== "not_tracked") && (
                <p className="text-[13px] leading-5 text-[var(--faint)]">
                  依据 {c.statusBasis || "未标"}
                  {c.quotaRead !== "not_tracked" ? ` · 额度接口 ${c.quotaRead}` : ""}
                  {c.note ? ` · ${c.note}` : ""}
                </p>
              )}
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
      {led?.wired && led.checkedAt && <LiveFreshLine iso={led.checkedAt} label="台账判定时间" />}
    </section>
  );
}

function QuotaBoard({
  snap,
  onRefreshCosts,
  refreshing,
}: {
  snap: Snapshot;
  onRefreshCosts: () => void;
  refreshing: boolean;
}) {
  const q: QuotaData = snap.quota;
  const windows = quotaWindows(q);
  const fetched = q.fetchedAt ? clockText(q.fetchedAt) : "";
  const now = useNow(60000);
  const byProvider: { provider: QuotaData["providers"][number]; wins: QuotaWindow[] }[] =
    q.providers.map((p) => ({
      provider: p,
      wins: windows.filter((w) => w.providerLabel === p.label),
    }));
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-3 px-1">
        <h3 className="sec-title flex-1">额度圆环</h3>
        <button
          type="button"
          aria-label="刷新额度"
          disabled={refreshing}
          onClick={onRefreshCosts}
          className="flex min-h-[48px] items-center gap-2 rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-50"
        >
          <Icon d={ICON.refresh} size={16} />
          {refreshing ? "正在刷新…" : "刷新额度"}
        </button>
      </div>
      <FreshLine iso={q.fetchedAt} label="额度抓取时间" />
      {byProvider.length === 0 && (
        <section aria-label="额度总览" className="grp px-5 py-5">
          <p className="text-[15px] leading-6 text-[var(--text)]">
            暂无额度，点刷新重试。
          </p>
        </section>
      )}
      {/* 每家一张卡：每条额度窗一个圆环，两列排 */}
      {byProvider.map(({ provider: p, wins }) => {
        const pTone = quotaTone(
          wins.reduce<number | null>(
            (m, w) => (w.usedPct === null ? m : Math.max(m ?? 0, w.usedPct)),
            null,
          ),
        );
        return (
          <section
            key={p.provider}
            aria-label={`${p.label} 额度`}
            className="grp px-5 py-5"
            style={{
              background: `radial-gradient(110% 150% at 90% -30%, ${pTone.glow} 0%, transparent 55%), var(--surface)`,
            }}
          >
            <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
              <span className="text-[19px] font-semibold text-[var(--text)]">{p.label}</span>
              <span className="rounded-full bg-[var(--accent)] px-2 py-0.5 text-xs font-semibold text-[var(--on-accent)]">
                已连接
              </span>
              <span className="text-[13px] text-[var(--dim)]">
                {p.lanes[0]?.model
                  ? `模型 ${p.lanes[0].model}`
                  : p.level
                    ? `档位 ${p.level}`
                    : ""}
                {fetched ? ` · ${fetched} 抓取` : ""}
              </span>
            </p>
            <div className="mt-4 grid grid-cols-2 gap-x-3 gap-y-5">
              {wins.map((w) => (
                <div key={w.key} className="flex flex-col items-center text-center">
                  <QuotaRing
                    remainPct={w.remainPct}
                    usedPct={w.usedPct}
                    source={q.source||"未记录"} detail={w.detail} updated={fetched} reset={w.resetText}
                    label={`${p.label} ${w.windowLabel}剩余 ${w.remainPct==null?"未记录":w.remainPct+"%"}`}
                  />
                  <p className="mt-2 text-[15px] font-semibold text-[var(--text)]">
                    {w.windowLabel}
                  </p>
                  <p className="text-[13px] leading-5 tabular-nums text-[var(--dim)]">
                    {w.detail}
                  </p>
                  <p className="text-[13px] leading-5 tabular-nums text-[var(--dim)]">
                    {w.resetText}
                    {w.resetAt ? ` · ${resetCountdown(w.resetAt, now)}` : ""}
                  </p>
                </div>
              ))}
            </div>
          </section>
        );
      })}

      {/* 待接入：灰色虚线圆环占位 */}
      {q.pending.length > 0 && (
        <section aria-label="暂无额度的平台" className="grp px-5 py-5">
          <p className="text-[17px] font-semibold text-[var(--text)]">未连接</p>
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
            暂无额度。
          </p>
          <div className="mt-4 grid grid-cols-2 gap-x-3 gap-y-5">
            {q.pending.map((p) => (
              <div key={p.provider} className="flex flex-col items-center text-center">
                <QuotaRing
                  remainPct={null}
                  usedPct={null}
                  pending
                  detail={p.note} source={q.source||"未记录"} updated={fetched}
                  label={`${p.label} 额度未连接`}
                />
                <p className="mt-2 text-[15px] font-semibold text-[var(--text)]">{p.label}</p>
                <p className="text-[13px] leading-5 text-[var(--dim)]">{p.note}</p>
              </div>
            ))}
          </div>
        </section>
      )}
      {/* 通道类型台账：类型/真测状态/操作入口（bot_quota.py v2 产出） */}
      <ChannelLedgerCard />
      <p className="px-1 text-[13px] leading-5 text-[var(--faint)]">
        额度来源：{q.source || "未记录"}
        {fetched ? ` · 抓取于 ${fetched}` : " · 暂无数据"}
        。用量三维统计（时间 × 成员 × 模型）移植自 DS-Bot（Fei-Craft/DS-Bot，Apache-2.0），
        它只有 Token 无金额，费用层是我们补的；额度圆环与热力图移植自 Agent HUD
        （jazzenchen/agent-hud-open，Apache-2.0）。
      </p>
    </div>
  );
}

// ---------- 费用层（DS-Bot 三维统计 + 我们补的金额） ----------
// DS-Bot 设置→用量按时间/Bot/模型统计 Token，无费用金额；这里同口径
// 三维（时间窗切换 × 成员记录 × 模型）再补每模型单价/实际花费/订阅。
// 金额只来自 snap.costs 真实查账读数，查不到明标待核对。
type CostData = Snapshot["costs"];
// 费用告警线（默认值，不是任何真实预算）：接真账的人按自己的预算改这里，公开仓不写私人财政细则。
const DAILY_SPEND_ALERT_USD = 100;  // 全站单日总花费超此线 → 红字告警
const MODEL_DAILY_ALERT_USD = 50;   // 单通道当日消耗超此线 → 红字告警
type CostWindow = "today" | "week" | "month";
function costWindowStart(w: CostWindow): number {
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  if (w === "week") d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  if (w === "month") d.setDate(1);
  return d.getTime();
}
function usdText(v: number | null): string {
  return typeof v !== "number" || !Number.isFinite(v) ? "待核对" : `$${v.toFixed(v < 1 ? 3 : 2)}`;
}

function CostOverview({ snap }: { snap: Snapshot }) {
  const c: CostData = snap.costs;
  const bought = c.subscriptions.filter((s) => s.state === "已购");
  const notBought = c.subscriptions.filter((s) => s.state === "未买");
  return (
    <section aria-label="费用总览" className="grp px-5 py-5">
      <div className="wx3-bill-hero"><span>今日实际花费</span><strong>{usdText(c.todaySpentUsd)}</strong></div>
      <div className="wx3-bill-pair"><div><span>本月实际花费</span><b>{usdText(c.monthSpentUsd)}</b></div><div><span>中转余额</span><b>{usdText(c.balanceUsd)}</b></div></div>
      <div className="wx3-bill-fresh"><FreshLine iso={c.checkedAt} label="费用查账时间" /></div>
      <details className="wx3-inline-details"><summary>预算、订阅与统计说明 <span aria-hidden="true">›</span></summary><p className="text-[13px] text-[var(--dim)]">{c.todayNote}。{c.monthNote}。{c.balanceNote}。</p>
      <div className="mt-4">
        <p className="flex flex-wrap justify-between gap-2 text-[14px] text-[var(--text)]">
          <span className="font-medium">{c.budgetText || "预算待核对"}</span>
          <span className="tabular-nums text-[var(--dim)]">
            今日 {usdText(c.todaySpentUsd)} / 预算 6 块（币种待核对，不混算百分比）
          </span>
        </p>
        <div
          className="mt-2 h-2.5 overflow-hidden rounded-full bg-[var(--surface-alt)]"
          role="img"
          aria-label={`预算 6 块，今日已花 ${usdText(c.todaySpentUsd)}`}
        >
          <div
            className="h-full w-full opacity-60"
            style={{
              background:
                "repeating-linear-gradient(45deg, var(--border) 0 6px, transparent 6px 12px)",
            }}
          />
        </div>
      </div>
      <div className="mt-4 border-t border-[var(--border)] pt-3">
        <p className="text-[14px] font-medium text-[var(--text)]">
          订阅月费合计（已知项）：已购的月费都待核对，合计待核对
        </p>
        <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
          已购：{bought.map((s) => `${s.name}（${s.monthlyText}）`).join("、") || "无记录"}。
          已知价未买：{notBought.map((s) => `${s.name} ${s.monthlyText}`).join("、") || "无"}。
        </p>
        <p className="mt-1 text-[13px] leading-5 text-[var(--faint)]">
          {c.source}
          {c.checkedAt ? ` · 查账于 ${clockText(c.checkedAt)}` : ""}
        </p>
      </div>
    </details></section>
  );
}

function CostAlerts({ snap }: { snap: Snapshot }) {
  const c: CostData = snap.costs;
  const alerts: { level: "red" | "yellow" | "green"; text: string }[] = [];
  // 告警线是默认口径：私人财政细则（具体上限、账号档位）不进公开仓，
  // 接真账者按自己的预算改这两个常量（运行制度 §六：单日超线告警）。
  for (const d of c.daily) {
    if (d.spentUsd !== null && d.spentUsd > DAILY_SPEND_ALERT_USD)
      alerts.push({ level: "red", text: `${d.date} 一天花了 $${d.spentUsd.toFixed(2)}，超单日花费告警线 $${DAILY_SPEND_ALERT_USD}。${d.note}` });
  }
  for (const m of c.models) {
    if (m.spentUsd !== null && m.spentUsd > MODEL_DAILY_ALERT_USD)
      alerts.push({ level: "red", text: `${m.name} ${m.window}花了 $${m.spentUsd.toFixed(2)}，超单日花费告警线 $${MODEL_DAILY_ALERT_USD}。` });
  }
  for (const w of quotaWindows(snap.quota)) {
    if (w.usedPct !== null && w.usedPct >= 90)
      alerts.push({ level: "red", text: `${w.providerLabel} ${w.windowLabel}已用 ${w.usedPct}%，快用完了。` });
    else if (w.usedPct !== null && w.usedPct >= 70)
      alerts.push({ level: "yellow", text: `${w.providerLabel} ${w.windowLabel}已用 ${w.usedPct}%，有点紧。` });
  }
  if (alerts.length === 0) return null;
  const dot = { red: "var(--red)", yellow: "#d97706", green: "var(--green)" };
  return (
    <section aria-label="费用告警" className="grp grp-divide px-5">
      {alerts.map((a, i) => (
        <p key={i} className="flex items-start gap-2.5 py-3 text-[14px] leading-6 text-[var(--text)]">
          <span
            aria-hidden="true"
            className="mt-[7px] h-2.5 w-2.5 shrink-0 rounded-full"
            style={{ background: dot[a.level] }}
          />
          <span>{a.text}</span>
        </p>
      ))}
    </section>
  );
}

function DailyTrend({ snap, win }: { snap: Snapshot; win: CostWindow }) {
  const [day,setDay]=useState("");
  const start = costWindowStart(win);
  const rows = snap.costs.daily.filter((d) => {
    const ms = Date.parse(`${d.date}T00:00:00`);
    return !Number.isNaN(ms) && ms >= start;
  });
  const max = Math.max(0.01, ...rows.map((d) => typeof d.spentUsd==="number"&&Number.isFinite(d.spentUsd)?d.spentUsd:0));
  return (
    <section aria-label="按天花费趋势" className="grp px-5 py-5">
      <h3 className="text-[17px] font-semibold text-[var(--text)]">按天花费</h3>
      {rows.length === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          这段时间暂无账单记录。
        </p>
      ) : (
        <div className="mt-3 space-y-3">
          {rows.map((d) => (
            <div key={d.date}><button type="button" className="w-full text-left min-h-[44px]" aria-label={`查看 ${d.date} 费用流水`} onClick={()=>setDay(d.date)}>
              <p className="flex flex-wrap justify-between gap-2 text-[14px] tabular-nums text-[var(--text)]">
                <span className="font-medium">{d.date}</span>
                <span className={(d.spentUsd ?? 0) > 5 ? "font-semibold text-[var(--red)]" : ""}>
                  {usdText(d.spentUsd)}
                </span>
              </p>
              <div className="mt-1 h-2.5 overflow-hidden rounded-full bg-[var(--surface-alt)]" style={(d.spentUsd==null||!Number.isFinite(d.spentUsd))?{border:"1px dashed var(--faint)"}:undefined}>
                <div
                  className="bar-fill h-full rounded-full"
                  style={{
                    width: `${Math.max(0, ((typeof d.spentUsd==="number"&&Number.isFinite(d.spentUsd)?d.spentUsd:0) / max) * 100)}%`,
                    background: (d.spentUsd ?? 0) > 5 ? "var(--red)" : "var(--primary)",
                  }}
                />
              </div>
              <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">{(d.spentUsd==null||!Number.isFinite(d.spentUsd))?"未知 · ":d.spentUsd===0?"已记录零费用 · ":""}{d.note}</p></button>
            </div>
          ))}
        </div>
      )}
      {day&&<HomeSubpage title={`${day} 费用流水`} nested onClose={()=>setDay("")}><CostLedgerSection snap={snap} initialDay={day}/></HomeSubpage>}
    </section>
  );
}

function ModelCostList({ snap, win }: { snap: Snapshot; win: CostWindow }) {
  const [sort, setSort] = useState<"spent" | "price" | "name">("spent");
  const [open, setOpen] = useState<string>("");
  const start = costWindowStart(win);
  const recordCount = (name: string) => {
    const key = name.toLowerCase().includes("sonnet")
      ? "sonnet"
      : name.toLowerCase().includes("minimax")
        ? "minimax"
        : name.toLowerCase().includes("glm")
          ? "glm"
          : name.toLowerCase().includes("deepseek") || name.includes("免费模型")
            ? "deepseek"
            : name.toLowerCase().includes("kimi")
              ? "kimi"
              : name.toLowerCase().includes("gemini")
                ? "gemini"
                : "";
    if (!key) return null;
    return snap.messages.filter(
      (m) =>
        m.model.toLowerCase().includes(key) &&
        (parseTime(m.time) ?? 0) >= start,
    ).length;
  };
  const models = [...snap.costs.models].sort((a, b) =>
    sort === "spent"
      ? (b.spentUsd ?? -1) - (a.spentUsd ?? -1)
      : sort === "price"
        ? (b.priceOutUsdPerM ?? -1) - (a.priceOutUsdPerM ?? -1)
        : a.name.localeCompare(b.name, "zh-CN"),
  );
  const chip = (key: typeof sort, label: string) => (
    <button
      key={key}
      type="button"
      aria-label={`按${label}排序模型费用`}
      aria-pressed={sort === key}
      onClick={() => setSort(key)}
      className={`min-h-[48px] shrink-0 rounded-full px-4 py-2 text-[15px] font-medium ${sort === key ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"}`}
    >
      {label}
    </button>
  );
  return (
    <div>
      <div className="flex items-center gap-2 px-1">
        <h3 className="sec-title flex-1">每模型费用</h3>
        {chip("spent", "花费")}
        {chip("price", "单价")}
        {chip("name", "名字")}
      </div>
      <div className="grp grp-divide mt-3 px-5">
        {models.map((m) => {
          const isOpen = open === m.name;
          const recs = recordCount(m.name);
          const inWindow =
            m.spentUsd === 0 ||
            (m.spentDate !== "" &&
              Date.parse(`${m.spentDate}T00:00:00`) >= start);
          const winLabel = win === "today" ? "今日" : win === "week" ? "本周" : "本月";
          return (
            <section key={m.name} aria-label={`${m.name} 费用明细`} className="py-3">
              <button
                type="button"
                aria-label={`${isOpen ? "收起" : "展开"} ${m.name} 费用明细`}
                aria-expanded={isOpen}
                onClick={() => setOpen(isOpen ? "" : m.name)}
                className="flex min-h-[56px] w-full items-center gap-3 text-left"
              >
                <span className="min-w-0 flex-1">
                  <span className="block text-[16px] font-semibold leading-6 text-[var(--text)]">
                    {m.name}
                  </span>
                  <span className="block text-[13px] leading-5 text-[var(--dim)]">
                    {m.channel} · {m.status} · {m.window}
                  </span>
                </span>
                <span className="w-[46%] shrink-0 text-right">
                  <span className="block text-[18px] font-bold leading-6 tabular-nums text-[var(--text)]">
                    {m.spentUsd === null
                      ? "待核对"
                      : inWindow
                        ? usdText(m.spentUsd)
                        : "该窗无查账"}
                  </span>
                  <span className="block text-[12px] leading-4 text-[var(--faint)]">
                    {m.spentUsd !== null && !inWindow
                      ? `${winLabel}无查账记录 · 已知 ${usdText(m.spentUsd)}（${m.window}）`
                      : m.spentNote || "实际花费待核对"}
                  </span>
                </span>
                <span aria-hidden="true" className={`chevron text-[var(--faint)] ${isOpen ? "open" : ""}`}>
                  ▾
                </span>
              </button>
              {isOpen && (
                <div className="obs-panel pb-2 pt-1">
                  <DetailLine
                    label="单价"
                    value={
                      m.priceInUsdPerM === null && m.priceOutUsdPerM === null
                        ? m.priceNote || "待核对"
                        : `输入 $${m.priceInUsdPerM ?? "待核对"} / 输出 $${m.priceOutUsdPerM ?? "待核对"} 每百万 token${m.priceNote ? ` · ${m.priceNote}` : ""}`
                    }
                  />
                  <DetailLine label="用量" value={m.usageText || "待核对"} />
                  {m.calls !== null && <DetailLine label="次数" value={`${m.calls} 次`} />}
                  {m.tokensText && <DetailLine label="Token" value={m.tokensText} />}
                  <DetailLine label="时间窗" value={m.window || "待核对"} />
                  <DetailLine
                    label="实际花费"
                    value={`${usdText(m.spentUsd)}${m.spentNote ? ` · ${m.spentNote}` : ""}`}
                  />
                  <DetailLine label="剩余" value={m.remainText || "待核对"} />
                  {m.resetText && <DetailLine label="重置" value={m.resetText} />}
                  {recs !== null && (
                    <DetailLine
                      label="窗口内记录"
                      value={`${recs} 条`}
                    />
                  )}
                  {m.detail && <DetailLine label="说明" value={m.detail} />}
                </div>
              )}
            </section>
          );
        })}
      </div>
      <p className="mt-2 px-1 text-[13px] leading-5 text-[var(--faint)]">
        金额按查账日期落到所选时间窗；累计口径或窗外日期标「该窗无查账」，已知数在行内注明口径。点一行看单价、用量、剩余与重置；订阅摊销与查不到的都标待核对。
      </p>
    </div>
  );
}

function MemberCostList({ snap, win }: { snap: Snapshot; win: CostWindow }) {
  const { displayName } = usePrefsCtx();
  const [showAll, setShowAll] = useState(false);
  const start = costWindowStart(win);
  const rows = snap.routes
    .map((r) => ({
      name: r.name,
      model: r.model,
      fn: r.fn,
      count: r.nodes.filter((n) => (parseTime(n.time) ?? 0) >= start).length,
      total: r.nodes.length,
    }))
    .filter((r) => r.count > 0)
    .sort((a, b) => b.count - a.count);
  const shown = showAll ? rows : rows.slice(0, 12);
  const max = Math.max(1, ...rows.map((r) => r.count));
  return (
    <section aria-label="按成员统计" className="grp px-5 py-5">
      <h3 className="text-[17px] font-semibold text-[var(--text)]">按成员（谁在用、用什么模型）</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        条数是活动量，不是费用。
      </p>
      {rows.length === 0 ? (
        <p className="mt-3 text-[14px] leading-6 text-[var(--dim)]">这个时间窗里还没有记录。</p>
      ) : (
        <div className="mt-3 space-y-3">
          {shown.map((r) => (
            <div key={r.name}>
              <p className="flex flex-wrap items-baseline gap-x-2 text-[15px] text-[var(--text)]">
                <span className="font-semibold">{displayName(r.name)}</span>
                <span className="text-[13px] text-[var(--dim)]">
                  {fnLabel(r.fn)} · {r.model}
                </span>
                <span className="ml-auto tabular-nums text-[var(--dim)]">
                  {r.count} 条 · 共 {r.total} 条
                </span>
              </p>
              <div className="mt-1 h-2 overflow-hidden rounded-full bg-[var(--surface-alt)]">
                <div
                  className="bar-fill h-full rounded-full bg-[var(--accent)]"
                  style={{ width: `${Math.max(2, (r.count / max) * 100)}%` }}
                />
              </div>
            </div>
          ))}
        </div>
      )}
      {rows.length > 12 && (
        <button
          type="button"
          aria-label={showAll ? "收起成员统计" : "展开全部成员统计"}
          onClick={() => setShowAll(!showAll)}
          className="mt-4 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)]"
        >
          {showAll ? "收起" : `看全部 ${rows.length} 人`}
        </button>
      )}
    </section>
  );
}

function CostsPanel({
  snap,
  history,
  onRefreshCosts,
  refreshing,
}: {
  snap: Snapshot;
  history: HistoryPoint[];
  onRefreshCosts: () => void;
  refreshing: boolean;
}) {
  const { spendCapPct, priceCapOutputUsdPerM } = snap.budget;
  const windows = quotaWindows(snap.quota);
  const [win, setWin] = useState<CostWindow>("week");
  const [costTab,setCostTab]=useState("bill");
  const winChip = (key: CostWindow, label: string) => (
    <button
      key={key}
      type="button"
      aria-label={`费用时间窗 ${label}`}
      aria-pressed={win === key}
      onClick={() => setWin(key)}
      className={`min-h-[48px] flex-1 rounded-full px-4 py-2 text-[15px] font-medium ${win === key ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"}`}
    >
      {label}
    </button>
  );
  return (
    <div className="wx3-costs space-y-3">
      <CostOverview snap={snap} />
      <div className="flex compact-tabs" role="group" aria-label="费用时间窗切换">{winChip("today", "今日")}{winChip("week", "本周")}{winChip("month", "本月")}</div>
      <div className="cost-hero" aria-label="费用总览">
        <div><b>{typeof snap.costs.balanceUsd === "number" && Number.isFinite(snap.costs.balanceUsd) ? `$${snap.costs.balanceUsd.toFixed(2)}` : "暂无"}</b><span>剩余额度（中转余额）</span></div>
        <div><b>{snap.quota.providers.length} 家</b><span>已连接</span></div>
        <div><b>{snap.quota.pending.length} 家</b><span>未连接</span></div>
      </div>
      <CostAlerts snap={snap} />
      <ApprovedTabs label="费用分类" value={costTab} onChange={setCostTab} items={[{id:"bill",label:"账单"},{id:"quota",label:"额度"},{id:"model",label:"模型"},{id:"member",label:"成员"}]}/>
      {costTab==="bill"&&<><DailyTrend snap={snap} win={win}/><ApprovedDetail title="实时会话费用"><CostLiveCard snap={snap}/></ApprovedDetail></>}
      {costTab==="model"&&<ModelCostList snap={snap} win={win}/>}
      {costTab==="member"&&<><MemberCostList snap={snap} win={win}/><ActivityHeatmap snap={snap} history={history}/></>}
      {costTab==="quota"&&<><QuotaBoard snap={snap} onRefreshCosts={onRefreshCosts} refreshing={refreshing}/>
      <p className="px-1 text-[14px] leading-6 text-[var(--dim)]">
        预算红线：所有钱最多用 {spendCapPct}% · 输出价超过 ${priceCapOutputUsdPerM}
        /百万 token 的模型禁用。
      </p>
      <h3 className="px-1 pt-2 sec-title">平台明细</h3>
      <div className="grp grp-divide px-5">
        {PLATFORMS.map((p) => {
          const quotaLine = quotaSummaryLine(snap, p.name);
          const big =
            p.name === "Claude Code" && typeof snap.costs.balanceUsd === "number" && Number.isFinite(snap.costs.balanceUsd)
              ? `$${snap.costs.balanceUsd.toFixed(2)}`
              : p.costBig;
          const { provider } = quotaForPlatform(snap, p.name);
          const wins = provider
            ? windows.filter((w) => w.providerLabel === provider.label && w.usedPct !== null)
            : [];
          const worst = wins.reduce<QuotaWindow | null>(
            (best, w) => (best === null || (w.usedPct ?? 0) > (best.usedPct ?? 0) ? w : best),
            null,
          );
          const barPct = worst ? worst.usedPct : p.costBarPct;
          return (
            <details key={p.name} aria-label={`${p.name} 费用额度`} className="wx3-platform-cost"><summary className="wx3-platform-summary">
                <span
                  aria-hidden="true"
                  className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-[var(--surface-alt)] text-[16px] font-bold text-[var(--text)]"
                >
                  {p.name.slice(0, 1)}
                </span>
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <span className="text-[16px] font-semibold text-[var(--text)]">{p.name}</span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-xs font-semibold ${p.tier.startsWith("高端") ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"}`}
                    >
                      {p.tier}
                    </span>
                  </p>
                  <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">{provider ? "已接入" : "待核对"}</p>
                </div>
                <div className="shrink-0 text-right">
                  <p className="text-[20px] font-bold leading-6 tabular-nums text-[var(--text)]">
                    {big}
                  </p>
                  <p className="text-[12px] leading-4 tabular-nums text-[var(--faint)]">
                    {p.costUpdated}
                  </p>
                </div>
              <span className="wx3-arrow" aria-hidden="true">›</span></summary><div className="wx3-detail-body"><p className="text-[13px] text-[var(--dim)]">{p.model} · {p.effort} · 谁在用：{p.who}</p>
              <p className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
                {quotaLine || p.costNote}
              </p>
              <div
                className="mt-2 h-2.5 overflow-hidden rounded-full bg-[var(--surface-alt)]"
                role="img"
                aria-label={
                  worst
                    ? `${p.name} ${worst.windowLabel}已用 ${worst.usedPct}%`
                    : p.costBarLabel
                }
              >
                {barPct !== null && barPct !== undefined ? (
                  <div
                    className="bar-fill h-full rounded-full"
                    style={{
                      width: `${Math.max(0, Math.min(100, barPct))}%`,
                      background: worst ? quotaTone(worst.usedPct).ring : "var(--accent)",
                    }}
                  />
                ) : (
                  <div
                    className="h-full w-full opacity-60"
                    style={{
                      background:
                        "repeating-linear-gradient(45deg, var(--border) 0 6px, transparent 6px 12px)",
                    }}
                  />
                )}
              </div>
              <p className="mt-1.5 flex flex-wrap gap-x-3 text-[13px] leading-5 text-[var(--dim)]">
                <span>
                  {worst ? `${worst.windowLabel}已用 ${worst.usedPct}%` : p.costBarLabel}
                </span>
                <span>{p.costUsed}</span>
              </p>
              {p.costBarPct === null && !provider && (
                <button
                  type="button"
                  aria-label={`刷新 ${p.name} 的额度`}
                  disabled={refreshing}
                  onClick={onRefreshCosts}
                  className="mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-medium text-[var(--text)] disabled:opacity-50"
                >
                  未连接 · 点这里请小总核对
                </button>
              )}
            </div></details>
          );
        })}
      </div>
      </>}
      {costTab==="bill"&&<section className="grp"><ApprovedDetail title="账单明细"><CostLedgerSection snap={snap}/></ApprovedDetail></section>}
            <details className="grp px-5 py-2">
        <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--accent)]">数据来源与抓取时间</summary>
      <section aria-label="额度抓取时间与来源" className="pb-3">
        <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">
          额度抓取时间与来源
        </h3>
        <div className="mt-1">
          <FreshLine iso={snap.quota.fetchedAt} label="额度抓取时间" />
        </div>
        <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
          来源：{snap.quota.source || "未记录"} · 已连接：
          {snap.quota.providers.map((p) => p.label || p.provider).join("、") ||
            "未连接"}
        </p>
        <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
          {snap.quota.pending.length > 0
            ? `未连接 ${snap.quota.pending.length} 家：${snap.quota.pending
                .map((p) => p.label || p.provider)
                .join("、")}`
            : "全部已连接。"}
        </p>
        <div className="mt-2 border-t border-[var(--border)] pt-2">
          <FreshLine iso={snap.costs.checkedAt} label="费用查账时间" />
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
            费用来源：{snap.costs.source || "未记录"}
          </p>
        </div>
      </section>
      </details>

    </div>
  );
}

function BudgetPanel({
  snap,
  history,
  onRefreshCosts,
  refreshing,
}: {
  snap: Snapshot;
  history: HistoryPoint[];
  onRefreshCosts: () => void;
  refreshing: boolean;
}) {
  const [section,setSection]=useState("cost");
  const { priceCapOutputUsdPerM, spendCapPct, compliant, banned } = snap.budget;
  const rawBalance = snap.costs.balanceUsd ?? snap.budget.relayUsd;
  const relayUsd = typeof rawBalance === "number" && Number.isFinite(rawBalance) ? rawBalance : null;
  const capUsd = relayUsd !== null ? (relayUsd * spendCapPct) / 100 : null;
  const [estimatePct,setEstimatePct]=useState<number|null>(null); const trialPct=estimatePct??spendCapPct;
  return (
    <div>
      <ApprovedTabs label="预算与资源" items={[{"id": "cost", "label": "费用"}, {"id": "budget", "label": "预算"}, {"id": "models", "label": "模型"}, {"id": "rules", "label": "规则"}]} value={section} onChange={setSection}/><div hidden={section!=="cost"}><CostsPanel snap={snap} history={history} onRefreshCosts={onRefreshCosts} refreshing={refreshing} /></div><div hidden={section!=="budget"}>
      <h3 className="mt-7 px-1 sec-title">预算</h3>
      <div className="mt-2 grid grid-cols-2 gap-2.5 sm:grid-cols-3">
        <Plaque value={relayUsd !== null ? `$${relayUsd.toFixed(2)}` : "—"} label="中转余额" />
        <Plaque
          value={`${spendCapPct}%`}
          label={capUsd !== null ? `可用上限 · $${capUsd.toFixed(2)}` : "可用上限"}
        />
        <div className="col-span-2 sm:col-span-1">
          <Plaque value={`≤$${priceCapOutputUsdPerM}`} label="价格红线 / 百万输出" />
        </div>
      </div>
      <div
        className="mt-4 h-2 overflow-hidden rounded-full bg-[var(--surface-alt)]"
        role="img"
        aria-label={`余额最多可用 ${spendCapPct}%，其余 ${100 - spendCapPct}% 不动`}
      >
        <div className="bar-fill h-full bg-[var(--accent)]" style={{ width: `${spendCapPct}%` }} />
      </div>
      <p className="mt-1.5 text-[13px] text-[var(--dim)]">
        深色段可用上限 <span className="font-semibold tabular-nums text-[var(--text)]">{spendCapPct}%</span>
        {" · "}浅色段不动{" "}
        <span className="font-semibold tabular-nums text-[var(--text)]">{100 - spendCapPct}%</span>
      </p>

      <div className="grp mt-3 space-y-3 p-4"><div className="flex justify-between items-center gap-2"><b>预算比例预估</b><span className="tabular-nums">{trialPct}%</span></div><input aria-label="预算比例预估" type="range" min={0} max={100} value={trialPct} onChange={e=>setEstimatePct(Number(e.target.value))} className="w-full accent-[var(--accent)]"/><div className="h-3 rounded-full bg-[var(--surface-alt)] overflow-hidden"><div className="h-full bg-[var(--accent)]" style={{width:`${trialPct}%`,transition:"width 180ms"}}/></div><div className="grid grid-cols-2 gap-2 text-sm"><DetailLine label="预估可用" value={relayUsd===null?"未知":`$${(relayUsd*trialPct/100).toFixed(2)}`}/><DetailLine label="预估保留" value={relayUsd===null?"未知":`$${(relayUsd*(100-trialPct)/100).toFixed(2)}`}/></div><p className="text-xs text-[var(--dim)]">试算，不改变预算。</p><button className="min-h-[44px] text-[var(--accent)]" onClick={()=>setEstimatePct(null)}>恢复现行比例</button></div>
      {snap.ledger.length > 0 && (
        <>
          <h3 className="mt-7 px-1 sec-title">流水</h3>
          <div className="grp grp-divide mt-3 px-5">
            {snap.ledger.map((row) => (
              <div key={row.item} className="py-2.5 text-sm sm:flex sm:flex-wrap sm:items-baseline sm:gap-x-3">
                <span className="block font-medium text-[var(--text)] sm:w-28 sm:shrink-0">{row.item}</span>
                <span className="mt-0.5 flex flex-wrap gap-x-3 sm:mt-0 sm:contents">
                  <span className="text-[var(--dim)]">{row.budget}</span>
                  <span className="font-medium text-[var(--text)]">{row.used}</span>
                  <span className="text-[var(--dim)] sm:ml-auto">{row.alert}</span>
                </span>
              </div>
            ))}
          </div>
        </>
      )}

      </div><div hidden={section!=="models"}><div className="mt-3 grid gap-6 sm:grid-cols-2">
        <div>
          <h3 className="text-sm font-semibold text-[var(--text)]">
            合规可用 <span className="font-normal tabular-nums text-[var(--faint)]">{compliant.length}</span>
          </h3>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {compliant.map((m) => (
              <span key={m} className="rounded-full border border-[var(--border)] px-2.5 py-1 text-[13px] text-[var(--text)]">
                {m}
              </span>
            ))}
            {compliant.length === 0 && <span className="text-sm text-[var(--dim)]">无记录</span>}
          </div>
        </div>
        <div>
          <h3 className="text-sm font-semibold text-[var(--text)]">
            已停用 <span className="font-normal tabular-nums text-[var(--faint)]">{banned.length}</span>
          </h3>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {banned.map((m) => (
              <span key={m} className="rounded-full bg-[var(--surface-alt)] px-2.5 py-1 text-[13px] text-[var(--dim)] line-through">
                {m}
              </span>
            ))}
            {banned.length === 0 && <span className="text-sm text-[var(--dim)]">无记录</span>}
          </div>
        </div>
      </div>

      </div><div hidden={section!=="rules"}>{snap.roles.length > 0 && (
        <>
          <h3 className="mt-7 text-sm font-semibold text-[var(--text)]">职务</h3>
          <div className="mt-1 divide-y divide-[var(--border)]">
            {snap.roles.map((r) => (
              <div key={r.role} className="py-2.5 text-sm sm:flex sm:flex-wrap sm:items-baseline sm:gap-x-3">
                <span className="block font-medium text-[var(--text)] sm:w-32 sm:shrink-0">{r.role}</span>
                <span className="mt-0.5 block min-w-0 break-words text-[var(--dim)] sm:mt-0 sm:flex-1">{r.assignee}</span>
              </div>
            ))}
          </div>
        </>
      )}
      {snap.notes.length > 0 && (
        <>
          <h3 className="mt-7 text-sm font-semibold text-[var(--text)]">备注</h3>
          <ul className="mt-1 space-y-1.5 text-sm leading-6 text-[var(--dim)]">
            {snap.notes.map((n, i) => (
              <li key={i} className="break-words">{n}</li>
            ))}
          </ul>
        </>
      )}
      {snap.opportunities.length > 0 && (
        <>
          <h3 className="mt-7 text-sm font-semibold text-[var(--text)]">机会</h3>
          <ul className="mt-1 space-y-1.5 text-sm leading-6 text-[var(--dim)]">
            {snap.opportunities.map((n, i) => (
              <li key={i} className="break-words">{n}</li>
            ))}
          </ul>
        </>
      )}
    </div></div>
  );
}

// 所有人全景（2026-12-14 串台修复）：不再用编队图谱的绝对定位卡片
// （87 人时卡片层层叠压、搜索与筛选被压住、连线穿过列表）。改成
// 简洁纵向列表：一行一人，搜索独立一行，筛选条吸顶在列表上方
// （不透明底，不与卡片重叠），分页加载，点人进他的对话。
type PeopleFilter = "all" | "running" | "stale" | "stopped" | "idle" | "norecord";

function FleetPanel({
  bots,
  chief,
  onBot,
}: {
  snap: Snapshot;
  bots: Bot[];
  chief: Bot | null;
  fnOrder: string[];
  sameModel: Map<string, { index: number; total: number }>;
  auto: boolean;
  onBot: (name: string) => void;
}) {
  const { displayName, noteOf } = usePrefsCtx();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<PeopleFilter>("all");
  const [visible, setVisible] = useState(30);
  const q = query.trim().toLowerCase();
  const bucket = (b: Bot): Exclude<PeopleFilter, "all"> =>
    b.running ? "running" : b.stale ? "stale" : b.stopped ? "stopped" : b.count > 0 ? "idle" : "norecord";
  const counts: Record<PeopleFilter, number> = {
    all: bots.length,
    running: bots.filter((b) => bucket(b) === "running").length,
    stale: bots.filter(b=>bucket(b)==="stale").length,
    stopped: bots.filter(b=>bucket(b)==="stopped").length,
    idle: bots.filter((b) => bucket(b) === "idle").length,
    norecord: bots.filter((b) => bucket(b) === "norecord").length,
  };
  const rank = (b: Bot) =>
    b.name === chief?.name ? 0 : b.running ? 1 : b.stale ? 2 : 3;
  const list = bots
    .filter(
      (b) =>
        (filter === "all" || bucket(b) === filter) &&
        (!q ||
          `${displayName(b.name)} ${fnLabel(b.fn)} ${platformOf(b.model, b.name, b.fn)} ${shortModel(b.model)}`
            .toLowerCase()
            .includes(q)),
    )
    .sort(
      (a, b) =>
        rank(a) - rank(b) ||
        (parseTime(b.last) ?? 0) - (parseTime(a.last) ?? 0) ||
        b.count - a.count,
    );
  const groups = clusterGroups(list, []);
  const grouped = groups.flatMap((g) => g.bots.map((bot, i) => ({bot, first: i === 0, count: g.bots.length, department: g.fn})));
  const shown = grouped.slice(0, visible);
  const filters: { id: PeopleFilter; label: string }[] = [
    { id: "all", label: "全部" },
    { id: "running", label: "运行中" },
    { id: "stale", label: "可能卡住" }, { id: "stopped", label: "已停" }, { id: "idle", label: "空闲" },
    { id: "norecord", label: "无记录" },
  ];
  const statusOf = (b: Bot) =>
    b.running
      ? { word: "正在干活", color: "var(--green)" }
      : b.stale
        ? { word: "可能卡住", color: "var(--amber)" }
        : b.stopped
          ? { word: "已停", color: "var(--faint)" }
          : b.count > 0
          ? { word: "没在跑", color: "var(--faint)" }
          : { word: "无记录", color: "var(--border)" };
  return (
    <div>
      <section className="grp p-3 space-y-3" aria-label="团队人员状态"><div className="flex items-center gap-3"><div className="shrink-0 text-center"><b className="text-2xl">{bots.length}</b><p className="wx3-meta">总人数</p></div><div className="min-w-0 flex-1"><div className="flex h-3 overflow-hidden rounded-full bg-[var(--surface-alt)]">{filters.slice(1).map((f,i)=><span key={f.id} style={{flex:counts[f.id],background:["var(--green)","var(--amber)","var(--dim)","var(--faint)","var(--border)"][i],transition:"flex 240ms"}}/>)}</div><div className="mt-2 grid grid-cols-2 gap-1">{filters.slice(1).map(f=><button key={f.id} aria-pressed={filter===f.id} onClick={()=>{setFilter(f.id);setVisible(30)}} className="min-h-[44px] text-left text-sm">{f.label} <b>{counts[f.id]}</b></button>)}</div></div></div></section>
      {/* 搜索 + 筛选吸顶：不透明米黄底，滚动时盖住列表但不与卡片叠压混排 */}
      <div className="sticky top-0 z-10 -mx-1 bg-[var(--bg)] px-1 pb-2.5 pt-1">
        <input
          type="search"
          aria-label="按名字、职能或平台找人"
          placeholder="按名字、职能或平台找人"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            setVisible(30);
          }}
          className="min-h-[52px] w-full bg-[var(--surface)] px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        <div
          className="chips-scroll mt-2 flex gap-2 overflow-x-auto pb-0.5"
          role="group"
          aria-label="按状态筛选"
        >
          {filters.map((f) => (
            <button
              key={f.id}
              type="button"
              aria-pressed={filter === f.id}
              aria-label={`只看${f.label}的人，共 ${counts[f.id]} 个`}
              onClick={() => {
                setFilter(f.id);
                setVisible(30);
              }}
              className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
                filter === f.id
                  ? "bg-[var(--accent)] text-[var(--on-accent)]"
                  : "bg-[var(--surface)] text-[var(--dim)]"
              }`}
            >
              {f.label} {counts[f.id]}
            </button>
          ))}
        </div>
      </div>
      <div className="wx-contacts grp grp-divide">
        {shown.map(({bot: b, first, count, department}) => {
          const st = statusOf(b);
          const note = noteOf(b.name);
          return (
            <div key={b.name}>
            {first && <p className="wx-contact-group">{department} · {count} 人</p>}
            <button
              type="button"
              aria-label={`打开${displayName(b.name)}的档案，${st.word}，${fnLabel(b.fn)}`}
              onClick={() => onBot(b.name)}
              className="person-row flex w-full items-center text-left hover:bg-[var(--surface-alt)]"
            >
              <Avatar
                name={b.name}
                running={b.running}
                chief={b.name === chief?.name}
                size={44}
              />
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-2">
                  <span
                    aria-hidden="true"
                    className={`h-2.5 w-2.5 shrink-0 rounded-full ${b.running ? "live-dot" : ""}`}
                    style={{ background: st.color }}
                  />
                  <span className="one-line min-w-0 text-[17px] font-semibold leading-6 text-[var(--text)]">
                    {displayName(b.name)}
                    {b.name === chief?.name && (
                      <span className="ml-1.5 text-[13px] font-normal text-[var(--faint)]">
                        总指挥
                      </span>
                    )}
                  </span>
                  <span className="shrink-0 text-[13px] font-medium" style={{ color: st.color }}>
                    {st.word}
                  </span>
                </span>
                <span className="one-line mt-0.5 block text-[14px] leading-5 text-[var(--dim)]">
                  {fnLabel(b.fn)}
                  {note ? ` · ${note}` : ""}
                  {b.running && b.task
                    ? ` · ${cleanRecordText(b.task)}`
                    : b.latest
                      ? ` · ${cleanRecordText(b.latest)}`
                      : ""}
                </span>
              </span>
              <span className="shrink-0 self-start pt-0.5 text-[12px] tabular-nums text-[var(--faint)]">
                {b.last ? listTimeLabel(b.last) : ""}
              </span>
            </button></div>
          );
        })}
        {list.length === 0 && (
          <p className="py-12 text-center text-[15px] text-[var(--dim)]">
            没有这样的人，换个词或换个筛选看看。
          </p>
        )}
      </div>
      {list.length > shown.length && (
        <button
          type="button"
          aria-label={`再看 30 个人，还剩 ${list.length - shown.length} 个`}
          onClick={() => setVisible((v) => v + 30)}
          className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
        >
          再看 30 个（已显示 {shown.length} / {list.length} 人）
        </button>
      )}
      {list.length > 0 && list.length <= shown.length && list.length > 30 && (
        <p className="py-3 text-center text-[13px] tabular-nums text-[var(--faint)]">
          {list.length} 个人都显示完了
        </p>
      )}
    </div>
  );
}


// ---------- shell: sidebar of bots + conversation ----------

function buildBots(snap: Snapshot, routes: Routes | undefined, now: number): Bot[] {
  const byName = new Map<string, Bot>();
  for (const fn of routes?.functions ?? []) {
    for (const a of fn.agents) {
      // 纯历史 agent（7 天以上没活动/没记录）不进名册：治「87 人 0 人在干」
      // 把历史累计人数当现有人数。feed 里真报到的工位下面还会补进来。
      if (!a.last || now - (parseTime(a.last) ?? 0) > 7 * 24 * 60 * 60 * 1000) continue;
      byName.set(a.name, {
        name: a.name,
        seat: a.seat,
        fn: fn.name,
        model: a.model,
        effort: a.effort,
        count: a.count,
        latest: a.latest,
        last: a.last,
        running: false,
        stale: a.running,
        stopped: false,
        status: a.running ? "RUNNING" : "",
        thinking: "",
        task: "",
      });
    }
  }
  // Only real workstations become bots: route roster + feed agents.
  // Names that merely received a message stay out of the roster.
  for (const a of snap.agents) {
    const bot = byName.get(a.legion);
    const claimed = a.status === "RUNNING";
    if (bot) {
      bot.stale = bot.stale || claimed;
      // Last activity = newest of route record and feed heartbeat.
      const cur = parseTime(bot.last);
      const upd = parseTime(a.updatedAt);
      if (upd !== null && (cur === null || upd > cur)) bot.last = a.updatedAt;
      bot.status = a.status;
      bot.thinking = a.thinking;
      bot.task = a.task;
      if (a.seat > 0) bot.seat = a.seat;
      if (!bot.latest && a.thinking) bot.latest = a.thinking;
    } else {
      byName.set(a.legion, {
        name: a.legion,
        seat: a.seat,
        fn: a.fn || "其他职能",
        model: a.model,
        effort: a.effort,
        count: 0,
        latest: a.thinking,
        last: a.updatedAt,
        running: false,
        stale: claimed,
        stopped: false,
        status: a.status,
        thinking: a.thinking,
        task: a.task,
      });
    }
  }
  // 治假 RUNNING，真状态三档（只看最后活动时间，不看记录自称）：
  // 10 分钟内有活动 = 在干；10–30 分钟 = 可能卡住；超 30 分钟或没
  // 活动记录 = 已停/旧记录，不算在干。汇总与列表共用这一口径。
  for (const bot of byName.values()) {
    const claimed = bot.stale;
    const ms = parseTime(bot.last);
    const age = ms === null ? null : now - ms;
    bot.running = claimed && age !== null && age <= 10 * 60 * 1000;
    bot.stale =
      claimed && age !== null && age > 10 * 60 * 1000 && age <= 30 * 60 * 1000;
    bot.stopped = claimed && !bot.running && !bot.stale;
  }
  return [...byName.values()];
}

// ---------- 日志与索引 ----------
// 宿主已落盘的真数据快照（2026-12-14 生成）：总索引 work/agents/INDEX.md
// + index.json 全量 528 条，日志本体 work/agents/shared/arch-log.json。
// 页面只显汇总与日志条目；全量条目在文件里，这里不假装能打开本地文件，
// 路径可复制，拿去 grep / 派活时贴给执行者。
const ARCH_LOG_ENTRIES: {
  date: string;
  type: "版本更新" | "架构归档" | "制度变更" | "产物登记";
  title: string;
  replaces: string;
  owner: string;
}[] = [
  {
    date: "2026-12-14",
    type: "制度变更",
    title: "三区/产物/日志总索引 INDEX.md+index.json（519条，build-index.py重跑更新）",
    replaces: "各区自己翻目录找文件",
    owner: "总控",
  },
  {
    date: "2026-12-14",
    type: "制度变更",
    title: "版本同步知识+旧架构归档日志+三区划分（共同/单独/产物）",
    replaces: "目录文件各写一份、旧知识留在现行文件",
    owner: "总控",
  },
  {
    date: "2026-12-14",
    type: "架构归档",
    title: "BASIC-INFO 旧版与 qoder 旧部署规矩归档",
    replaces: "build-liquid-glass-c 旧目录、旧 Qoder 站、钥匙不吊销定案",
    owner: "总控",
  },
  {
    date: "2026-12-14",
    type: "版本更新",
    title: "测试站 v1.3.164 RC6+界面第一批，限额钥匙自动切回",
    replaces: "旧预置钥匙",
    owner: "总控",
  },
  {
    date: "2026-12-14",
    type: "版本更新",
    title: "控制台白底重做+额度看板+奖惩榜+群聊复刻",
    replaces: "米黄日志式界面、额度手动填数",
    owner: "总控",
  },
  {
    date: "2026-12-13",
    type: "架构归档",
    title: "固定组件取消",
    replaces: "[选]灰卡固定套路",
    owner: "我",
  },
];

const ARCH_LOG_TYPE_COLOR: Record<string, string> = {
  版本更新: "#0e9f6e",
  架构归档: "#b54708",
  制度变更: "#9a4b27",
  产物登记: "#7c5cd6",
};

const INDEX_ZONES = [
  { name: "单独工作区 · Codex", path: "work/agents/codex/", count: 447 },
  { name: "单独工作区 · Qoder", path: "work/agents/qoder/", count: 65 },
  { name: "共同工作区", path: "work/agents/shared/", count: 11 },
  { name: "三区入口", path: "work/agents/", count: 5 },
];
const INDEX_KINDS = [
  { name: "任务书", count: 319 },
  { name: "报告", count: 152 },
  { name: "日志", count: 39 },
  { name: "守则/现行", count: 11 },
  { name: "其他", count: 6 },
  { name: "产物", count: 1 },
];
// 索引里点名的入口与共同文件（搜索能对上的索引名；全量 528 条在 index.json）。
const INDEX_NAMED = [
  { name: "INDEX.md 总索引（人读）", path: "work/agents/INDEX.md", zone: "三区入口" },
  { name: "index.json 总索引（机器读，历史登记）", path: "work/agents/index.json", zone: "三区入口" },
  { name: "build-index.py 索引生成器（重跑更新）", path: "work/agents/build-index.py", zone: "三区入口" },
  { name: "README.md 三区说明", path: "work/agents/README.md", zone: "三区入口" },
  { name: "BASIC-INFO.md", path: "work/agents/BASIC-INFO.md", zone: "三区入口" },
  { name: "COMMON-RULES.md 共同守则", path: "work/agents/shared/COMMON-RULES.md", zone: "共同工作区" },
  { name: "CURRENT.md 入口", path: "work/agents/shared/CURRENT.md", zone: "共同工作区" },
  { name: "ARCH-LOG.md 架构日志（人读）", path: "work/agents/shared/ARCH-LOG.md", zone: "共同工作区" },
  { name: "arch-log.json 架构日志（机器读）", path: "work/agents/shared/arch-log.json", zone: "共同工作区" },
  { name: "产物区登记 INDEX.md", path: "work/agents/shared/artifacts/INDEX.md", zone: "共同工作区 · 产物" },
];

function CopyPathRow({path,label}:{path:string;label?:string}){
 const [expanded,setExpanded]=useState(false); const [feedback,setFeedback]=useState("");
 return <div className="rounded-xl bg-[var(--surface-alt)] p-2 space-y-1"><div className="flex items-center gap-2"><button type="button" aria-label="查看完整路径" aria-expanded={expanded} onClick={()=>setExpanded(v=>!v)} className="min-h-[44px] min-w-0 flex-1 text-left"><span className="block truncate text-sm font-medium">{label||path.split(/[\\/]/).filter(Boolean).pop()||path}</span><span className="block truncate text-xs text-[var(--dim)]" dir="rtl">{path}</span></button><button type="button" aria-label={`复制路径 ${path}`} className="min-h-[44px] shrink-0 px-2 text-sm" onClick={async()=>{try{await navigator.clipboard.writeText(path);setFeedback("已复制")}catch{setFeedback("复制失败，请手动选择完整路径");setExpanded(true)}}}><Icon d={ICON.copy} size={15}/> 复制</button></div>{expanded&&<p className="break-all select-text text-xs font-mono">{path}</p>}{feedback&&<p role="status" className="text-xs text-[var(--dim)]">{feedback}</p>}</div>;
}

function ArchLogPanel() {
  const [filter, setFilter] = useState<string>("全部");
  const [query, setQuery] = useState("");
  const [openIdx, setOpenIdx] = useState<number | null>(null);
  const q = query.trim().toLowerCase();
  const filters = ["全部", "版本更新", "架构归档", "制度变更", "产物登记"];
  const shown = ARCH_LOG_ENTRIES.filter(
    (e) =>
      (filter === "全部" || e.type === filter) &&
      (!q ||
        `${e.date} ${e.type} ${e.title} ${e.replaces} ${e.owner}`
          .toLowerCase()
          .includes(q)),
  );
  const namedHits = q
    ? INDEX_NAMED.filter((n) =>
        `${n.name} ${n.path} ${n.zone}`.toLowerCase().includes(q),
      )
    : [];
  const zoneHits = q
    ? INDEX_ZONES.filter((z) =>
        `${z.name} ${z.path}`.toLowerCase().includes(q),
      )
    : [];
  const kindHits = q
    ? INDEX_KINDS.filter((k) => k.name.toLowerCase().includes(q))
    : [];
  const total = INDEX_ZONES.reduce((a,z)=>a+z.count,0);
  const currentQ=useQuery({queryKey:["work-file","agents/shared/CURRENT.md"],queryFn:()=>api.readWorkFile({path:"agents/shared/CURRENT.md"})});
  const indexQ=useQuery({queryKey:["work-file","agents/index.json"],queryFn:()=>api.readWorkFile({path:"agents/index.json"})});
  const indexCount=(()=>{try{if(indexQ.data?.truncated||indexQ.data?.error)return null;const x=JSON.parse(indexQ.data?.text||"");return Array.isArray(x)?x.length:Array.isArray(x.entries)?x.entries.length:null;}catch{return null;}})();
  return (
    <div className="space-y-7">
      {/* 现行版本卡 */}
      <section aria-label="现行版本" className="grp px-5 py-5">
        <p className="text-[13px] font-medium text-[var(--dim)]">
          当前工程情况
        </p>
        <p className="mt-1 text-[28px] font-bold leading-9 tracking-tight text-[var(--text)]">
          {currentQ.isPending?"读取中…":currentQ.data?.text&&!currentQ.data.error?"已读取":"暂无内容"}
        </p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          历史登记不等于当前部署版本。
        </p>
        {currentQ.data?.text&&!currentQ.data.error&&<ApprovedDetail title="查看原文"><pre className="whitespace-pre-wrap break-all text-sm">{currentQ.data.text}</pre>{currentQ.data.truncated&&<p>内容已截断</p>}</ApprovedDetail>}
        <details className="mt-2">
          <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-semibold text-[var(--accent)]">派活前先读的三份文件（路径在里面）</summary>
        <ol className="mt-1 space-y-2.5">
          {[
            ["1", "共同守则", "work/agents/shared/COMMON-RULES.md"],
            ["2", "当前情况", "work/agents/shared/CURRENT.md"],
            ["3", "自己单独工作区 AGENTS.md → 任务书（在总索引按编号/关键词查）", ""],
          ].map(([n, label, path]) => (
            <li key={n} className="flex items-start gap-3">
              <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-[var(--accent)] text-[13px] font-semibold text-[var(--on-accent)]">
                {n}
              </span>
              <span className="min-w-0 flex-1 pt-0.5">
                <span className="block text-[15px] font-medium leading-6 text-[var(--text)]">
                  {label}
                </span>
                {path && (
                  <span className="block break-all font-mono text-[12px] leading-5 text-[var(--dim)]">
                    {path}
                  </span>
                )}
              </span>
            </li>
          ))}
        </ol>
        </details>
      </section>

      {/* 总索引卡：默认折叠，路径与口径说明在里面，日志时间线回首屏 */}
      <details aria-label="总索引" className="grp px-5 py-2">
        <summary className="flex min-h-[48px] cursor-pointer items-center text-[16px] font-semibold text-[var(--text)]">总索引 · {indexCount===null?"当前数量未知":`${indexCount} 条（本次读取）`}</summary>
        <div className="pb-4 pt-1">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h3 className="text-[20px] font-bold leading-7 text-[var(--text)]">
            总索引
          </h3>
          <p className="text-[15px] text-[var(--dim)]">
            历史登记 <span className="font-semibold text-[var(--text)]">{total}</span> 条 · 非实时统计
          </p>
        </div>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          取东西先查索引，不用各区翻目录。人读 INDEX.md，机器读
          历史归档。
        </p>
        <div className="mt-2">
          <FreshLine iso="2026-12-14T11:42:00+00:00" label="历史索引生成时间" />
        </div>
        <div className="mt-4 space-y-3">
          {INDEX_ZONES.map((z) => (
            <div key={z.path}>
              <div className="flex items-baseline justify-between gap-3">
                <span className="text-[15px] font-medium text-[var(--text)]">
                  {z.name}
                </span>
                <span className="shrink-0 text-[14px] tabular-nums text-[var(--dim)]">
                  {z.count} 件
                </span>
              </div>
              <div
                aria-hidden="true"
                className="mt-1.5 h-2 overflow-hidden rounded-full bg-[var(--surface-alt)]"
              >
                <div
                  className="bar-fill h-full rounded-full bg-[var(--accent)]"
                  style={{ width: `${Math.max(1.5, (z.count / total) * 100)}%` }}
                />
              </div>
              <p className="mt-1 break-all font-mono text-[12px] leading-5 text-[var(--faint)]">
                {z.path}
              </p>
            </div>
          ))}
        </div>
        <div className="mt-5 flex flex-wrap gap-2" aria-label="类型分布">
          {INDEX_KINDS.map((k) => (
            <span
              key={k.name}
              className="rounded-full bg-[var(--surface-alt)] px-3 py-1.5 text-[13px] font-medium text-[var(--text)]"
            >
              {k.name}{" "}
              <span className="tabular-nums text-[var(--dim)]">{k.count}</span>
            </span>
          ))}
        </div>
        <div className="mt-5 space-y-2">
          <CopyPathRow path="work/agents/INDEX.md" label="总索引 · 人读" />
          <CopyPathRow
            path="work/agents/index.json"
            label="总索引 · 机器读"
          />
          <CopyPathRow
            path="work/agents/build-index.py"
            label="索引生成器 · 重跑更新"
          />
        </div>
        <p className="mt-4 text-[13px] leading-5 text-[var(--dim)]">
          页面只显汇总。
          关键词。
        </p>
        </div>
      </details>

      {/* 搜索 + 筛选 */}
      <section aria-label="日志时间线">
        <h3 className="sec-title px-1">历史日志时间线</h3><p className="wx3-meta">历史登记</p>
        <p className="px-1 pt-1 text-[14px] leading-6 text-[var(--dim)]">
          版本更新、架构归档、制度变更倒序记在这里，旧东西替代了什么写清楚。
        </p>
        <div className="mt-4 flex min-h-[56px] items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--surface)] py-1.5 pl-5 pr-2 shadow-[0_4px_20px_rgba(0,0,0,0.05)]">
          <span className="shrink-0 text-[var(--text)]">
            <Icon d={ICON.search} size={20} />
          </span>
          <input
            type="text"
            inputMode="search"
            aria-label="搜索日志和索引条目名"
            placeholder="搜索日志 / 索引条目名"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="ph-center min-w-0 flex-1 bg-transparent text-[16px] text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
          {query && (
            <button
              type="button"
              aria-label="清空搜索"
              onClick={() => setQuery("")}
              className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--surface-alt)]"
            >
              <Icon d={ICON.x} size={18} />
            </button>
          )}
        </div>
        <div
          className="chips-scroll -mx-1 mt-3 flex gap-2 overflow-x-auto px-1 pb-1"
          role="group"
          aria-label="按类型筛选日志"
        >
          {filters.map((f) => {
            const count =
              f === "全部"
                ? ARCH_LOG_ENTRIES.length
                : ARCH_LOG_ENTRIES.filter((e) => e.type === f).length;
            const active = filter === f;
            return (
              <button
                key={f}
                type="button"
                aria-pressed={active}
                aria-label={`只看${f}`}
                onClick={() => setFilter(f)}
                className={`min-h-[48px] shrink-0 rounded-full px-4 text-[15px] font-medium ${
                  active
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--text)] hover:bg-[var(--hover)]"
                }`}
              >
                {f} <span className="tabular-nums opacity-70">{count}</span>
              </button>
            );
          })}
        </div>

        {q && (namedHits.length > 0 || zoneHits.length > 0 || kindHits.length > 0) && (
          <div className="grp grp-divide mt-4" aria-label="索引里对上的条目">
            <p className="px-5 pb-1 pt-4 text-[13px] font-medium text-[var(--dim)]">
              索引里对上
            </p>
            {namedHits.map((n) => (
              <div key={n.path} className="px-3 py-2">
                <CopyPathRow path={n.path} label={`${n.name} · ${n.zone}`} />
              </div>
            ))}
            {zoneHits.map((z) => (
              <div
                key={z.path}
                className="flex min-h-[52px] items-center justify-between gap-3 px-5 py-2"
              >
                <span className="text-[15px] text-[var(--text)]">{z.name}</span>
                <span className="shrink-0 text-[14px] tabular-nums text-[var(--dim)]">
                  {z.count} 件
                </span>
              </div>
            ))}
            {kindHits.map((k) => (
              <div
                key={k.name}
                className="flex min-h-[52px] items-center justify-between gap-3 px-5 py-2"
              >
                <span className="text-[15px] text-[var(--text)]">
                  类型 · {k.name}
                </span>
                <span className="shrink-0 text-[14px] tabular-nums text-[var(--dim)]">
                  {k.count} 条
                </span>
              </div>
            ))}
          </div>
        )}

        {shown.length === 0 ? (
          <p className="py-14 text-center text-[15px] leading-6 text-[var(--dim)]">
            {filter === "产物登记" && !q
              ? "还没有产物登记的日志条目。产物区在总索引里登记了 1 件。"
              : "没有对上的日志，换个词或换个类型试试。"}
          </p>
        ) : (
          <div className="grp grp-divide mt-4">
            {shown.map((e) => {
              const idx = ARCH_LOG_ENTRIES.indexOf(e);
              const open = openIdx === idx;
              const color = ARCH_LOG_TYPE_COLOR[e.type] ?? "#111111";
              return (
                <div key={`${e.date}-${e.title}`}>
                  <button
                    type="button"
                    aria-expanded={open}
                    aria-label={`${e.date} ${e.type} ${e.title}`}
                    onClick={() => setOpenIdx(open ? null : idx)}
                    className="flex w-full items-start gap-3 px-5 py-4 text-left hover:bg-[var(--surface-alt)]"
                  >
                    <span className="min-w-0 flex-1">
                      <span className="flex flex-wrap items-center gap-2">
                        <span className="text-[13px] tabular-nums text-[var(--dim)]">
                          {e.date}
                        </span>
                        <span
                          className="rounded-full px-2 py-0.5 text-[12px] font-semibold"
                          style={{
                            color,
                            background: `color-mix(in srgb, ${color} 12%, transparent)`,
                          }}
                        >
                          {e.type}
                        </span>
                      </span>
                      <span className="mt-1.5 block text-[16px] font-medium leading-6 text-[var(--text)]">
                        {e.title}
                      </span>
                      <span className="mt-0.5 block text-[14px] leading-6 text-[var(--dim)]">
                        替代：{e.replaces}
                      </span>
                    </span>
                    <span
                      aria-hidden="true"
                      className={`chevron mt-1 shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}
                    >
                      <Icon d={ICON.chevDown} size={18} />
                    </span>
                  </button>
                  <div className={`obs-collapse ${open ? "open" : ""}`}>
                    <div>
                      <div className="space-y-2 px-5 pb-5">
                        <p className="text-[14px] leading-6 text-[var(--dim)]">
                          负责人：{e.owner} · 替代了「{e.replaces}
                          」，旧的按这条归档，不再当现行用。
                        </p>
                        <CopyPathRow
                          path="work/agents/shared/arch-log.json"
                          label="日志本体 · 机器读"
                        />
                        <CopyPathRow
                          path="work/agents/shared/ARCH-LOG.md"
                          label="日志本体 · 人读"
                        />
                      </div>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
        <p className="px-1 pt-4 text-[13px] leading-5 text-[var(--dim)]">
          日志更新到 2026-12-14。版本再更新时先改当前情况，旧内容移进这本日志。
        </p>
      </section>
    </div>
  );
}

// ---------- 数据诚实层 + 主动提醒 + 记忆/技能/评测（2026-12-14 基础设施升级落地） ----------
// 十三项目拆解里落到控制台的：hermes 主动提醒、edict 晨报式一句话、
// graphiti 双时态记忆（新说法替代旧说法）、hindsight 出处、anthropics
// skills + hermes curator 生命周期、litellm 路由回退、promptfoo 评测、
// langgraph 状态机依赖分层、n8n 汇合、browser-use 步骤卡。真数据才显，
// 没接上的明标，不编。

// 每张数据卡带数据时间+年龄；超过 30 分钟降灰标可能过期。
function FreshLine({ iso, label }: { iso: string; label: string }) {
  const now = useNow(60000);
  const ms = parseTime(iso);
  if (ms === null)
    return (
      <p className="text-[13px] leading-5 text-[var(--faint)]">
        {label}：还没读到，时间未知
      </p>
    );
  const age = now - ms;
  const stale = age > 30 * 60 * 1000;
  return (
    <p
      className={`text-[13px] leading-5 tabular-nums ${stale ? "text-[var(--faint)]" : "text-[var(--dim)]"}`}
      role="status"
    >
      {label}：{clockText(iso)} · {ageText(age)}
      {stale ? " · 已过期，下面的数可能不准" : ""}
    </p>
  );
}

// 额度剩余 <40% 的窗 = 告警，进主动卡和待我定。
function quotaAlertWindows(snap: Snapshot) {
  return quotaWindows(snap.quota).filter(
    (w) => w.remainPct !== null && w.remainPct < 40,
  );
}

type ProactiveItem = {
  key: string;
  label: string;
  detail: string;
  run: () => void;
};

function ProactiveCard({
  snap,
  now,
  decidedHidden,
  onGoDecision,
  onGoTasks,
  onGoPanel,
  onQuickAsk,
  standalone = false,
}: {
  snap: Snapshot;
  now: number;
  decidedHidden: ReadonlySet<string>;
  onGoDecision: () => void;
  onGoTasks: () => void;
  onGoPanel: (panel: Panel) => void;
  onQuickAsk: (text: string) => void;
  standalone?: boolean;
}) {
  const [open, setOpen] = useState(false); const [category,setCategory]=useState("all");
  const { decided } = useDecisionsCtx();
  const gates = openGates(snap.tasks, decidedHidden);
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  const stuck = snap.tasks.filter((t) => taskGroup(t, now) === "stuck");
  const alerts = quotaAlertWindows(snap).filter(
    (w) => !quotaWindowDecided(w, decided, now),
  );
  const infra = snap.infra;
  const items: ProactiveItem[] = [
    ...infra.todos
      .filter(
        (t) =>
          t.dispatchTo === "等拍板" &&
          !decidedHidden.has(infraDecisionKey(t.title)),
      )
      .map((t) => ({
        key: `infra-decide-${t.title}`,
        label: `等你定：${t.title}`,
        detail: "点开去待我定选。",
        run: onGoDecision,
      })),
    ...(infra.freeCount > 0
      ? [
          {
            key: "infra-free",
            label: `免费可派 ${infra.freeCount} 件`,
            detail: `${infra.todos.filter((t) => t.free).map((t) => t.title).join("；")}。${infra.freeNote}。`,
            run: onGoTasks,
          },
        ]
      : []),
    ...(gates.length > 0
      ? [
          {
            key: "gates",
            label: `${gates.length} 件等你定`,
            detail: gates.map((t) => plainTaskTitle(t)).join("；"),
            run: onGoDecision,
          },
        ]
      : []),
    ...(stuck.length > 0
      ? [
          {
            key: "stuck",
            label: `${stuck.length} 件可能卡住`,
            detail: stuck
              .map(
                (t) =>
                  `${plainTaskTitle(t)}（${activityText(t, now)}）`,
              )
              .join("；"),
            run: onGoTasks,
          },
        ]
      : []),
    ...alerts.map((w) => ({
      key: `quota-${w.key}`,
      label: `额度告警：${w.providerLabel} ${w.windowLabel}只剩 ${w.remainPct}%`,
      detail: "剩不到四成，去待我定选怎么省，或看费用页明细。",
      run: onGoDecision,
    })),
    ...infra.reminder.quotaAlerts
      .filter((a) => a.includes("未连接"))
      .map((a) => ({
        key: `infra-quota-${a}`,
        label: `额度未连接：${a.replace(" 额度未连接", "")}`,
        detail: "未连接。",
        run: () => onGoPanel("budget"),
      })),
    ...snap.opportunities.slice(0, 3).map((o, i) => ({
      key: `opp-${i}`,
      label: `机会：${cleanRecordText(o)}`,
      detail: "点开让总指挥展开说值不值得做。",
      run: () => onQuickAsk(`这个机会展开说说，值不值得做：${o}`),
    })),
  ];
  const groupOf=(item:ProactiveItem)=>item.key.startsWith("opp-")||item.key==="infra-free"?"opportunity":item.key==="stuck"?"error":item.key.includes("quota-")?"resource":"decision";
  const uniqueItems=items.filter((x,i)=>items.findIndex(y=>y.key===x.key)===i);
  const shownItems=uniqueItems.filter(x=>category==="all"||groupOf(x)===category);
  const dataMs =
    parseTime(infra.generatedAt) ?? parseTime(snap.heartbeat) ?? parseTime(snap.updated);
  const dataAge = dataMs !== null ? now - dataMs : null;
  const expired = dataAge !== null && dataAge > 30 * 60 * 1000;
  const headline =
    [
      ...(waiting > 0 ? [`${waiting} 件等你定`] : []),
      ...(stuck.length > 0 ? [`${stuck.length} 件可能卡住`] : []),
    ].join(" · ") ||
    (items.length === 0 ? "现在没有要你操心的事" : "点开看今天要盯的事");
  return (
    <section
      aria-label="主动提醒"
      className="notice-card"
    >
      {standalone ? <div className="px-1 py-2 text-[15px] font-semibold text-[var(--text)]">{headline}{expired && dataAge !== null && <p className="text-sm font-normal text-[var(--dim)]">数据 {ageText(dataAge)}，可能不准</p>}</div> : <button
        type="button"
        aria-expanded={open}
        aria-label={open ? "收起主动提醒" : `主动提醒：${headline}，点开逐条看`}
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-[56px] w-full items-center gap-2.5 py-2 text-left"
      >
        <span
          aria-hidden="true"
          className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-[var(--surface-alt)] text-[var(--text)]"
        >
          <Icon d={ICON.bell} size={18} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="notice-headline text-[15px] font-semibold leading-6 text-[var(--text)]">
            {headline}
          </span>
          {expired && dataAge !== null && (
            <span className="ml-2 text-[13px] leading-5 tabular-nums text-[var(--amber)]">
              {`数据 ${ageText(dataAge)}，可能不准`}
            </span>
          )}
        </span>
        <span
          aria-hidden="true"
          className={`chevron shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}
        >
          <Icon d={ICON.chevDown} size={18} />
        </span>
      </button>}
      {(open || standalone) && (
        <div className="obs-item space-y-2 border-t border-[var(--border)] pb-4 pt-3">
          <ApprovedTabs label="主动提醒分类" value={category} onChange={setCategory} items={[{id:"all",label:`全部 ${uniqueItems.length}`},...[["decision","决策"],["error","异常"],["resource","资源"],["opportunity","机会"]].map(([id,label])=>({id,label:`${label} ${uniqueItems.filter(x=>groupOf(x)===id).length}`}))]}/>
          {shownItems.length === 0 ? (
            <p className="text-[15px] leading-6 text-[var(--dim)]">
              本分类暂无提醒。
            </p>
          ) : (
            shownItems.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-label={`${item.label}，点开处理`}
                onClick={item.run}
                className="block min-h-[56px] w-full border-b border-[var(--border)] px-3 py-3 text-left hover:bg-[var(--hover)]"
              >
                <span className="block text-[15px] font-semibold leading-6 text-[var(--text)]">
                  {item.label}
                </span>
                {standalone && <span className="mt-1 block text-sm text-[var(--dim)]">{item.detail}</span>}
              </button>
            ))
          )}
        </div>
      )}
    </section>
  );
}

// 待我定里的额度告警卡：剩不到四成，给可点选项。选择服务端落盘
// （key = quota:provider-窗口），选完卡消失；窗口重置后若还告警
// 可以再出现（quotaDecisionActive）。
function QuotaAlertCards({ snap }: { snap: Snapshot }) {
  const { decided, justDecided } = useDecisionsCtx();
  const now = useNow(30000);
  const alerts = quotaAlertWindows(snap);
  const visible = alerts.filter(
    (w) =>
      justDecided[quotaDecisionKey(w)] || !quotaWindowDecided(w, decided, now),
  );
  if (visible.length === 0) return null;
  const remaining = visible.filter(
    (w) => !quotaWindowDecided(w, decided, now),
  ).length;
  return (
    <section aria-label="额度告警" className="space-y-3">
      <h2 className="px-1 sec-title">
        额度告警{remaining > 0 ? `（${remaining}）` : ""}
      </h2>
      {visible.map((w) => (
        <QuotaAlertItem key={w.key} w={w} />
      ))}
      <FreshLine iso={snap.quota.fetchedAt} label="额度抓取时间" />
    </section>
  );
}

function QuotaAlertItem({
  w,
}: {
  w: ReturnType<typeof quotaAlertWindows>[number];
}) {
  const { justDecided, decide, undo } = useDecisionsCtx();
  const key = quotaDecisionKey(w);
  const [picked, setPicked] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const chosen = justDecided[key] ?? "";
  const options = [
    "省着用：杂活先派免费模型",
    "照常派，我心里有数",
    "先停这条线，等额度重置",
  ];
  const send = async () => {
    if (!picked || sending || chosen) return;
    setSending(true);
    setError("");
    try {
      await decide({
        key,
        title: `${w.providerLabel} ${w.windowLabel}额度`,
        option: picked,
        messageText: `额度决定：${w.providerLabel} ${w.windowLabel}只剩 ${w.remainPct}%，${picked}。按这个调度。`,
      });
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。卡还在，再点一次。`,
      );
    } finally {
      setSending(false);
    }
  };
  return (
    <div className="grp px-5 py-4">
      <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
        {w.providerLabel} {w.windowLabel}只剩 {w.remainPct}%
      </p>
      <div role="img" aria-label={`剩余额度 ${w.remainPct}%`} style={{height:10,background:"var(--surface-alt)",borderRadius:6,overflow:"hidden",marginTop:10}}><div style={{height:"100%",width:`${Math.max(0,Math.min(100,w.remainPct??0))}%`,background:"var(--amber)",transition:"width .2s"}}/></div>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
        {w.detail}。剩不到四成，你定怎么用：
      </p>
      {chosen ? (
        <DecidedRow
          option={chosen}
          onUndo={() =>
            undo({
              key,
              altKeys: [quotaAltKey(w.providerLabel, w.windowLabel)],
              title: `${w.providerLabel} ${w.windowLabel}额度`,
              option: chosen,
              messageText: `额度决定作废：${w.providerLabel} ${w.windowLabel}刚才点的「${chosen}」作废，我撤销了，等我重新定。`,
            })
          }
        />
      ) : (
        <>
          <div className="mt-3 space-y-2" role="group" aria-label={`${w.providerLabel}额度怎么用`}>
            {options.map(o=><label key={o} className="flex min-h-[44px] items-center gap-3 border-b border-[var(--border)] text-sm"><input type="radio" name={key} checked={picked===o} disabled={sending} onChange={()=>setPicked(o)}/>{o}</label>)}
          </div>
          <button
            type="button"
            disabled={!picked || sending}
            aria-label={`把额度决定发给总指挥：${w.providerLabel}`}
            onClick={() => void send()}
            className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)] disabled:opacity-40"
          >
            {sending ? "保存中…" : picked ? "就这么定，发给总指挥" : "先选一个"}
          </button>
        </>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </div>
  );
}

// 索引条数对不上提醒（日志标题 519 / 实际 528），进待我定。选择同样
// 服务端落盘，选完消失不复活。
function IndexReminderCard() {
  const { hidden, justDecided, decide, undo } = useDecisionsCtx();
  const chosen=justDecided[INDEX_DECISION_KEY]??"";
  return <section aria-label="索引条数提醒" className="grp px-4 py-3"><h3 className="font-semibold">索引核对</h3><p className="wx3-meta">暂无核对结果。</p><DetailLine label="当前记录数量" value="未知"/><DetailLine label="实际索引数量" value="未知"/><p className="wx3-meta">历史登记及其决定继续保留在日志中。</p>{chosen&&<DecidedRow option={chosen} onUndo={()=>undo({key:INDEX_DECISION_KEY,title:"索引条数提醒",option:chosen,messageText:`历史索引提醒决定撤销：${chosen}`})}/>}<CopyPathRow path="work/agents/index.json" label="索引原始文件"/></section>;

}

// 派活路由一行：派给谁 + 建议回退链 + 被规矩滤掉的（litellm 式）。
function RouteLine({ snap, t }: { snap: Snapshot; t: Task }) {
  const { displayName } = usePrefsCtx();
  const agent = snap.agents.find((a) => a.legion === t.owner);
  const who = t.owner ? displayName(t.owner) : "还没定负责人";
  const model = agent ? shortModel(agent.model) : "";
  return (
    <div className="rounded-2xl bg-[var(--surface-alt)] px-4 py-3">
      <p className="text-[14px] leading-6 text-[var(--text)]">
        派给谁：<span className="font-semibold">{who}</span>
        {model && model !== "模型未记录" ? ` · ${model}` : ""}
      </p>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        建议回退链（按规矩算，不是已经派了）：免费模型小弟 → 订阅快档 →
        最强模型定架构。被滤掉的模型与平台按接入方自设的价格上限、预算比例和平台规矩算，页面不写死数字。
      </p>
    </div>
  );
}

// 浏览器任务卡（browser-use 式一步一行）：事件源未连接，明标不编步骤；
// 撞验证的两个选项可以直接发给总指挥。
// Authorized component #39: shared browser-event replay, read-only and evidence-bound.
function BrowserExecutionReplay({ events }: { events: Snapshot["browserEvents"] }) {
  type Event = Snapshot["browserEvents"][number];
  const groups = useMemo(() => {
    const map = new Map<string, Event[]>();
    for (const e of events ?? []) {
      if (e.source === "comms-mention") continue;
      const key = String(e.taskId || "未归属任务");
      const list = map.get(key) ?? []; list.push(e); map.set(key, list);
    }
    // Preserve source order when timestamps are unavailable; never manufacture missing steps.
    return [...map.entries()].map(([id,list]) => ({id, list: list.every(e => e.ts && Number.isFinite(Date.parse(e.ts))) ? [...list].sort((a,b)=>Date.parse(a.ts)-Date.parse(b.ts)) : list}));
  }, [events]);
  const [task,setTask] = useState("");
  const [selected,setSelected] = useState<string|null>(null);
  const [playing,setPlaying] = useState(false);
  const [speed,setSpeed] = useState(1);
  const [failedImage,setFailedImage] = useState("");
  const group = groups.find(g=>g.id===task) ?? groups[0];
  const list = group?.list ?? [];
  const keyOf = (e:Event,i:number) => String(e.id || `${e.ts}-${e.step}-${i}`);
  const found = selected===null ? -1 : list.findIndex((e,i)=>keyOf(e,i)===selected);
  const pos = found>=0 ? found : Math.max(0,list.length-1);
  const current = list[pos];
  
  const word = (s:string) => ({running:"执行中",done:"本步完成",timeout:"超时",waiting_user:"等待接管",failed:"失败",idle_unknown:"闲置 · 结果未知"} as Record<string,string>)[s] ?? (s || "状态未知");
  const tone = (s:string) => s==="failed"||s==="timeout"||s==="waiting_user" ? "var(--red)" : s==="done" ? "var(--green)" : "var(--dim)";
  const time = (s:string) => { const n=Date.parse(s);return Number.isFinite(n)?new Date(n).toLocaleString("zh-CN",{hour12:false,year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",second:"2-digit"}):s||"时间未记录"; };
  const jump = (n:number) => {setPlaying(false); if(list[n])setSelected(keyOf(list[n],n));};
  useEffect(()=>{
    if(!playing || pos>=list.length-1){if(playing)setPlaying(false);return;}
    const timer=window.setTimeout(()=>{if(document.visibilityState!=="visible"){setPlaying(false);return;}const n=pos+1;setSelected(keyOf(list[n],n));if(n===list.length-1)setPlaying(false);},1000/speed);
    return ()=>window.clearTimeout(timer);
  },[playing,pos,list,speed]);
  useEffect(()=>{const stop=()=>{if(document.visibilityState!=="visible")setPlaying(false);};document.addEventListener("visibilitychange",stop);return()=>document.removeEventListener("visibilitychange",stop);},[]);
  // Only display supplied raster data or an explicit same-origin HTTP(S) image URL.
  // Local paths / arbitrary external URLs are evidence references, not fetchable screenshots.
  const raw = typeof current?.screenshot === "string" ? current.screenshot.trim() : "";
  let imageSrc = "";
  if (/^data:image\/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+$/i.test(raw)) imageSrc=raw;
  else if (/^https?:\/\//i.test(raw)) {try{const u=new URL(raw);if(u.origin===window.location.origin && !u.username && !u.password && /\.(png|jpe?g|webp|gif)$/i.test(u.pathname))imageSrc=u.href;}catch{/* unsupported reference */}}
  if(!current) return <div aria-label="浏览器执行轨迹"><p className="text-[14px] leading-6 text-[var(--dim)]">暂无浏览器步骤记录。</p></div>;
  const flagged = list.filter(e=>["failed","timeout","waiting_user"].includes(e.state)).length;
  return <div aria-label="浏览器执行轨迹" className="space-y-3 min-w-0">
    <div className="flex flex-wrap items-center gap-2 text-[13px] text-[var(--dim)]"><span>"回放"</span><span className="ml-auto tabular-nums">{groups.length} 个任务 · {list.length} 步</span></div>
    {groups.length>1 && <select aria-label="选择回放任务" value={group.id} onChange={e=>{setTask(e.target.value);setSelected(null);setPlaying(false);}} className="min-h-[44px] w-full min-w-0 rounded-xl bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">{groups.map(g=><option key={g.id} value={g.id}>{g.list[g.list.length-1]?.title||g.id} · {g.list.length}步</option>)}</select>}
    <div className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)]">
      <div className="flex items-center gap-2 border-b border-[var(--border)] px-3 py-2"><span aria-hidden="true" className="text-[var(--dim)]">◎</span><span className="min-w-0 flex-1 break-all text-[12px] text-[var(--dim)]">{current.url||"地址未记录"}</span><span className="shrink-0 text-[11px]" style={{color:tone(current.state)}}>{word(current.state)}</span></div>
      {imageSrc && failedImage!==imageSrc ? <img key={imageSrc} src={imageSrc} alt={`步骤 ${pos+1} 的已记录截图`} onError={()=>setFailedImage(imageSrc)} referrerPolicy="no-referrer" className="block max-h-[320px] w-full object-contain bg-[var(--surface-alt)]"/> : <div className="flex min-h-[108px] flex-col items-center justify-center gap-1 bg-[var(--surface-alt)] px-4 py-5 text-center"><span aria-hidden="true" className="text-[24px] text-[var(--dim)]">▧</span><span className="text-[13px] text-[var(--dim)]">{!raw?"本步没有截图记录":failedImage===imageSrc&&imageSrc?"截图加载失败":"暂无截图"}</span></div>}
      <div className="space-y-1 px-3 py-3"><p className="break-words text-[15px] font-semibold text-[var(--text)]">{current.step||"步骤未记录"}</p>{current.title&&<p className="break-words text-[13px] text-[var(--dim)]">{current.title}</p>}<p className="tabular-nums text-[12px] text-[var(--dim)]">{time(current.ts)}</p>{current.note&&<p className="whitespace-pre-wrap break-words text-[13px] leading-5 text-[var(--dim)]">{current.note}</p>}{raw&&!raw.startsWith("data:")&&<p className="break-all text-[12px] text-[var(--dim)]">截图来源：{raw}</p>}</div>
    </div>
    <div className="space-y-1" aria-label="轨迹回放控制">
      <div className="flex items-center justify-between gap-2 text-[12px] text-[var(--dim)]"><span>第 {pos+1} / {list.length} 步</span><span>{flagged?`${flagged} 条异常或接管记录`:"未记录异常或接管"}</span></div>
      <input aria-label="拖动浏览器回放进度" type="range" min={0} max={Math.max(0,list.length-1)} value={pos} disabled={list.length<2} onChange={e=>jump(Number(e.target.value))} style={{accentColor:"var(--accent)",width:"100%",height:36}}/>
      <div className="flex items-center justify-between gap-1">
        <button type="button" aria-label="上一步浏览器轨迹" disabled={pos===0} onClick={()=>jump(pos-1)} className="min-h-[44px] min-w-[44px] rounded-xl bg-[var(--surface-alt)] px-2 text-[14px] disabled:opacity-40">‹ 上一步</button>
        <button type="button" aria-label={playing?"暂停轨迹回放":"播放轨迹回放"} disabled={list.length<2} onClick={()=>{if(playing){setPlaying(false);return;}if(pos===list.length-1)setSelected(keyOf(list[0],0));setPlaying(true);}} className="min-h-[44px] flex-1 rounded-xl bg-[var(--accent)] px-2 text-[14px] text-[var(--on-accent)] disabled:opacity-40">{playing?"Ⅱ 暂停":"▷ 播放"}</button>
        <button type="button" aria-label="下一步浏览器轨迹" disabled={pos>=list.length-1} onClick={()=>jump(pos+1)} className="min-h-[44px] min-w-[44px] rounded-xl bg-[var(--surface-alt)] px-2 text-[14px] disabled:opacity-40">下一步 ›</button>
        <select aria-label="回放速度" value={speed} onChange={e=>setSpeed(Number(e.target.value))} className="min-h-[44px] rounded-xl bg-[var(--surface-alt)] px-1 text-[13px]"><option value={0.5}>0.5×</option><option value={1}>1×</option><option value={2}>2×</option></select>
      </div>
      <p className="text-[11px] text-[var(--faint)]">按记录顺序回放。</p>
    </div>
    <div className="flex items-center justify-between text-[13px]"><span className="font-semibold">完整步骤</span><button type="button" className="min-h-[44px] text-[var(--accent)]" onClick={()=>{const i=list.findIndex(e=>["failed","timeout","waiting_user"].includes(e.state));if(i>=0)jump(i);}} disabled={!flagged}>定位异常</button></div>
    <div aria-label="浏览器步骤时间轴" className="max-h-[290px] overflow-y-auto overscroll-contain rounded-xl border border-[var(--border)]" style={{scrollbarWidth:"thin"}}>
      {list.map((e,i)=><button key={`${keyOf(e,i)}-${i}`} type="button" aria-current={i===pos?"step":undefined} aria-label={`查看浏览器步骤 ${i+1}`} onClick={()=>jump(i)} className="flex min-h-[54px] w-full items-start gap-2 border-b border-[var(--border)] px-3 py-2 text-left last:border-b-0" style={{background:i===pos?"var(--surface-alt)":"var(--surface)"}}><span className="mt-1 grid h-6 w-6 shrink-0 place-items-center rounded-full text-[11px] tabular-nums" style={{background:i===pos?"var(--accent)":"var(--bg)",color:i===pos?"var(--on-accent)":"var(--dim)"}}>{i+1}</span><span className="min-w-0 flex-1"><span className="block break-words text-[13px] text-[var(--text)]">{e.step}</span><span className="block text-[11px] text-[var(--dim)]">{time(e.ts)}</span></span><span className="shrink-0 text-[11px]" style={{color:tone(e.state)}}>{word(e.state)}</span></button>)}
    </div>
  </div>;
}

function BrowserTaskCard({ snap, onAsk }: { snap: Snapshot; onAsk: (text: string) => void }) {
  const [open, setOpen] = useState(false);
  return <section aria-label="浏览器任务" className="rounded-[24px] bg-[var(--surface)] px-5 py-1">
    <HomePageRow title="浏览器任务" value={`${snap.browserEvents.length} 条步骤记录`} onClick={()=>setOpen(true)}/>
    {open && <HomeSubpage title="浏览器任务回放" onClose={()=>setOpen(false)} nested>
      <BrowserExecutionReplay events={snap.browserEvents}/>
          <p className="text-[15px] leading-6 text-[var(--dim)]">
            撞到人机验证时记住：换一个 IP 再试，机房 IP 必撞验证。
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              aria-label="浏览器任务撞验证：换 IP 重试"
              onClick={() =>
                onAsk("浏览器任务撞验证了：换一个 IP 重试，别用机房 IP 硬撞。")
              }
              className="flex min-h-[52px] flex-1 items-center justify-center whitespace-nowrap rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)]"
            >
              换 IP 重试
            </button>
            <button
              type="button"
              aria-label="浏览器任务：我来接管"
              onClick={() => onAsk("浏览器任务我来接管，你把页面停在验证那一步等我。")}
              className="flex min-h-[52px] flex-1 items-center justify-center whitespace-nowrap rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)]"
            >
              我来接管
            </button>
          </div>
    </HomeSubpage>}
  </section>;
}

// 任务依赖分层（langgraph 状态机 + n8n 汇合）：竖排分层，点卡只亮
// 上下游其余变淡；汇合卡写清差哪条线；拍板卡点选回写；失败回池明标。
function TaskDag({
  snap,
  now,
  chiefName,
  onChooseDecision,
  onUndoDecision,
  onWriteOwn,
  onOpenTask,
}: {
  snap: Snapshot;
  now: number;
  chiefName: string;
  onChooseDecision: (t: Task, option: string) => Promise<void>;
  onUndoDecision: (t: Task, option: string) => Promise<void>;
  onWriteOwn: (t: Task) => void;
  onOpenTask: (t: Task) => void;
}) {
  const [selected, setSelected] = useState<string>(""); const [mode,setMode]=useState("list");
  const { hidden: decidedHidden, cardHidden } = useDecisionsCtx();
  const byId = new Map<string, Task>(snap.tasks.map((t) => [t.id, t]));
  // 未做完的 + 它们直接依赖的已做完（汇合上下文），其余已做完不占屏。
  const unfinished = snap.tasks.filter((t) => t.status !== "DONE");
  const keep = new Set<string>(unfinished.map((t) => t.id));
  for (const t of unfinished)
    for (const d of t.dependsOn) if (byId.has(d)) keep.add(d);
  const nodes = snap.tasks.filter((t) => keep.has(t.id));
  const depths=new Map<string,number>(); const incoming=new Map<string,number>(); const downstream=new Map<string,string[]>();
  for(const t of nodes){const deps=Array.from(new Set<string>(t.dependsOn.filter(d=>keep.has(d))));incoming.set(t.id,deps.length);depths.set(t.id,0);for(const d of deps)downstream.set(d,[...(downstream.get(d)||[]),t.id]);}
  const ready=nodes.filter(t=>incoming.get(t.id)===0).map(t=>t.id);
  for(let i=0;i<ready.length;i++){const id=ready[i];for(const child of downstream.get(id)||[]){depths.set(child,Math.max(depths.get(child)||0,(depths.get(id)||0)+1));const left=(incoming.get(child)||0)-1;incoming.set(child,left);if(left===0)ready.push(child);}}
  const unplaced=nodes.filter(t=>(incoming.get(t.id)||0)>0);const lastDepth=Math.max(0,...ready.map(id=>depths.get(id)||0))+1;
  const layers=new Map<number,Task[]>();for(const t of nodes){const d=(incoming.get(t.id)||0)>0?lastDepth:depths.get(t.id)||0;layers.set(d,[...(layers.get(d)||[]),t]);}
  const layerIds = [...layers.keys()].sort((a, b) => a - b);
  const related = new Set<string>();
  if (selected && byId.has(selected)) {
    const walkUp = (id: string) => {
      if (related.has(id)) return;
      related.add(id);
      for (const d of byId.get(id)?.dependsOn ?? []) walkUp(d);
    };
    const walkDown = (id: string) => {
      for (const t of snap.tasks)
        if (t.dependsOn.includes(id) && !related.has(t.id)) {
          related.add(t.id);
          walkDown(t.id);
        }
    };
    walkUp(selected);
    walkDown(selected);
  }
  const sel = selected ? byId.get(selected) : undefined;
  const missingDeps = sel
    ? sel.dependsOn
        .map((d) => byId.get(d))
        .filter((d): d is Task => !!d && d.status !== "DONE")
    : [];
  if (nodes.length === 0)
    return (
      <p className="py-8 text-center text-[15px] text-[var(--dim)]">
        没有未做完的任务，依赖图是空的。
      </p>
    );
  return (
    <div className="space-y-4">
      {unplaced.length>0&&<p role="status" className="wx3-meta">{unplaced.length} 件任务处于循环依赖或其下游，层级无法确定，请核对依赖。</p>}<ApprovedTabs label="任务依赖视图" value={mode} onChange={setMode} items={[{id:"list",label:"分层列表"},{id:"graph",label:"连线图"}]}/>
      {mode==="graph"&&(()=>{const width=Math.max(300,...Array.from(layers.values()).map(a=>a.length*148+16));const height=layerIds.length*92+16;const points=new Map<string,{x:number;y:number}>();layerIds.forEach((d,row)=>(layers.get(d)||[]).forEach((t,i)=>points.set(t.id,{x:(width-((layers.get(d)||[]).length*148))/2+i*148+8,y:8+row*92})));return <div className="grp p-2"><p className="wx3-meta">点击任务高亮上下游；横向滚动查看完整依赖。箭头从前置指向后续。</p><div style={{overflow:"auto",maxHeight:"65dvh"}}><div style={{position:"relative",width,height}}><svg width={width} height={height} style={{position:"absolute",inset:0,pointerEvents:"none"}} aria-hidden="true">{nodes.flatMap(t=>t.dependsOn.filter(d=>points.has(d)).map(d=>{const a=points.get(d)!;const b=points.get(t.id)!;const bright=!selected||related.has(d)&&related.has(t.id);return <g key={d+":"+t.id} opacity={bright?1:.18}><path d={`M${a.x+66} ${a.y+54} C${a.x+66} ${a.y+72},${b.x+66} ${b.y-18},${b.x+66} ${b.y}`} stroke={bright?"var(--accent)":"var(--border)"} strokeWidth={1.6} fill="none"/><path d={`M${b.x+61} ${b.y-6} L${b.x+66} ${b.y} L${b.x+71} ${b.y-6}`} stroke="var(--accent)" fill="none"/></g>}))}</svg>{nodes.map(t=>{const p=points.get(t.id)!;return <button key={t.id} type="button" aria-pressed={selected===t.id} onClick={()=>setSelected(v=>v===t.id?"":t.id)} title={plainTaskTitle(t)} style={{position:"absolute",left:p.x,top:p.y,width:132,height:54,opacity:selected&&!related.has(t.id)?0.35:1,border:`1px solid ${selected===t.id?"var(--accent)":"var(--border)"}`,background:"var(--surface)",borderRadius:8,transition:"opacity 150ms",padding:5,textAlign:"left"}}><span className="line-clamp-2 text-xs font-medium">{plainTaskTitle(t)}</span><span className="block text-xs text-[var(--dim)]">{STATUS_LABEL[t.status]||t.status}</span></button>})}</div></div></div>})()}
      {mode==="list"&&layerIds.map((d) => (
        <section key={d} aria-label={`依赖第 ${d + 1} 层`}>
          <h3 className="px-1 pb-2 text-[14px] font-semibold text-[var(--dim)]">
            第 {d + 1} 层
            {d === 0 ? " · 不等别人" : " · 等上面汇合"}
          </h3>
          <div className="space-y-2">
            {(layers.get(d) ?? []).map((t) => {
              const stale = taskStale(t, now);
              const decided = decidedHidden.has(t.id);
              const dimmed = selected !== "" && !related.has(t.id);
              const deps = t.dependsOn
                .map((x) => byId.get(x))
                .filter((x): x is Task => !!x);
              const missing = deps.filter((x) => x.status !== "DONE");
              const word = decided
                ? "你已定，等往下派"
                : stale
                  ? `可能卡住 · ${activityText(t, now)}`
                  : t.status === "BLOCKED" && missing.length > 0
                    ? `等汇合，差 ${missing.length} 条线`
                    : t.status === "FAILED"
                      ? "没做成，已回池等重派（重试次数未记录）"
                      : STATUS_LABEL[t.status];
              return (
                <button
                  key={t.id}
                  type="button"
                  aria-pressed={selected === t.id}
                  aria-label={`依赖卡：${plainTaskTitle(t)}，${word}`}
                  onClick={() =>
                    setSelected((cur) => (cur === t.id ? "" : t.id))
                  }
                  className={`block min-h-[56px] w-full rounded-[20px] bg-[var(--surface)] px-4 py-3 text-left transition-opacity ${
                    dimmed ? "opacity-40" : ""
                  } ${selected === t.id ? "shadow-[inset_0_0_0_2px_var(--accent)]" : ""}`}
                >
                  <span className="flex items-center gap-2.5">
                    <StatusDot status={t.status} stale={stale} />
                    <span className="min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
                      {plainTaskTitle(t)}
                    </span>
                  </span>
                  <span className="mt-1 block pl-[18px] text-[13px] leading-5 text-[var(--dim)]">
                    {word}
                    {deps.length > 0
                      ? ` · 等：${deps.map((x) => plainTaskTitle(x)).join("、")}`
                      : ""}
                  </span>
                </button>
              );
            })}
          </div>
        </section>
      ))}
      {sel && (
        <div className="obs-item space-y-3">
          {missingDeps.length > 0 && sel.status !== "待拍板" && (
            <p className="grp px-5 py-4 text-[15px] leading-6 text-[var(--text)]">
              「{plainTaskTitle(sel)}」等汇合，还差{" "}
              {missingDeps.map((d) => `「${plainTaskTitle(d)}」`).join("、")}
              这{missingDeps.length}条线做完才能往下走。等汇合不算卡住。
            </p>
          )}
          {sel.status === "待拍板" && !cardHidden.has(sel.id) && (
            <DecisionOptionCard
              t={sel}
              now={now}
              chiefName={chiefName}
              onChoose={onChooseDecision}
              onUndo={onUndoDecision}
              onWriteOwn={onWriteOwn}
              onOpen={onOpenTask}
            />
          )}
          {sel.status === "待拍板" && cardHidden.has(sel.id) && (
            <p className="grp px-5 py-4 text-[15px] leading-6 text-[var(--text)]">
              你已经定过这件了，下游等总指挥往下派就会亮起来。
            </p>
          )}
          <button
            type="button"
            aria-label={`打开完整页：${plainTaskTitle(sel)}`}
            onClick={() => onOpenTask(sel)}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-semibold text-[var(--text)]"
          >
            打开完整页
          </button>
        </div>
      )}
    </div>
  );
}

// 任务树：按 dependsOn 的父子层级展开——一件任务挂在它等的前置下面，
// 每行带主人和状态，点标题打开完整页，点箭头展开/收起下面挂的。
// 一件任务等多个前置时在每个前置下面都出现，并标明等几件前置。
function TaskTree({
  snap,
  onOpenTask,
}: {
  snap: Snapshot;
  onOpenTask: (t: Task) => void;
}) {
  const now = useNow(30000);
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden } = useDecisionsCtx();
  const [openOverride, setOpenOverride] = useState<Record<string, boolean>>(
    {},
  );
  const byId = new Map<string, Task>(snap.tasks.map((t) => [t.id, t]));
  const parentsOf = (t: Task) =>
    t.dependsOn.filter((d) => byId.has(d) && d !== t.id);
  const childrenOf = new Map<string, Task[]>();
  const roots: Task[] = [];
  for (const t of snap.tasks) {
    const parents = parentsOf(t);
    if (parents.length === 0) roots.push(t);
    else
      for (const p of parents)
        childrenOf.set(p, [...(childrenOf.get(p) ?? []), t]);
  }
  const sortKids = (list: Task[]) =>
    [...list].sort((a, b) => {
      const da = a.status === "DONE" ? 1 : 0;
      const db = b.status === "DONE" ? 1 : 0;
      if (da !== db) return da - db;
      const oa = BOARD_ORDER.indexOf(a.status);
      const ob = BOARD_ORDER.indexOf(b.status);
      if (oa !== ob) return oa - ob;
      return (
        (parseTime(b.lastActivityAt) ?? 0) -
        (parseTime(a.lastActivityAt) ?? 0)
      );
    });
  // 下面一共挂了几件（去重、防环），给行尾的计数用。
  const belowCount = (id: string): number => {
    const seen = new Set<string>();
    const walk = (cur: string) => {
      for (const c of childrenOf.get(cur) ?? []) {
        if (seen.has(c.id)) continue;
        seen.add(c.id);
        walk(c.id);
      }
    };
    walk(id);
    return seen.size;
  };
  const openTasks = snap.tasks.filter((t) => t.status !== "DONE").length;
  const setAll = (value: boolean) =>
    setOpenOverride(
      Object.fromEntries(snap.tasks.map((t) => [t.id, value])),
    );
  const renderNode = (
    t: Task,
    depth: number,
    path: Set<string>,
  ): React.ReactNode => {
    const kids = sortKids(childrenOf.get(t.id) ?? []).filter(
      (c) => !path.has(c.id),
    );
    const isOpen =
      openOverride[t.id] ?? (depth < 1 && t.status !== "DONE");
    const stale = taskStale(t, now);
    const statusWord = decidedHidden.has(t.id)
      ? "你已定"
      : stale
        ? "可能卡住"
        : STATUS_LABEL[t.status];
    const parents = parentsOf(t).length;
    const below = belowCount(t.id);
    return (
      <div key={`${t.id}-${depth}-${[...path].join("/")}`}>
        <div className="flex items-start gap-1">
          {kids.length > 0 ? (
            <button
              type="button"
              aria-expanded={isOpen}
              aria-label={`${isOpen ? "收起" : "展开"}「${plainTaskTitle(t)}」下面挂的 ${kids.length} 件`}
              onClick={() =>
                setOpenOverride((prev) => ({ ...prev, [t.id]: !isOpen }))
              }
              className="grid min-h-[48px] w-9 shrink-0 place-items-center text-[var(--faint)]"
            >
              <span
                aria-hidden="true"
                className={`chevron ${isOpen ? "open" : ""}`}
              >
                ▾
              </span>
            </button>
          ) : (
            <span aria-hidden="true" className="w-9 shrink-0" />
          )}
          <button
            type="button"
            aria-label={`打开任务：${plainTaskTitle(t)}，${t.owner ? displayName(t.owner) : "还没定负责人"}，${statusWord}`}
            onClick={() => onOpenTask(t)}
            className="min-h-[48px] min-w-0 flex-1 rounded-[14px] px-2 py-1.5 text-left hover:bg-[var(--surface-alt)]"
          >
            <span className="flex items-center gap-2">
              <StatusDot status={t.status} stale={stale} />
              <span
                className={`line-clamp-2 min-w-0 flex-1 text-[15px] font-semibold leading-6 ${
                  t.status === "DONE"
                    ? "text-[var(--faint)]"
                    : "text-[var(--text)]"
                }`}
              >
                {plainTaskTitle(t)}
              </span>
              {below > 0 && (
                <span className="shrink-0 rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-[12px] font-medium tabular-nums text-[var(--dim)]">
                  下面 {below} 件
                </span>
              )}
            </span>
            <span className="one-line mt-0.5 block pl-[16px] text-[13px] leading-5 text-[var(--dim)]">
              {t.owner ? displayName(t.owner) : "统筹在派"} ·{" "}
              {statusWord}
              {t.status === "待拍板" && !decidedHidden.has(t.id) ? " · 等你点头" : " · 不用你管"}
              {parents > 1 ? ` · 等 ${parents} 件前置` : ""}
            </span>
          </button>
        </div>
        {isOpen && kids.length > 0 && (
          <div
            className={
              depth < 5
                ? "ml-[17px] border-l border-[var(--border)] pl-1.5"
                : ""
            }
          >
            {kids.map((c) =>
              renderNode(c, depth + 1, new Set([...path, t.id])),
            )}
          </div>
        )}
      </div>
    );
  };
  const topLevel = sortKids(roots.length > 0 ? roots : snap.tasks);
  return (
    <div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-1 pb-1.5">
        <h2 className="text-[17px] font-bold leading-6 text-[var(--text)]">
          任务树
          <span className="ml-1.5 text-[13px] font-normal tabular-nums text-[var(--faint)]">
            共 {snap.tasks.length} 件 · 未做完 {openTasks} 件
          </span>
        </h2>
        <span className="ml-auto flex gap-1">
          <button
            type="button"
            aria-label="展开任务树全部层级"
            onClick={() => setAll(true)}
            className="flex min-h-[48px] items-center rounded-full px-3 text-[13px] font-medium text-[var(--accent)] hover:bg-[var(--surface-alt)]"
          >
            全部展开
          </button>
          <button
            type="button"
            aria-label="收起任务树全部层级"
            onClick={() => setAll(false)}
            className="flex min-h-[48px] items-center rounded-full px-3 text-[13px] font-medium text-[var(--dim)] hover:bg-[var(--surface-alt)]"
          >
            全部收起
          </button>
        </span>
      </div>
      {snap.tasks.length === 0 ? (
        <p className="py-6 text-center text-[15px] text-[var(--dim)]">
          还没有任务，任务树是空的。
        </p>
      ) : (
        <div>{topLevel.map((t) => renderNode(t, 0, new Set()))}</div>
      )}
    </div>
  );
}

// 记忆时间线（graphiti 双时态 + hindsight 出处）：新说法在上，旧说法
// 灰字带已作废；现行说法带出处；对不上的进待我定。
function MemoryPanel() {
  const [tab,setTab]=useState("current"); const [idx,setIdx]=useState(0); const e=ARCH_LOG_ENTRIES[Math.min(idx,ARCH_LOG_ENTRIES.length-1)];
  const currentQ=useQuery({queryKey:["work-file","agents/shared/CURRENT.md"],queryFn:()=>api.readWorkFile({path:"agents/shared/CURRENT.md"})});
  const file=currentQ.data;
  return <div className="space-y-3"><ApprovedTabs label="记忆版本分类" value={tab} onChange={setTab} items={[{id:"current",label:"当前记忆"},{id:"history",label:"版本历史"}]}/>{tab==="current"?<><section aria-label="现行说法" className="grp px-4 py-3"><h3 className="text-base font-semibold">当前情况</h3><p className="wx3-meta">来源：CURRENT.md</p>{currentQ.isPending?<p>读取中…</p>:currentQ.isError||file?.error?<p role="alert">当前情况读取失败：{file?.error||"服务异常"}</p>:file?.text?<><pre style={{whiteSpace:"pre-wrap",overflowWrap:"anywhere",fontFamily:"inherit",fontSize:14}}>{file.text}</pre>{file.truncated&&<p className="wx3-meta">文件内容已截断</p>}</>:<p>未取得当前内容</p>}<CopyPathRow path="work/agents/shared/CURRENT.md" label="当前情况 · 出处"/><CopyPathRow path="work/agents/shared/COMMON-RULES.md" label="共同守则 · 出处"/></section><ApprovedDetail title="历史索引条数提醒（旧记录）"><IndexReminderCard/></ApprovedDetail></>:<section aria-label="记忆时间线" className="grp px-4 py-3 space-y-3"><p className="wx3-meta">历史变更记录</p>{e&&<><p>{e.date} · {e.type} · {e.owner}</p><input type="range" aria-label="记忆版本位置" min={0} max={Math.max(0,ARCH_LOG_ENTRIES.length-1)} value={idx} onChange={ev=>setIdx(Number(ev.target.value))} className="w-full accent-[var(--accent)]"/><p className="wx3-meta">{idx+1} / {ARCH_LOG_ENTRIES.length} · 从新到旧</p><DetailLine label="被替代的旧说法" value={e.replaces}/><DetailLine label="登记的新说法" value={e.title}/></>}<div className="grp-divide">{ARCH_LOG_ENTRIES.map((entry,i)=><button key={`${entry.date}-${i}`} type="button" aria-pressed={idx===i} onClick={()=>setIdx(i)} className="row-btn"><span className="min-w-0 flex-1 text-left">{entry.title}<span className="block wx3-meta">{entry.date} · {entry.type}</span></span><span>›</span></button>)}</div><CopyPathRow path="work/agents/shared/arch-log.json" label="时间线本体 · 机器读"/><CopyPathRow path="work/agents/shared/ARCH-LOG.md" label="时间线本体 · 人读"/></section>}</div>;

}

// 技能库（anthropics skills 格式 + hermes curator 生命周期）：25 个真实
// 技能，5 个缺说明头黄点，1 组重名红点；只归档可恢复，永不删除。
type SkillItem = {
  id: string;
  cn: string;
  line: string;
  health: "ok" | "nofm" | "dup";
};
const SKILLS: SkillItem[] = [
  { id: "agent_dispatch_integrity", cn: "派活交接把关", line: "派活前核对交接和进度", health: "nofm" },
  { id: "cangjie-skill", cn: "蒸书成技能", line: "把一本书拆成可执行的技能包", health: "ok" },
  { id: "daily-life-skills", cn: "日常生活", line: "邮件、日历、快递、账单等日常事", health: "nofm" },
  { id: "animate", cn: "做动画", line: "从零做一个动画", health: "ok" },
  { id: "animation-performance", cn: "动画性能", line: "让动画不卡帧", health: "ok" },
  { id: "animation-vocabulary", cn: "动效词汇", line: "动效说法对照表", health: "dup" },
  { id: "apple-design", cn: "苹果式设计", line: "苹果界面的设计手感", health: "ok" },
  { id: "break-ui", cn: "找界面毛病", line: "拿极端数据试界面会不会崩", health: "ok" },
  { id: "choreograph", cn: "动效编排", line: "多个动效排先后顺序", health: "ok" },
  { id: "emil-design-eng", cn: "设计工程", line: "Emil 的设计工程做法", health: "ok" },
  { id: "find-animation-opportunities", cn: "找动效机会", line: "找哪里加动效划算", health: "ok" },
  { id: "gestures", cn: "手势", line: "拖拽滑动跟手", health: "ok" },
  { id: "improve-animations", cn: "改好动画", line: "审一遍动画并改好", health: "ok" },
  { id: "mobile-native", cn: "手机原生感", line: "手机端的小修小补", health: "ok" },
  { id: "remove-animations", cn: "删动画", line: "删掉没用的动画", health: "ok" },
  { id: "review-animations", cn: "审动画", line: "按高标准审动画", health: "ok" },
  { id: "find-skills", cn: "找技能", line: "找现成技能来装", health: "ok" },
  { id: "live_change_verification", cn: "改动验证", line: "改完验证一遍", health: "nofm" },
  { id: "model_cost_routing_preflight", cn: "花钱预检", line: "派活前查钱和上限", health: "nofm" },
  { id: "motion-vocab", cn: "动效词汇（另一份）", line: "和动效词汇重名，建议留一份", health: "dup" },
  { id: "muse-active-learning", cn: "主动学习", line: "卡住时自己找办法", health: "ok" },
  { id: "product-review", cn: "产品评审", line: "当产品把应用审一遍", health: "ok" },
  { id: "main-project", cn: "主线项目", line: "主线项目的长期管理", health: "nofm" },
  { id: "serial-novel", cn: "长篇小说", line: "百万字连载写作", health: "ok" },
  { id: "shadcn-layouts", cn: "布局排版", line: "把页面布局排对", health: "ok" },
];
const SKILL_STATE_KEY = "u05-skill-state";
function SkillsPanel({ onAsk }: { onAsk: (text: string) => void }) {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("全部"); const [health,setHealth]=useState("all");
  const [draft, setDraft] = useState("");
  const [draftErr, setDraftErr] = useState("");
  const [openSkill, setOpenSkill] = useState<string | null>(null);
  const [skillPage, setSkillPage] = useState<"new" | "disk" | null>(null);
  const selectedSkill = SKILLS.find(s => s.id === openSkill);
  const [state, setState] = useState<{ pinned: string[]; archived: string[] }>(
    () => {
      try {
        const raw = localStorage.getItem(SKILL_STATE_KEY);
        const parsed = raw ? (JSON.parse(raw) as unknown) : null;
        if (parsed && typeof parsed === "object") {
          const p = parsed as { pinned?: unknown; archived?: unknown };
          return {
            pinned: Array.isArray(p.pinned)
              ? p.pinned.filter((x): x is string => typeof x === "string")
              : [],
            archived: Array.isArray(p.archived)
              ? p.archived.filter((x): x is string => typeof x === "string")
              : [],
          };
        }
      } catch {
        // storage unavailable: state holds for this session
      }
      return { pinned: [], archived: [] };
    },
  );
  const save = (next: { pinned: string[]; archived: string[] }) => {
    setState(next);
    try {
      localStorage.setItem(SKILL_STATE_KEY, JSON.stringify(next));
    } catch {
      // storage unavailable
    }
  };
  const lifeOf = (s: SkillItem): string =>
    state.archived.includes(s.id)
      ? "已归档"
      : state.pinned.includes(s.id)
        ? "已钉住"
        : s.id === "motion-vocab"
          ? "建议归档"
          : "使用未知";
  const filters = ["全部", "使用未知", "建议归档", "已钉住", "已归档"];
  const q = query.trim().toLowerCase();
  const shown = SKILLS.filter(
    (s) =>
      (filter === "全部" || lifeOf(s) === filter) && (health==="all"||s.health===health) &&
      (!q || `${s.cn} ${s.id} ${s.line}`.toLowerCase().includes(q)),
  );
  const toggleIn = (list: string[], id: string) =>
    list.includes(id) ? list.filter((x) => x !== id) : [...list, id];
  return (
    <div className="space-y-5">
      <div className="compact-section-head"><span>技能目录</span><span className="compact-meta">{SKILLS.length} 个</span></div>
      <section className="grp p-3 space-y-2" aria-label="技能健康检查"><div className="flex h-3 rounded-full overflow-hidden">{["ok","nofm","dup"].map((h,i)=><span key={h} style={{flex:SKILLS.filter(s=>s.health===h).length,background:["var(--green)","var(--amber)","var(--red)"][i]}}/>)}</div><ApprovedTabs label="技能健康筛选" value={health} onChange={setHealth} items={[{id:"all",label:"全部"},...[["ok","正常"],["nofm","缺说明头"],["dup","重名条目"]].map(([id,label])=>({id,label:`${label} ${SKILLS.filter(s=>s.health===id).length}`}))]}/></section>
      <details className="compact-detail compact-help"><summary>使用说明与检查结果</summary><p>黄点：缺说明头（5 个）；红点：重名（1 组）。归档只是收起，随时恢复，永不删除。</p></details>
      <input
        type="search"
        aria-label="找技能"
        placeholder="找技能"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        className="min-h-[52px] w-full bg-[var(--surface)] px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
      />
      <div
        className="chips-scroll -mx-1 flex gap-2 overflow-x-auto px-1 pb-1"
        role="group"
        aria-label="按生命周期筛选技能"
      >
        {filters.map((f) => (
          <button
            key={f}
            type="button"
            aria-pressed={filter === f}
            aria-label={`只看${f}的技能`}
            onClick={() => setFilter(f)}
            className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
              filter === f
                ? "bg-[var(--accent)] text-[var(--on-accent)]"
                : "bg-[var(--surface)] text-[var(--dim)]"
            }`}
          >
            {f}
          </button>
        ))}
      </div>
      {filter === "久未用" && shown.length === 0 ? (
        <p className="py-10 text-center text-[15px] leading-6 text-[var(--dim)]">
          暂无使用记录。
        </p>
      ) : shown.length === 0 ? (
        <p className="py-10 text-center text-[15px] text-[var(--dim)]">
          没有这样的技能，换个词看看。
        </p>
      ) : (
        <div className="compact-list">
          {shown.map((s) => {
            const life = lifeOf(s);
            return (
              <div key={s.id} className="compact-catalog-row">
                <button type="button" className="compact-catalog-trigger" aria-haspopup="dialog" aria-label={`查看技能 ${s.cn}`} onClick={() => setOpenSkill(s.id)}>
                  <span aria-hidden="true" className="compact-dot" style={{background: s.health === "dup" ? "var(--red)" : s.health === "nofm" ? "#d97706" : "var(--green)"}} />
                  <span className="compact-catalog-copy"><span className="compact-row-title">{s.cn}</span><span className="compact-meta">{s.line}</span></span>
                  <span className="compact-side">{life}{s.health === "nofm" ? <small>缺说明头</small> : s.health === "dup" ? <small>重名</small> : null}</span>
                  <span aria-hidden="true" className="compact-chevron">›</span>
                </button>

              </div>
            );
          })}
        </div>
      )}
                {selectedSkill && (() => { const s = selectedSkill; return <HomeSubpage title={s.cn} onClose={() => setOpenSkill(null)}><div className="grp px-4 py-4 space-y-3"><p className="text-[17px] font-semibold">{s.cn}</p><p className="text-sm text-[var(--dim)]">{lifeOf(s)} · 暂无使用记录</p><p>{s.line}</p><p className="compact-meta">{s.id}{s.health === "nofm" ? " · 缺说明头" : s.health === "dup" ? " · 和另一份重名" : ""}</p>
                  <div className="compact-actions">
                    <button type="button" aria-pressed={state.pinned.includes(s.id)} aria-label={`${state.pinned.includes(s.id) ? "取消钉住" : "钉住"}技能 ${s.cn}`} onClick={() => save({...state, pinned: toggleIn(state.pinned, s.id)})} className="compact-action">{state.pinned.includes(s.id) ? "取消钉住" : "钉住"}</button>
                    <button type="button" aria-label={`${state.archived.includes(s.id) ? "恢复" : "归档"}技能 ${s.cn}`} onClick={() => save({...state, archived: toggleIn(state.archived, s.id)})} className="compact-action">{state.archived.includes(s.id) ? "恢复" : "归档"}</button>
                  </div></div></HomeSubpage>; })()}
      <div className="grp"><HomePageRow title="新技能" onClick={() => setSkillPage("new")} /><HomePageRow title="装新技能" onClick={() => setSkillPage("disk")} /></div>
      {skillPage === "new" && <HomeSubpage title="新技能" onClose={() => setSkillPage(null)}>
      <section aria-label="新技能" className="grp px-5 py-5">
        <h3 className="text-[17px] font-semibold text-[var(--text)]">新技能</h3>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          一句话说清这个技能干什么，发给总指挥确认后存；也可以在页尾「装新技能」里直接装。
        </p>
        <input
          type="text"
          aria-label="新技能一句话"
          placeholder="比如：查账时先看余额再决定派谁"
          value={draft}
          maxLength={120}
          onChange={(e) => {
            setDraft(e.target.value);
            setDraftErr("");
          }}
          className="mt-3 min-h-[52px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        {draftErr && (
          <p role="alert" className="mt-2 text-[14px] text-[var(--red)]">
            {draftErr}
          </p>
        )}
        {draft.trim().length >= 6 && (
          <p className="mt-3 rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[14px] leading-6 text-[var(--dim)]">
            草稿校验通过：有名字位置、有用途一句话（{draft.trim()}）。存之前总指挥会补说明头。
          </p>
        )}
        <button
          type="button"
          aria-label="把新技能草稿发给总指挥确认"
          onClick={() => {
            if (draft.trim().length < 6) {
              setDraftErr("太短了，一句话说清这个技能干什么（至少 6 个字）。");
              return;
            }
            onAsk(
              `新技能草稿，我点头了你再存：${draft.trim()}。存的时候补上说明头（名字+用途），存好回我一声。`,
            );
            setDraft("");
            setSkillPage(null);
          }}
          className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)]"
        >
          我点头了，发给总指挥存
        </button>
      </section></HomeSubpage>}
      {/* 技能落盘/装新技能是低频管理，折叠到页尾，技能目录回首屏 */}
      {skillPage === "disk" && <HomeSubpage title="装新技能" onClose={() => setSkillPage(null)}><SkillDiskSection /></HomeSubpage>}
    </div>
  );
}

// 评测榜（promptfoo 式）：按真实记录算每个模型的交活/汇报，样本少明标。
function EvalPanel({ snap, bots }: { snap: Snapshot; bots: Bot[] }) {
  const [metric,setMetric]=useState("done"); const [selected,setSelected]=useState("");
  const byModel = new Map<
    string,
    { total: number; done: number; report: number; people: Set<string> }
  >();
  for (const m of snap.messages) {
    const model = shortModel(m.model);
    if (!model || model === "模型未记录") continue;
    const row = byModel.get(model) ?? {
      total: 0,
      done: 0,
      report: 0,
      people: new Set<string>(),
    };
    row.total += 1;
    if (m.kind === "done") row.done += 1;
    if (m.kind === "report") row.report += 1;
    row.people.add(m.from);
    byModel.set(model, row);
  }
  const rows = [...byModel.entries()]
    .map(([model, r]) => ({
      model,
      ...r,
      people: r.people.size,
      roster: bots.filter((b) => shortModel(b.model) === model).length,
    }))
    .sort((a, b) => b.done + b.report - (a.done + a.report) || b.total - a.total);
  const value=(r:typeof rows[number])=>metric==="done"?r.done:metric==="report"?r.report:r.total;
  const ranked=[...rows].sort((a,b)=>value(b)-value(a)); const peak=Math.max(1,...ranked.map(value)); const chosen=ranked.find(r=>r.model===selected)||ranked[0];
  return <div className="space-y-3"><section aria-label="模型评测榜" className="grp px-4 py-3"><h3 className="text-[17px] font-semibold">模型活动分析</h3><p className="wx3-meta">按 {snap.messages.length} 条记录统计</p><ApprovedTabs label="模型活动指标" value={metric} onChange={setMetric} items={[{id:"done",label:"交活"},{id:"report",label:"汇报"},{id:"total",label:"记录量"}]}/>{ranked.length?ranked.map(r=><button type="button" key={r.model} aria-pressed={chosen?.model===r.model} onClick={()=>setSelected(r.model)} style={{width:"100%",padding:"10px 0",textAlign:"left"}}><span style={{display:"flex",justifyContent:"space-between",gap:8}}><span>{r.model}</span><b>{value(r)}</b></span><span style={{display:"block",height:9,background:"var(--surface-alt)",borderRadius:4,overflow:"hidden",marginTop:5}}><span style={{display:"block",height:"100%",width:`${value(r)/peak*100}%`,background:chosen?.model===r.model?"var(--accent)":"var(--dim)",transition:"width .18s ease"}}/></span></button>):<p className="wx3-meta">没有带模型名的记录。</p>}{chosen&&<div className="border-t border-[var(--border)] pt-3"><b>{chosen.model}</b><DetailLine label="交活 / 汇报 / 记录" value={`${chosen.done} / ${chosen.report} / ${chosen.total}`}/><DetailLine label="记录中使用人数 / 名单人数" value={`${chosen.people} / ${chosen.roster}`}/><DetailLine label="质量评分" value="暂无"/>{chosen.total<5&&<p className="wx3-meta">样本较少</p>}</div>}</section><FreshLine iso={snap.updated} label="记录数据时间"/></div>;

}


// ---------- 上下文水位 / 自动压缩 / 压缩审批 ----------
// 真水位只认 context-live.json 的 contextTokens（当前上下文）和
// usedPct（窗口占比）；cumulativeTokens 是累计用量，单独小字显示，
// 永不冒充水位。context-live 读不到就明标未连接，不编数字、
// 不拿累计过线干提醒。
const fmtTokens = (n: number): string =>
  n >= 10000 ? `${(n / 10000).toFixed(1).replace(/\.0$/, "")} 万` : String(n);
type ContextSession = Snapshot["contextLive"]["sessions"][number];
type ContextApproval = Snapshot["contextLive"]["approvals"][number];
const DEFAULT_CONTEXT_POLICY_UI = {
  autoCompact: true,
  thresholdTokens: 200000,
  thresholdPct: 80,
  archiveIdleHours: 72,
};
function contextApprovalPending(a: ContextApproval): boolean {
  return (
    !a.decision &&
    !["done", "executed", "approved", "skipped", "skip", "archived", "compacted"].includes(
      a.status,
    )
  );
}
const compactTriggerLabel = (t: string): string =>
  t === "auto"
    ? "自动"
    : t === "approved" || t === "approve"
      ? "你批准"
      : t === "manual"
        ? "手动"
        : t === "chief"
          ? "统筹"
          : t || "未记录";

// 只有累计数时的一行：明说是累计用量，不是当前上下文，不画假水位条。
function WaterLine({ total }: { total: number }) {
  if (!total)
    return (
      <span className="text-[13px] text-[var(--dim)]">
        累计用量没读数，当前上下文未知
      </span>
    );
  return (
    <span className="text-[13px] tabular-nums text-[var(--dim)]">
      累计用量 {fmtTokens(total)} token（不是当前上下文）
    </span>
  );
}

// 真水位一行：上下文 token + 占比（窗口未知明标未知但给绝对值）+
// 处置状态（排队/正在压缩/已压缩前后对比/已归档/等批准）+ 累计小字。
function ContextWaterLine({
  s,
  autoCompact,
  reference = false,
}: {
  s: ContextSession;
  autoCompact: boolean;
  reference?: boolean;
}) {
  const pct = s.usedPct >= 0 ? Math.min(100, s.usedPct) : -1;
  const last = s.lastCompact;
  const actionText =
    s.action === "archived"
      ? "已归档"
      : s.action === "compacting"
        ? "正在压缩"
        : s.action === "queued" || s.action === "compact-pending"
          ? "已排队等自动压缩"
          : s.action === "compacted"
            ? last && (last.beforeTokens || last.afterTokens)
              ? `已压缩 ${fmtTokens(last.beforeTokens)} → ${fmtTokens(last.afterTokens)} token`
              : "已压缩"
            : s.action === "awaiting-approval" ||
                s.action === "awaiting_approval" ||
                s.action === "approval"
              ? "等你批准压缩（去待我定）"
              : s.overLine
                ? autoCompact
                  ? "已过提醒线，自动压缩开着，等统筹处置"
                  : "已过提醒线，自动压缩关着，去待我定批准"
                : "";
  const [showSource,setShowSource]=useState(false);
  return <span style={{display:"inline-flex",maxWidth:"100%",minWidth:0,alignItems:"center",gap:10,flexWrap:"wrap"}}>
    <span className={`cw-ring${s.overLine?" cw-over":""}`} style={{position:"relative",width:54,height:54,display:"grid",placeItems:"center",flexShrink:0,borderRadius:"50%",background:pct>=0?`conic-gradient(${s.overLine?"var(--amber)":"var(--accent)"} ${pct}%, var(--border) 0)` : "var(--border)"}} aria-label={pct>=0?`上下文占用 ${pct}%`:"上下文占比未知"}>
      <span style={{width:43,height:43,display:"grid",placeItems:"center",borderRadius:"50%",background:"var(--surface)",fontSize:12,fontWeight:600}}>{pct>=0?`${Math.round(pct)}%`:"未知"}</span>
    </span>
    <span style={{flex:"1 1 120px",minWidth:0,fontSize:13,lineHeight:1.6}}><span style={{display:"block",fontWeight:600}}>{s.contextTokens>=0?`${fmtTokens(s.contextTokens)}${s.windowTokens>0?` / ${fmtTokens(s.windowTokens)}`:""} token`:"当前上下文无读数"}</span><span style={{display:"block",color:"var(--dim)"}}>{reference?"同平台参考，非本人 · ":""}{s.contextEstimated?"占比反推估算":pct<0?"占比未知":"会话读数"}{actionText?` · ${actionText}`:""}</span><button type="button" className="cw-detail-btn" onClick={()=>setShowSource(true)} style={{fontSize:12,minHeight:36,color:"var(--accent)"}}>用量与压缩详情 ›</button></span>
    {showSource&&<BottomSheet open title="上下文用量与压缩记录" onClose={()=>setShowSource(false)}><div className="space-y-3 text-sm text-[var(--text)]"><p>当前上下文：{s.contextTokens>=0?`${fmtTokens(s.contextTokens)} token`:"无读数"}</p><p>窗口：{s.windowTokens>0?fmtTokens(s.windowTokens):"未知"} · 占比：{pct>=0?`${pct}%`:"未知"}</p><p>{reference?"同平台最近会话参考。":""}{s.contextEstimated?"占比为估算。":""}</p>{actionText&&<p>{actionText}</p>}{s.unknownReason&&<p>没读数原因：{s.unknownReason}</p>}{s.fallbackLowerBound>0&&<p>可见下限约 {fmtTokens(s.fallbackLowerBound)} token（不作占比）</p>}{last&&(last.beforeTokens>0||last.afterTokens>0)&&<p>上次压缩 {fmtTokens(last.beforeTokens)} → {fmtTokens(last.afterTokens)} token {last.at?clockText(last.at):""}</p>}{s.cumulativeTokens>0&&<p>累计用量 {fmtTokens(s.cumulativeTokens)} token</p>}{s.actionNote&&<p>{s.actionNote}</p>}</div></BottomSheet>}
  </span>;
}

// 自动压缩策略（谁在干顶部）：开关 + 提醒线 + 占比线，保存写后端
// context-policy.json 并通知统筹；写不了明标后端未同步。
function ContextPolicyCard({ snap }: { snap: Snapshot }) {
  const queryClient = useQueryClient();
  const controlQ = useQuery({
    queryKey: ["context-control"],
    queryFn: () => api.getContextControl({}),
    refetchInterval: 20000,
  });
  const hostPolicy = snap.contextLive.generatedAt
    ? snap.contextLive.policy
    : null;
  const effective =
    controlQ.data?.policy ?? hostPolicy ?? DEFAULT_CONTEXT_POLICY_UI;
  const [draft, setDraft] = useState<typeof effective | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const cur = draft ?? effective;
  const dirty =
    draft !== null && JSON.stringify(draft) !== JSON.stringify(effective);
  const save = useMutation({
    mutationFn: () =>
      api.saveContextPolicy({
        autoCompact: cur.autoCompact,
        thresholdTokens: cur.thresholdTokens,
        thresholdPct: Math.round(cur.thresholdPct),
        archiveIdleHours: Math.round(cur.archiveIdleHours) || 72,
      }),
    onSuccess: async (r) => {
      setDraft(null);
      setError("");
      setNotice(
        r.synced
          ? "已保存。"
          : `已保存，待同步。`,
      );
      await queryClient.invalidateQueries({ queryKey: ["context-control"] });
      await queryClient.invalidateQueries({ queryKey: ["live"] });
    },
    onError: (e) => {
      setNotice("");
      setError(
        `没存上：${e instanceof Error ? e.message : "服务异常"}。改动还在页面上，再点一次保存。`,
      );
    },
  });
  const savedUnsynced =
    !!controlQ.data?.policy && !controlQ.data.policySynced && !dirty;
  const statusLine = savedUnsynced
    ? `上次保存待同步。`
    : controlQ.data?.policy
      ? "已保存。过线自动处置，需要你拍板的进待我定。"
      : hostPolicy
        ? "改了点保存。"
        : "默认自动开。水位未连接。";
  return (
    <section aria-label="自动压缩策略" className="grp px-5 py-4 cw-policy">
      <div className="flex flex-wrap items-center gap-2">
        <p className="text-[17px] font-semibold text-[var(--text)]">
          自动压缩
        </p>
        <span className="text-[13px] text-[var(--dim)]">
          {cur.autoCompact ? "开着，过线自动压" : "关着，过线等你批准"}
        </span>
        <button
          type="button"
          aria-pressed={cur.autoCompact}
          aria-label={cur.autoCompact ? "关掉自动压缩" : "打开自动压缩"}
          onClick={() => setDraft({ ...cur, autoCompact: !cur.autoCompact })}
          className={`ml-auto flex min-h-[48px] items-center rounded-full px-4 text-[14px] font-semibold ${
            cur.autoCompact
              ? "bg-[var(--accent)] text-[var(--on-accent)]"
              : "bg-[var(--surface-alt)] text-[var(--dim)]"
          }`}
        >
          {cur.autoCompact ? "自动开" : "自动关"}
        </button>
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        {statusLine}
      </p>
      <div className="mt-3 space-y-2"><div className="flex items-baseline justify-between"><b className="text-[25px] tabular-nums">{Math.round(cur.thresholdPct)}%</b><span className="wx3-meta">占比阈值</span></div><div style={{height:12,background:"var(--surface-alt)",borderRadius:6,position:"relative"}}><div style={{width:`${Math.max(0,Math.min(100,cur.thresholdPct))}%`,height:"100%",background:"var(--accent)",borderRadius:6,transition:"width .15s"}}/></div><input type="range" aria-label="拖动压缩占比阈值" min={10} max={99} step={1} value={Math.max(10,Math.min(99,cur.thresholdPct))} onChange={e=>setDraft({...cur,thresholdPct:Number(e.target.value)})} className="w-full accent-[var(--accent)]"/><p className="wx3-meta">这里显示策略阈值，不是实际占用。Token 提醒线独立生效，按原有策略保存。</p></div>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="min-w-[150px] flex-1 text-[13px] text-[var(--dim)]">
          提醒线（token，{fmtTokens(cur.thresholdTokens)}）
          <input
            {...FIELDS.saveContextPolicy.thresholdTokens}
            aria-label="压缩提醒线 token 数"
            value={cur.thresholdTokens}
            onChange={(e) =>
              setDraft({
                ...cur,
                thresholdTokens: Math.max(
                  0,
                  Math.trunc(Number(e.target.value) || 0),
                ),
              })
            }
            className="mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base tabular-nums text-[var(--text)] outline-none"
          />
        </label>
        <label className="min-w-[110px] flex-1 text-[13px] text-[var(--dim)]">
          占比线（%）
          <input
            {...FIELDS.saveContextPolicy.thresholdPct}
            aria-label="压缩占比线百分比"
            value={Math.round(cur.thresholdPct)}
            onChange={(e) =>
              setDraft({
                ...cur,
                thresholdPct: Math.max(
                  0,
                  Math.trunc(Number(e.target.value) || 0),
                ),
              })
            }
            className="mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base tabular-nums text-[var(--text)] outline-none"
          />
        </label>
        <button
          type="button"
          aria-label="保存自动压缩策略"
          disabled={!dirty || save.isPending}
          onClick={() => {
            if (cur.thresholdTokens < 10000) {
              setError("提醒线至少 1 万 token，改大一点再保存。");
              return;
            }
            if (cur.thresholdPct < 10 || cur.thresholdPct > 99) {
              setError("占比线填 10 到 99 之间的数。");
              return;
            }
            save.mutate();
          }}
          className="flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
        >
          {save.isPending ? "保存中…" : "保存策略"}
        </button>
      </div>
      {notice && (
        <p role="status" className="mt-2 text-[14px] leading-6 text-[var(--text)]">
          {notice}
        </p>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </section>
  );
}

// 最近压缩记录（负责人留痕）：谁、何时、压前压后、自动还是批准。
// 数据来自 context-live log；没有就明说还没有。
function ContextLogCard({ snap }: { snap: Snapshot }) {
  const log = [...snap.contextLive.log].reverse(); const [selected,setSelected]=useState(0); const entry=log[Math.min(selected,Math.max(0,log.length-1))];
  const eventLabel = (e: (typeof log)[number]): string =>
    e.event === "archived"
      ? `已归档${e.idleHours > 0 ? `（闲置 ${Math.round(e.idleHours)} 小时）` : ""}`
      : e.event === "policy-created"
        ? "自动压缩策略已建立"
        : e.event === "compacted"
          ? "已压缩"
          : e.event === "approved"
            ? "批准压缩"
            : e.event === "skipped" || e.event === "skip"
              ? "先别做"
              : e.event === "failed"
                ? "压缩失败"
                : e.event || "";
  const titleOf = (e: (typeof log)[number]): string =>
    e.title ||
    snap.contextLive.sessions.find((x) => x.sessionId === e.sessionId)
      ?.title ||
    "";
  return (
    <section aria-label="最近压缩记录" className="grp px-5 py-4 cw-log">
      <p className="text-[17px] font-semibold text-[var(--text)]">
        最近压缩记录
      </p>
      {log.length === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          还没有压缩记录。
          {snap.contextLive.generatedAt
            ? "暂无记录。"
            : "水位未连接。"}
        </p>
      ) : (
        <><div className="space-y-3 py-3">{entry&&<><div className="text-sm text-[var(--dim)]">{eventLabel(entry)} · {entry.at?clockText(entry.at):"未知时间"}</div>{entry.event==="compacted"&&entry.beforeTokens>0&&entry.afterTokens>=0?<><div className="text-2xl font-semibold tabular-nums">{fmtTokens(entry.beforeTokens-entry.afterTokens)} token 净释放</div>{[["压缩前",entry.beforeTokens],["压缩后",entry.afterTokens]].map(([label,v])=><div key={label}><div className="flex justify-between text-sm"><span>{label}</span><span>{fmtTokens(Number(v))}</span></div><div className="h-3 rounded-full bg-[var(--surface-alt)] overflow-hidden"><div className="h-full bg-[var(--accent)]" style={{width:`${Number(v)/Math.max(entry.beforeTokens,entry.afterTokens,1)*100}%`,transition:"width 200ms"}}/></div></div>)}</>:<p className="text-sm text-[var(--dim)]">没有可核实的实际压缩前后值</p>}<input aria-label="压缩历史回放" type="range" min={0} max={Math.max(0,log.length-1)} value={Math.min(selected,log.length-1)} onChange={e=>setSelected(Number(e.target.value))} className="w-full accent-[var(--accent)]"/><div className="flex justify-between text-xs text-[var(--dim)]"><span>最新</span><span>{Math.min(selected+1,log.length)} / {log.length}</span><span>较早</span></div></>}</div><ul className="grp-divide mt-1">
          {log.map((e, i) => (
            <li
              key={`${e.at}-${e.agent}-${i}`}
              className="py-2 text-[14px] leading-6 text-[var(--dim)]"
            >
              <button type="button" className="block w-full text-left cw-log-row" onClick={()=>setSelected(i)}>{e.agent ? (
                <span className="font-semibold text-[var(--text)]">
                  {sessionAgentLabel(e.agent)}
                </span>
              ) : null}
              {titleOf(e) ? `「${titleOf(e)}」` : ""}
              {eventLabel(e) ? ` ${eventLabel(e)}` : ""}
              {e.at ? ` · ${clockText(e.at)}` : ""}
              {(e.beforeTokens > 0 || e.afterTokens > 0) && (
                <span className="tabular-nums">
                  {" "}
                  · {fmtTokens(e.beforeTokens)} → {fmtTokens(e.afterTokens)}{" "}
                  token
                </span>
              )}
              {e.trigger ? ` · ${compactTriggerLabel(e.trigger)}` : ""}
              {e.result ? ` · ${e.result}` : ""}</button>
            </li>
          ))}
        </ul></>
      )}
    </section>
  );
}

// 待我定压缩审批卡：读 context-live approvals，谁、当前多少、预计
// 压后多少写清；批准立刻写后端并通知统筹执行，先别做卡不复活。
function ContextApprovalCards({ snap }: { snap: Snapshot }) {
  const queryClient = useQueryClient();
  const [local, setLocal] = useState<
    Record<string, { decision: string; synced: boolean }>
  >({});
  const [pending,setPending]=useState<{id:string;decision:"approve"|"skip"}|null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const approvals = snap.contextLive.approvals;
  if (approvals.length === 0) return null;
  const executedOf = (a: ContextApproval) =>
    snap.contextLive.log.find(
      (e) =>
        (e.approvalId && e.approvalId === a.id) ||
        (a.sessionId && e.sessionId === a.sessionId && e.afterTokens > 0),
    );
  const decide = async (a: ContextApproval, decision: "approve" | "skip") => {
    if (busy) return;
    setBusy(`${a.id}-${decision}`);
    setError("");
    try {
      const r = await api.decideContextApproval({
        id: a.id,
        decision,
        agent: a.agent,
        sessionId: a.sessionId,
        title: a.title,
        contextTokens: a.contextTokens,
        estAfterTokens: a.estAfterTokens,
      });
      setLocal((cur) => ({
        ...cur,
        [a.id]: { decision: r.decision.decision, synced: r.decision.synced },
      }));
      await queryClient.invalidateQueries({ queryKey: ["live"] });
      await queryClient.invalidateQueries({ queryKey: ["context-control"] });
    } catch (e) {
      setError(
        `决定没存上：${e instanceof Error ? e.message : "服务异常"}。卡还在，再点一次。`,
      );
    } finally {
      setBusy("");
    }
  };
  return (
    <>
      {error && (
        <p role="alert" className="text-sm text-[var(--red)]">
          {error}
        </p>
      )}
      {approvals.map((a) => {
        const decision = local[a.id]?.decision || a.decision;
        const synced = local[a.id]?.synced ?? a.decisionSynced;
        const executed = decision === "approve" ? executedOf(a) : undefined;
        const saved = Math.max(0, a.contextTokens - a.estAfterTokens);
        return (
          <section
            key={a.id}
            aria-label={`压缩审批：${sessionAgentLabel(a.agent)}`}
            className="grp approve-card px-5 py-4"
          >
            <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
              压缩审批：{sessionAgentLabel(a.agent)}
              {a.title ? `「${a.title}」` : ""}
            </p>
            <p className="mt-1 text-[14px] leading-6 tabular-nums text-[var(--dim)]">
              当前上下文 {fmtTokens(a.contextTokens)} token
              {a.estAfterTokens > 0
                ? `，预计压后约 ${fmtTokens(a.estAfterTokens)} token${saved > 0 ? `（省 ${fmtTokens(saved)}）` : ""}`
                : ""}
              。统筹也可以直接批，你点了立刻执行。
            </p>
            {a.contextTokens>0&&a.estAfterTokens>0&&<div className="my-3 space-y-2"><div className="flex justify-between text-sm"><span>预计保留 {fmtTokens(a.estAfterTokens)}</span><span>预计释放 {fmtTokens(saved)}</span></div><div className="h-3 overflow-hidden rounded-full bg-[var(--surface-alt)]"><div className="h-full bg-[var(--accent)]" style={{width:`${Math.min(100,a.estAfterTokens/a.contextTokens*100)}%`}}/></div><p className="text-xs text-[var(--dim)]">预计值</p></div>}
            {(a.note || a.estCostUsd > 0) && (
              <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
                {a.note ? `为什么要你批：${a.note}` : ""}
                {a.estCostUsd > 0
                  ? `${a.note ? " · " : ""}预计花费约 $${a.estCostUsd.toFixed(2)}`
                  : ""}
              </p>
            )}
            {executed ? (
              <p role="status" className="mt-2 text-[14px] font-medium leading-6 text-[var(--text)]">
                已执行：{fmtTokens(executed.beforeTokens)} →{" "}
                {fmtTokens(executed.afterTokens)} token
                {executed.at ? `（${clockText(executed.at)}）` : ""}
              </p>
            ) : decision === "approve" ? (
              <p role="status" className="mt-2 text-[14px] font-medium leading-6 text-[var(--text)]">
                已批准，等统筹执行。
                {synced
                  ? "已保存。"
                  : "已保存，待同步。"}
              </p>
            ) : decision === "skip" ? (
              <p role="status" className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
                已定先别做，这张卡不会再回来。
              </p>
            ) : (
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  aria-label={`批准压缩${sessionAgentLabel(a.agent)}的会话`}
                  disabled={!!busy}
                  onClick={() => setPending({id:a.id,decision:"approve"})}
                  className="approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
                >
                  {busy === `${a.id}-approve` ? "批准中…" : "批准压缩"}
                </button>
                <button
                  type="button"
                  aria-label={`先别压缩${sessionAgentLabel(a.agent)}的会话`}
                  disabled={!!busy}
                  onClick={() => setPending({id:a.id,decision:"skip"})}
                  className="approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50"
                >
                  {busy === `${a.id}-skip` ? "保存中…" : "先别做"}
                </button>
              </div>
            )}
            <BottomSheet open={pending?.id===a.id} title="核对压缩决定" onClose={()=>setPending(null)}><div className="space-y-3 py-3"><DetailLine label="会话" value={a.title||sessionAgentLabel(a.agent)}/><DetailLine label="决定" value={pending?.decision==="approve"?"批准压缩":"先别做"}/><DetailLine label="预计压缩后" value={a.estAfterTokens>0?fmtTokens(a.estAfterTokens):"未知"}/><button disabled={!!busy||!!decision} className="approve-act min-h-[48px] w-full rounded-xl bg-[var(--accent)] text-[var(--on-accent)]" onClick={()=>{if(pending&&pending.id===a.id&&!decision){const op=pending.decision;setPending(null);void decide(a,op)}}}>确认决定</button></div></BottomSheet>
          </section>
        );
      })}
    </>
  );
}

// 队列区（谁在干页）：四类真计数 + 待核对单列 + 按队员分道。
// 暂停/继续/取消/插队/确认已送到都走服务端落盘，失败明说；
// 已取消不复活（服务端保证），在跑的已投递不放假暂停按钮。
type QueueEntry = ApiResponse<typeof api, "getQueue">["entries"][number];

// ---------- 处置卡 / 互发 / 事件流 / 记忆审计 / 截屏 / 远程 ----------
// 审美沿用现行 grp/胶囊样式，不新增视觉令牌；头像用现有 Avatar。
function DispositionCards({ snap, bots, chiefCn }: { snap: Snapshot; bots: Bot[]; chiefCn: string }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const roomsQ = useQuery({ queryKey: ["rooms"], queryFn: () => api.getRooms({}) });
  const logQ = useQuery({ queryKey: ["dispositions"], queryFn: () => api.getDispositions({}) });
  const leads = (roomsQ.data?.rooms ?? [])
    .filter((r) => r.kind !== "single" && r.leadCn && r.leadCn !== chiefCn)
    .map((r) => r.leadCn);
  const actors: string[] = ["我", chiefCn, ...[...new Set<string>(leads)]];
  const [section,setSection]=useState("stuck"); const [selected,setSelected]=useState(""); const [pending,setPending]=useState<"resume"|"reassign"|"cancel"|null>(null); const [note,setNote]=useState("");
  const [actor, setActor] = useState(chiefCn); // 默认统筹处置, 不默认推给绽
  const [reassignTo, setReassignTo] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const nowMs = Date.now();
  const stuck = snap.tasks.filter(
    (t) =>
      t.status === "FAILED" ||
      t.status === "停滞/待输入" ||
      t.status === "BLOCKED" ||
      taskStale(t, nowMs),
  );
  const act = async (t: Task, op: "resume" | "reassign" | "cancel") => {
    const toKey = reassignTo[t.id] ?? "";
    if (op === "reassign" && !toKey) { setError("改派先选接手的人。"); return; }
    setBusy(`${t.id}-${op}`); setError(""); setDone("");
    try {
      const out = await api.disposeTask({
        taskId: t.id, op, actor,
        toOwner: op === "reassign" ? toKey : "",
        toOwnerCn: op === "reassign" ? displayName(toKey) : "",
        ownerCn: t.owner ? displayName(t.owner) : "",
        note: note.trim(),
      });
      setDone(`已处置：影响 ${out.affected.length} 条，指令${out.queueStatus === "queued" ? "已入队等投递" : out.queueStatus}。`);
      await queryClient.invalidateQueries({ queryKey: ["live"] });
      await queryClient.invalidateQueries({ queryKey: ["dispositions"] });
      await queryClient.invalidateQueries({ queryKey: ["queue-board"] });
    } catch (e) {
      // 乐观更新失败回滚：界面没先改状态，失败明说，卡原样保留。
      setError(`处置没成，已回滚：${e instanceof Error ? e.message : "服务异常"}。卡还在，可以重试。`);
    } finally { setBusy(""); }
  };
  const waitsOf = (t: Task): string => {
    const deps = t.dependsOn
      .map((id) => snap.tasks.find((x) => x.id === id))
      .filter((d): d is Task => !!d && d.status !== "DONE");
    if (deps.length > 0)
      return `等 ${deps.map((d) => `${displayName(d.owner) || "没主人"} 的「${plainTaskTitle(d)}」`).join("、")}`;
    const ownerBot = bots.find((b) => b.name === t.owner);
    if (ownerBot?.running) return `${displayName(t.owner)} 正在忙别的`;
    return "等谁未知（数据源没给）";
  };
  return (
    <section aria-label="任务处置区" className="grp mb-3 px-4 py-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-[17px] font-bold text-[var(--text)]">处置区</h3>
        <span className="text-[13px] text-[var(--dim)]">
          {stuck.length > 0 ? `${stuck.length} 件卡住, 统筹在处置，不用你管` : "没有卡住的任务"}
        </span>
        <span className="ml-auto flex flex-wrap gap-1.5" role="group" aria-label="谁来处置">
          {actors.map((a) => (
            <button key={a} type="button" aria-pressed={actor === a} onClick={() => setActor(a)}
              className={`min-h-[48px] rounded-full px-3 text-[13px] font-medium ${actor === a ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"}`}>
              {a === "我" ? "我自己" : a === chiefCn ? `统筹 ${a}` : `负责人 ${a}`}
            </button>
          ))}
        </span>
      </div>
      {stuck.length === 0 && (
        <p className="mt-1 text-[14px] leading-5 text-[var(--dim)]">
          没有卡住的活。真卡住了统筹先处置, 不推给你; 你想插手再点开看。
        </p>
      )}
      {stuck.length > 0 && (
        <p className="mt-1 text-[14px] leading-5 text-[var(--dim)]">
          起因：这几件没走通或久没动静。现在：统筹按续跑、改派、取消处置。你要决定：不用管, 处置完报结果。
        </p>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {done && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{done}</p>}
<ApprovedTabs label="异常处置" items={[{"id": "stuck", "label": "当前异常"}, {"id": "log", "label": "处置历史"}]} value={section} onChange={setSection}/><div hidden={section!=="stuck"}>
      <div className="grp-divide mt-1">
        {stuck.map((t) => (
          <div key={t.id} id={`disposition-${t.id}`} className="py-3">
            <button className="flex min-h-[48px] w-full items-center justify-between gap-2 text-left" onClick={()=>{setSelected(t.id);setPending(null);setNote("")}}><span className="min-w-0 break-words font-medium">{plainTaskTitle(t)}</span><span className="text-xs text-[var(--dim)]">{STATUS_LABEL[t.status]} ›</span></button><BottomSheet open={selected===t.id} title="异常任务处置" onClose={()=>{setSelected("");setPending(null)}}><div className="space-y-3 py-3"><strong>{plainTaskTitle(t)}</strong><div className="space-y-2">{t.dependsOn.map(id=>{const d=snap.tasks.find(x=>x.id===id);return d&&d.status!=="DONE"?<div key={id} className="rounded-lg border border-[var(--border)] p-2 text-center text-sm">{plainTaskTitle(d)} · {STATUS_LABEL[d.status]}<div aria-hidden="true">↓</div></div>:null})}<div className="rounded-lg border border-[var(--border)] p-2 text-center text-sm">{plainTaskTitle(t)}</div></div>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              主人 {t.owner ? displayName(t.owner) : "没登记"} · {STATUS_LABEL[t.status]}
              {t.lastActivityAt ? ` · 最后动静 ${clockText(t.lastActivityAt)}` : " · 最后动静未知"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              原指令：{t.acceptance ? cleanRecordText(t.acceptance) : "数据源没给原指令，未知"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              卡住原因：{t.statusNote ? cleanRecordText(t.statusNote) : "暂无说明"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">{waitsOf(t)}</p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <button type="button" disabled={!!busy} onClick={() => setPending("resume")}
                className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)] disabled:opacity-50">
                {busy === `${t.id}-resume` ? "续跑中…" : "续跑"}
              </button>
              <select aria-label={`改派给谁：${plainTaskTitle(t)}`} value={reassignTo[t.id] ?? ""}
                onChange={(e) => setReassignTo((cur) => ({ ...cur, [t.id]: e.target.value }))}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
                <option value="">改派给…</option>
                {bots.filter((b) => b.name !== t.owner).map((b) => (
                  <option key={b.name} value={b.name}>{displayName(b.name)}</option>
                ))}
              </select>
              <button type="button" disabled={!!busy} onClick={() => setPending("reassign")}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)] disabled:opacity-50">
                {busy === `${t.id}-reassign` ? "改派中…" : "改派"}
              </button>
              <button type="button" disabled={!!busy} onClick={() => setPending("cancel")}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--red)] disabled:opacity-50">
                {busy === `${t.id}-cancel` ? "取消中…" : "取消整支"}
              </button>
            </div>{pending&&<div className="space-y-2"><p className="font-medium">核对：{pending==="resume"?"续跑":pending==="reassign"?"改派":"取消整支"}</p><textarea aria-label="处置原因" value={note} onChange={e=>setNote(e.target.value)} className="w-full rounded-lg bg-[var(--surface-alt)] p-2" placeholder="说明原因（可选）"/><button disabled={!!busy||(pending==="reassign"&&!reassignTo[t.id])} className="min-h-[48px] w-full rounded-lg bg-[var(--accent)] text-[var(--on-accent)]" onClick={()=>{if(pending){void act(t,pending);setPending(null)}}}>确认处置</button></div>}{error&&<p role="alert">{error}</p>}{done&&<p role="status">{done}</p>}</div></BottomSheet>
          </div>
        ))}
      </div>
      </div>
      {(logQ.data?.dispositions.length ?? 0) > 0 && (
        <div hidden={section!=="log"}>
          <div className="grp-divide">
            {(logQ.data?.dispositions ?? []).map((d) => {
              const task = snap.tasks.find((t) => t.id === d.taskId);
              return (
                <p key={d.id} className="py-2 text-[13px] leading-5 text-[var(--dim)]">
                  {clockText(d.createdAt)} · {d.actor} {d.op === "resume" ? "续跑" : d.op === "reassign" ? `改派给 ${displayName(d.toOwner)}` : "取消整支"}
                  「{task ? plainTaskTitle(task) : "一条活"}」
                  {task && (task.status === "DONE" || task.status === "CANCELLED") ? " · 已终局，不能再处置" : ""}
                  {d.note ? ` · ${d.note}` : ""}
                </p>
              );
            })}
          </div>
        </div>
      )}
    </section>
  );
}

function AgentMsgSection({ bots }: { bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const discQ = useQuery({ queryKey: ["member-discovery"], queryFn: () => api.getMemberDiscovery({}) });
  const queueQ = useQuery({
    queryKey: ["agent-msg-queue"],
    queryFn: () => api.getQueue({ status: "", limit: 200 }),
    refetchInterval: 20000,
  });
  const [action,setAction]=useState(""); const [discover,setDiscover]=useState(false);
  const [fromCn, setFromCn] = useState("");
  const [toCn, setToCn] = useState("");
  const [text, setText] = useState("");
  const [channel, setChannel] = useState<"free" | "subscription" | "metered">("subscription");
  const [allowMetered, setAllowMetered] = useState(false);
  const [replyTo, setReplyTo] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const names = bots.map((b) => displayName(b.name));
  const send = async () => {
    if (!fromCn || !toCn || !text.trim()) { setError("选好发件人、收件人，写一句话再发。"); return; }
    setError(""); setNotice("");
    try {
      const out = await api.sendAgentMessage({
        id: `am-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        fromCn, toCn, text: text.trim(), replyTo, channel, allowMetered,
      });
      setNotice(out.gated ? `闸门拦下：${out.gated}` : `已入队：${fromCn} → ${toCn}，等投递。`);
      setText(""); setReplyTo("");
      await queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] });
      await queryClient.invalidateQueries({ queryKey: ["queue-board"] });
      await queryClient.invalidateQueries({ queryKey: ["member-discovery"] });
    } catch (e) {
      setError(`没发出去：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  const entries = (queueQ.data?.entries ?? []).filter(
    (e) => names.includes(e.from) || names.includes(e.to),
  );
  const repliedIds = new Set(entries.map((e) => e.replyTo).filter(Boolean));
  const receiptOf = (e: (typeof entries)[number]): string =>
    e.status === "cancelled" ? "已取消"
    : e.status === "paused" ? `待我定放行${e.error ? `：${e.error}` : ""}`
    : e.status === "failed" ? `失败${e.error ? `：${e.error}` : ""}`
    : repliedIds.has(e.id) ? "已回复"
    : e.readAt ? `已读 ${clockText(e.readAt)}`
    : e.status === "delivered" ? "已送达，等回复"
    : "排队中，等投递";
  return (
    <section aria-label="队员互发" className="grp mb-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">队员互发</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        成员互发记录。单日 {discQ.data?.dailyLimit ?? 20} 条、单链 {discQ.data?.chainLimit ?? 5} 层上限，超限进待我定。
      </p>
      <HomePageRow title="成员发现" value={`${discQ.data?.members.length??0} 人`} onClick={()=>setDiscover(true)}/>{discover&&<HomeSubpage title="成员发现" onClose={()=>setDiscover(false)} nested>
        <div className="grp-divide">
          {(discQ.data?.members ?? []).map((m) => (
            <div key={m.key} className="flex flex-wrap items-center gap-2 py-2">
              <Avatar name={m.key} size={36} />
              <span className="min-w-0 flex-1 text-[14px] leading-5 text-[var(--text)]">
                {displayName(m.key)}
                <span className="block text-[13px] text-[var(--dim)]">
                  {m.duty ? cleanRecordText(m.duty).slice(0, 60) : "职责未登记"} · {m.busy} · 今日已发 {m.sentToday} · {m.gate}
                </span>
              </span>
              <button type="button" onClick={() => {setToCn(displayName(m.key));setDiscover(false);}}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                发给他
              </button>
            </div>
          ))}
          {(discQ.data?.members.length ?? 0) === 0 && (
            <p className="py-2 text-[14px] text-[var(--dim)]">暂无成员名单。</p>
          )}
        </div>
      </HomeSubpage>}
      <div className="mt-2 flex flex-wrap gap-2">
        <select aria-label="发件队员" value={fromCn} onChange={(e) => {setFromCn(e.target.value);setReplyTo("");setAllowMetered(false);}}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">谁发…</option>
          {names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <select aria-label="收件队员" value={toCn} onChange={(e) => {setToCn(e.target.value);setReplyTo("");setAllowMetered(false);}}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">发给谁…</option>
          {names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <select aria-label="渠道" value={channel} onChange={(e) => setChannel(e.target.value as typeof channel)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="free">免费</option>
          <option value="subscription">订阅</option>
          <option value="metered">非免费（按量）</option>
        </select>
      </div>
      {channel === "metered" && (
        <label className="mt-2 flex min-h-[48px] items-center gap-2 text-[14px] text-[var(--text)]">
          <input type="checkbox" checked={allowMetered} onChange={(e) => setAllowMetered(e.target.checked)} />
          显式放行非免费渠道（不勾就进待我定）
        </label>
      )}
      {replyTo && <p className="mt-1 text-[13px] text-[var(--dim)]">正在回复一条消息，线程串联。</p>}
      <div className="mt-2 flex gap-2">
        <input aria-label="互发内容" value={text} onChange={(e) => setText(e.target.value)}
          placeholder="派个小活或问一句" {...FIELDS.sendAgentMessage.text}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" onClick={() => void send()}
          className="min-h-[48px] shrink-0 rounded-full bg-[var(--accent)] px-5 text-[15px] font-medium text-[var(--on-accent)]">
          发送
        </button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
      <div className="grp-divide mt-2">
        {entries.filter(e=>!fromCn||!toCn||(e.from===fromCn&&e.to===toCn)||(e.from===toCn&&e.to===fromCn)).slice().reverse().map((e) => (
          <div key={e.id} style={{display:"flex",flexDirection:"column",alignItems:e.from===fromCn?"flex-end":"flex-start",padding:"10px 0"}}>
            <p className="text-[14px] leading-5 text-[var(--text)]">
              {e.replyTo ? "↳ " : ""}{e.from} → {e.to}
            </p>
            <p style={{maxWidth:"90%",padding:"10px 12px",borderRadius:8,background:"var(--surface-alt)",whiteSpace:"pre-wrap",overflowWrap:"anywhere"}}>{e.text}</p>
            <p className="mt-0.5 text-[13px] text-[var(--dim)]">
              {clockText(e.createdAt)} · 状态：{receiptOf(e)}
            </p>
            <button type="button" className="min-h-[44px] text-sm" aria-label={`消息操作 ${e.id}`} onClick={()=>setAction(e.id)}>•••</button>{action===e.id&&<HomeSubpage title="消息操作" onClose={()=>setAction("")} nested><div className="space-y-2">
              {!e.readAt && e.status !== "cancelled" && (
                <button type="button" aria-label={`标已读：${e.from}发给${e.to}`}
                  onClick={() => void api.markAgentMsgRead({ id: e.id }).then(() => queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] }))}
                  className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                  标已读
                </button>
              )}
              <button type="button" aria-label={`回复：${e.from}发给${e.to}`}
                onClick={() => { setFromCn(e.to); setToCn(e.from); setReplyTo(e.id); setAction(""); setAllowMetered(false); }}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                回复
              </button>
              {e.status === "failed" && (
                <button type="button" aria-label={`重新发送：${e.from}发给${e.to}`}
                  onClick={() => void api.retryQueue({ id: e.id }).then(() => queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] })).catch((err: unknown) => setError(`重发没成：${err instanceof Error ? err.message : "服务异常"}`))}
                  className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                  重新发送
                </button>
              )}
            </div></HomeSubpage>}
          </div>
        ))}
        {entries.filter(e=>!fromCn||!toCn||(e.from===fromCn&&e.to===toCn)||(e.from===toCn&&e.to===fromCn)).length === 0 && (
          <p className="py-2 text-[14px] text-[var(--dim)]">还没有队员互发记录。</p>
        )}
      </div>
    </section>
  );
}

function OverLimitCards() {
  const queryClient = useQueryClient();
  const queueQ = useQuery({
    queryKey: ["queue-board"],
    queryFn: () => api.getQueue({ status: "", limit: 200 }),
    refetchInterval: 20000,
  });
  const [error, setError] = useState(""); const [pending,setPending]=useState<{id:string;kind:"resume"|"cancel"}|null>(null); const [busy,setBusy]=useState(false); const [notice,setNotice]=useState("");
  const gated = (queueQ.data?.entries ?? []).filter(
    (e) => e.status === "paused" && e.error.includes("待我定"),
  );
  if (gated.length === 0 && !notice) return null;
  const op = async (id: string, kind: "resume" | "cancel") => {
    setError(""); setNotice("");setBusy(true);
    try {
      await api.queueOp({ id, op: kind });
      await queryClient.invalidateQueries({ queryKey: ["queue-board"] });
      await queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] });setNotice("操作已由服务确认");setPending(null);
    } catch (e) {
      setError(`没处理成：${e instanceof Error ? e.message : "服务异常"}`);
    } finally {setBusy(false);}
  };
  return (
    <section aria-label="互发超限待我定" className="grp mb-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">互发超限，等你放行</h3>
      {error && <p role="alert" className="mt-1 text-sm text-[var(--red)]">{error}</p>}
      <div className="grp-divide mt-1">
        {gated.map((e) => (
          <div key={e.id} className="py-3">
            <p className="text-[14px] leading-5 text-[var(--text)]">{e.from} → {e.to}：{cleanRecordText(e.text)}</p>
            <p className="mt-0.5 text-[13px] text-[var(--dim)]">{e.error}</p>
            <div className="mt-2 flex gap-2">
              <button type="button" onClick={()=>setPending({id:e.id,kind:"resume"})}
                className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)]">放行发送</button>
              <button type="button" onClick={()=>setPending({id:e.id,kind:"cancel"})}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--red)]">丢弃</button>
            </div>
          </div>
        ))}
      </div>
      {notice&&<p role="status">{notice}</p>}<BottomSheet open={!!pending} title="核对消息处置" onClose={()=>{if(!busy)setPending(null)}}>{pending&&<div className="space-y-3"><p>{pending.kind==="resume"?"放行本条消息":"丢弃本条消息"}</p><p className="whitespace-pre-wrap break-words">{gated.find(e=>e.id===pending.id)?.text||"记录已变化，请重新核对"}</p>{error&&<p role="alert">{error}</p>}<button type="button" className="row-btn" disabled={busy||!gated.some(e=>e.id===pending.id)} onClick={()=>void op(pending.id,pending.kind)}>{busy?"处理中…":"确认处置"}</button></div>}</BottomSheet>
    </section>
  );
}

function EventsPanel() {
  const [cursor, setCursor] = useState<number>(() => {
    try { return Number(localStorage.getItem("u05-event-cursor") ?? 0) || 0; } catch { return 0; }
  });
  const [seen, setSeen] = useState<{ seq: number; kind: string; summary: string; source: string; createdAt: string }[]>([]);
  const [showAllEvents, setShowAllEvents] = useState(false); const [kind,setKind]=useState("all"); const [hour,setHour]=useState("");
  const [gap, setGap] = useState(false);
  const [error, setError] = useState("");
  const pull = async (after: number) => {
    setError("");
    try {
      const out = await api.getEvents({ afterSeq: after });
      setGap(out.gap);
      setSeen((cur) => {
        const merged = out.gap ? out.events : [...cur, ...out.events.filter((e) => !cur.some((c) => c.seq === e.seq))];
        return merged.slice(-200);
      });
      setCursor(out.latestSeq);
      try { localStorage.setItem("u05-event-cursor", String(out.latestSeq)); } catch { /* 游标存不下就下次全量 */ }
    } catch (e) {
      setError(`事件流拉取失败：${e instanceof Error ? e.message : "服务异常"}。游标保留，恢复后补齐。`);
    }
  };
  useEffect(() => { void pull(0); /* 新挂载无缓存，先读现有事件窗口 */ }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const types=[...new Set(seen.map(e=>e.kind))]; const scoped=seen.filter(e=>kind==="all"||e.kind===kind); const bucket=(e:typeof seen[number])=>{const d=new Date(e.createdAt);return Number.isFinite(d.getTime())?`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")} ${String(d.getHours()).padStart(2,"0")}:00`:"时间未知";}; const bins=[...new Set(scoped.map(bucket))].sort().slice(-12); const peak=Math.max(1,...bins.map(h=>scoped.filter(e=>bucket(e)===h).length)); const shown=scoped.filter(e=>!hour||bucket(e)===hour);
  return (
    <section aria-label="事件流" className="grp px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">事件流</h3>
      <div className="wx3-event-top"><span className="wx3-meta">已读 {seen.length} 条{gap ? " · 已全量重拉" : ""}</span><button type="button" onClick={() => void pull(cursor)} className="wx3-text-button">刷新记录</button></div>
      <details className="wx3-inline-details"><summary>同步详情 <span aria-hidden="true">›</span></summary><p className="wx3-meta">当前游标 {cursor}。断线后自动补齐。</p></details>
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      <ApprovedTabs label="事件类型筛选" value={kind} onChange={v=>{setKind(v);setHour("");}} items={[{id:"all",label:"全部"},...types.map(k=>({id:k,label:k}))]}/>{bins.length>0&&<div><p className="wx3-meta">最近有记录的时段（本地时间）</p><div style={{display:"flex",alignItems:"end",gap:4,height:82}}>{bins.map(h=><button key={h} type="button" aria-label={`筛选 ${h}`} aria-pressed={hour===h} onClick={()=>setHour(hour===h?"":h)} style={{flex:1,minWidth:0,height:"100%",display:"flex",flexDirection:"column",justifyContent:"end"}}><small>{scoped.filter(e=>bucket(e)===h).length}</small><span style={{display:"block",background:hour===h?"var(--accent)":"var(--dim)",height:`${Math.max(5,scoped.filter(e=>bucket(e)===h).length/peak*52)}px`,borderRadius:3}}/><small style={{fontSize:10}}>{h.slice(-5,-3)}</small></button>)}</div>{hour&&<button type="button" onClick={()=>setHour("")} className="wx3-text-button">{hour} × 清除时段</button>}</div>}
      <div className="grp-divide mt-2">
        {[...shown].reverse().slice(0, showAllEvents ? 200 : 30).map((e) => (
          <p key={e.seq} className="py-2 text-[14px] leading-5 text-[var(--text)]">
            {cleanRecordText(e.summary)}
            <span className="block text-[13px] text-[var(--dim)]">
              {clockText(e.createdAt)} · 数据源 {e.source || "未知"} · 序号 {e.seq}
            </span>
          </p>
        ))}
        {shown.length === 0 && <p className="py-2 text-[14px] text-[var(--dim)]">还没有事件记录。</p>}
      </div>
      {shown.length > 30 && (
        <button type="button" aria-expanded={showAllEvents} onClick={() => setShowAllEvents((v) => !v)}
          className="mt-2 flex min-h-[48px] w-full items-center justify-center text-[14px] font-medium text-[var(--accent)]">
          {showAllEvents ? "只看最近 30 条" : `展开全部 ${shown.length} 条（原始日志完整保留）`}
        </button>
      )}
    </section>
  );
}

function MemoryAuditPanel() {
  const queryClient = useQueryClient();
  const auditQ = useQuery({ queryKey: ["memory-audit"], queryFn: () => api.getMemoryAudit({}) });
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const counts = auditQ.data?.counts; const [filter,setFilter]=useState("all"); const [selected,setSelected]=useState(""); const [undoBusy,setUndoBusy]=useState(false);
  const undo = async (id: string) => {
    if(undoBusy)return; setUndoBusy(true);setError(""); setNotice("");
    try {
      const out = await api.undoMemoryChange({ id });
      setNotice(`已撤销， 回滚指令${out.queueStatus === "queued" ? "已入队给小总" : out.queueStatus}。`);
      await queryClient.invalidateQueries({ queryKey: ["memory-audit"] });
    } catch (e) {
      setError(`撤销没成：${e instanceof Error ? e.message : "服务异常"}`);
    } finally {setUndoBusy(false);}
  };
  return (
    <section aria-label="记忆变更审计" className="grp px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">记忆变更审计</h3>
      <ApprovedTabs label="记忆审计分类" value={filter} onChange={setFilter} items={[{id:"all",label:"全部"},{id:"saved",label:`新增 ${counts?.saved??"—"}`},{id:"updated",label:`修改 ${counts?.updated??"—"}`},{id:"forgotten",label:`遗忘 ${counts?.forgotten??"—"}`}]}/>{auditQ.isError&&<p role="alert">审计记录读取失败</p>}
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
      <div className="grp-divide mt-1">
        {(auditQ.data?.entries ?? []).filter(e=>filter==="all"||e.action===filter).map((e) => (
          <div key={e.id}><button type="button" className="row-btn" onClick={()=>setSelected(e.id)}>
              <span>{e.who || "有人"} {e.action === "saved" ? "新记" : e.action === "updated" ? "改了" : "忘了"}一条记忆</span>
              <span className="text-[13px] text-[var(--dim)]">{clockText(e.createdAt)}{e.undone ? " · 已撤销" : ""}</span>
            </button>{selected===e.id&&<HomeSubpage title="记忆变更详情" onClose={()=>setSelected("")}><section className="grp px-4 py-3"><p className="wx3-meta">{e.who} · {clockText(e.createdAt)} · {e.action}</p>{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}
            <p className="pb-2 text-[14px] leading-5 text-[var(--dim)]">{cleanRecordText(e.detail)}</p>
            {!e.undone && (
              e.reversible ? (
                <button type="button" disabled={undoBusy} onClick={() => {if(window.confirm("根据已保存的回滚依据提交撤销请求？"))void undo(e.id);}}
                  className="mb-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">
                  撤销这条
                </button>
              ) : (
                <p className="pb-2 text-[13px] text-[var(--dim)]">这条不能撤：当时没留回滚依据。</p>
              )
            )}
          </section></HomeSubpage>}</div>
        ))}
        {!auditQ.isPending && (auditQ.data?.entries??[]).filter(e=>filter==="all"||e.action===filter).length === 0 && (
          <p className="py-2 text-[14px] text-[var(--dim)]">暂无记忆变更记录。</p>
        )}
      </div>
      <details className="wx4-disclosure"><summary>记忆审计说明<span aria-hidden="true">›</span></summary><div className="wx4-detail">      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        谁改了记忆、改了什么、何时。存储不动现有记忆体系，这里只记审计；能撤的给撤销入口并真入队回滚，不能撤的明说。
      </p>
</div></details>
    </section>
  );
}

function ScreenshotAsk({ bots }: { bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const history=useRef<ImageData[]>([]); const [undoCount,setUndoCount]=useState(0); const [step,setStep]=useState(0); const [sending,setSending]=useState(false); const generation=useRef(0);
  const [hasImage, setHasImage] = useState(false);
  const [redacted, setRedacted] = useState(false);
  const [toCn, setToCn] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const dragRef = useRef<{ x: number; y: number } | null>(null);
  const onFile = (file: File | undefined) => {
    if (!file) return;
    const request=++generation.current; setHasImage(false);setRedacted(false);setStep(0);setError("");
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      const canvas = canvasRef.current;
      if (!canvas||request!==generation.current) {URL.revokeObjectURL(url);return;}
      const scale = Math.min(1, 900 / img.width, 1600 / img.height);
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext("2d")?.drawImage(img, 0, 0, canvas.width, canvas.height);
      URL.revokeObjectURL(url);
      history.current=[];setUndoCount(0);setHasImage(true); setRedacted(false);
    };
    img.onerror=()=>{URL.revokeObjectURL(url);if(request===generation.current)setError("图片无法读取，请重新选择。");};
    img.src = url;
  };
  const pos = (e: React.PointerEvent) => {
    const canvas = canvasRef.current;
    if (!canvas) return { x: 0, y: 0 };
    const rect = canvas.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) / rect.width) * canvas.width,
      y: ((e.clientY - rect.top) / rect.height) * canvas.height,
    };
  };
  const send = async () => {
    const canvas = canvasRef.current;
    if(sending)return;
    if (!canvas || !hasImage) { setError("先选一张图。"); return; }
    if (!redacted) { setError("发送前必须涂黑确认：敏感处涂黑，勾上确认再发。"); return; }
    if (!toCn || !note.trim()) { setError("选好队员，写一句话再发。"); return; }
    setError(""); setNotice("");setSending(true);
    try {
      const dataUrl = canvas.toDataURL("image/png");
      const out = await api.sendScreenshotAsk({
        id: `shot-${Date.now()}`,
        toCn, note: note.trim(),
        imageBase64: dataUrl.split(",")[1] ?? "",
        mimeType: "image/png", redacted,
      });
      setNotice(`已发送给 ${toCn}，在队列查看。`);
      setNote("");
    } catch (e) {
      setError(`没发出去：${e instanceof Error ? e.message : "服务异常"}`);
    }finally{setSending(false);}
  };
  return (
    <section aria-label="截屏提问" className="grp mb-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">截屏提问</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        上传图片后拖动涂黑敏感处，确认后发送。
      </p>
      <label className="mt-2 flex min-h-[48px] cursor-pointer items-center rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">
        选图片
        <input type="file" accept="image/png,image/jpeg" className="sr-only" aria-label="选要提问的图片"
          onChange={(e) => onFile(e.target.files?.[0])} />
      </label>
      <div className="wx3-meta">第 {step+1} 步 / 2 · {step===0?"编辑并确认图片":"选择接收人"}</div><canvas ref={canvasRef} aria-label="涂黑画布：在图上拖动涂黑敏感处"
        className={`mt-2 w-full touch-none rounded-[16px] border border-[var(--border)] ${hasImage && step===0 ? "" : "hidden"}`}
        onPointerDown={(e)=>{const c=canvasRef.current;const g=c?.getContext("2d");if(!c||!g)return;history.current=[...history.current.slice(-11),g.getImageData(0,0,c.width,c.height)];setUndoCount(history.current.length);dragRef.current=pos(e);e.currentTarget.setPointerCapture(e.pointerId);setRedacted(false);}}
        onPointerMove={(e)=>{const start=dragRef.current,c=canvasRef.current,g=c?.getContext("2d"),before=history.current.at(-1);if(!start||!g||!before)return;const end=pos(e);g.putImageData(before,0,0);g.fillStyle="#000";g.fillRect(Math.min(start.x,end.x),Math.min(start.y,end.y),Math.abs(end.x-start.x),Math.abs(end.y-start.y));}}
        onPointerUp={()=>{dragRef.current=null;}} onPointerCancel={()=>{dragRef.current=null;}}/>
      {hasImage&&step===0&&<button type="button" aria-label="撤销涂黑" disabled={!undoCount} className="min-h-[44px] text-sm text-[var(--accent)]" onClick={()=>{const before=history.current.pop();if(before)canvasRef.current?.getContext("2d")?.putImageData(before,0,0);setUndoCount(history.current.length);setRedacted(false);}}>撤销上一处涂黑（{undoCount}）</button>}
      {hasImage && step===0 && (
        <label className="mt-2 flex min-h-[48px] items-center gap-2 text-[14px] text-[var(--text)]">
          <input type="checkbox" checked={redacted} onChange={(e) => setRedacted(e.target.checked)} />
          涂黑确认：敏感处已涂黑，可以发
        </label>
      )}
      {step===0?<button type="button" disabled={!hasImage||!redacted} className="row-btn" onClick={()=>setStep(1)}>继续选择接收人 ›</button>:<><button type="button" disabled={sending} className="row-btn" onClick={()=>{setStep(0);setRedacted(false);}}>返回检查图片</button><div className="mt-2 flex flex-wrap gap-2">
        <select aria-label="截屏提问发给谁" value={toCn} onChange={(e) => setToCn(e.target.value)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">发给谁…</option>
          {bots.map((b) => <option key={b.name} value={displayName(b.name)}>{displayName(b.name)}</option>)}
        </select>
        <input aria-label="截屏提问一句话" value={note} onChange={(e) => setNote(e.target.value)}
          placeholder="一句话问什么" {...FIELDS.sendScreenshotAsk.note}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" disabled={sending||!redacted||!toCn||!note.trim()} onClick={() => void send()}
          className="min-h-[48px] rounded-full bg-[var(--accent)] px-5 text-[15px] font-medium text-[var(--on-accent)]">
          发送
        </button>
      </div></>}
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
    </section>
  );
}

function RemotePanel() {
  const [device, setDevice] = useState("");
  const [out, setOut] = useState<{ code: string; status: string; note: string } | null>(null);
  const [error, setError] = useState(""); const [busy,setBusy]=useState(false);
  const pair = async () => {
    if(!device.trim()||busy)return; setBusy(true); setError("");
    try {
      setOut(await api.createPairingCode({ id: `pair-${Date.now()}`, device: device.trim() }));
    } catch (e) {
      setError(`配对码没生成：${e instanceof Error ? e.message : "服务异常"}`);
    } finally {setBusy(false);}
  };
  return (
    <section aria-label="远程直连" className="grp px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">远程直连</h3>
      <p className="wx4-status">未连接</p><div aria-label="设备连接状态" style={{display:"flex",alignItems:"center",justifyContent:"center",gap:16,padding:"12px 0"}}><div style={{textAlign:"center"}}><span style={{display:"block",fontSize:32}}>▯</span>手机</div><span style={{flex:1,borderTop:"2px dashed var(--dim)",maxWidth:120,textAlign:"center",color:"var(--dim)"}}>未连接</span><div style={{textAlign:"center"}}><span style={{display:"block",fontSize:32}}>▣</span>电脑</div></div><ol className="space-y-2 text-sm"><li>1. {out?"已返回配对码（非连接成功）":"生成配对码"}</li><li>2. 电脑端确认授权 · 未核实</li><li>3. 加密通道 · 未连接</li></ol>
      <div className="mt-2 flex flex-wrap gap-2">
        <input aria-label="要配对的设备名" value={device} onChange={(e) => setDevice(e.target.value)}
          placeholder="设备名，如家里电脑" {...FIELDS.createPairingCode.device}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" disabled={busy||!device.trim()} onClick={() => void pair()}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">
          生成配对码
        </button>
      </div>
      {out && (
        <p role="status" className="mt-2 text-[14px] leading-5 text-[var(--text)]">
          配对码 {out.code} · 状态 {out.status === "waiting" ? "待配对" : out.status}
          <span className="block text-[13px] text-[var(--dim)]">{out.note}</span>
        </p>
      )}
      <details className="wx4-disclosure"><summary>配对条件与连接说明<span aria-hidden="true">›</span></summary><div className="wx4-detail">      <p className="mt-0.5 text-[14px] leading-5 text-[var(--dim)]">
        状态：待配对。扫码确认后连接。
      </p>
</div></details>
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
    </section>
  );
}

function FileTransferSection({ bots, initialPath = "" }: { bots: Bot[]; initialPath?: string }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const listQ = useQuery({ queryKey: ["file-transfers"], queryFn: () => api.getFileTransfers({}) });
  const [fromCn, setFromCn] = useState("");
  const [toCn, setToCn] = useState("");
  const [path, setPath] = useState(initialPath);
  const [note, setNote] = useState("");
  const [reviews, setReviews] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const names = bots.map((b) => displayName(b.name));
  const send = async () => {
    if (!fromCn || !toCn || !path.trim()) { setError("选好发送人、接收人，填文件定位。"); return; }
    setError(""); setNotice("");
    try {
      const out = await api.sendFileTransfer({
        id: `ft-${Date.now()}`, fromCn, toCn, path: path.trim(), note: note.trim(),
      });
      setNotice(`已登记并入队通知 ${toCn} 评审（${out.queueStatus}）。文件本体不搬家，跨工作区真传输未放开。`);
      setPath(""); setNote("");
      await queryClient.invalidateQueries({ queryKey: ["file-transfers"] });
    } catch (e) {
      setError(`没发出去：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  const review = async (id: string, reviewer: string) => {
    const text = (reviews[id] ?? "").trim();
    if (!text) { setError("评审意见写一句再回写。"); return; }
    setError("");
    try {
      await api.reviewFileTransfer({ id, reviewer, review: text });
      await queryClient.invalidateQueries({ queryKey: ["file-transfers"] });
    } catch (e) {
      setError(`评审没存上：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  return (
    <section aria-label="文件互发评审" className="grp mt-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">文件互发评审</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        发送和评审都有记录。
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        <select aria-label="文件发送人" value={fromCn} onChange={(e) => setFromCn(e.target.value)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">谁发…</option>{names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <select aria-label="文件接收人" value={toCn} onChange={(e) => setToCn(e.target.value)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">发给谁评审…</option>{names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
      </div>
      <input aria-label="文件定位路径" value={path} onChange={(e) => setPath(e.target.value)}
        placeholder="文件定位，如 work/某文件.md" {...FIELDS.sendFileTransfer.path}
        className="mt-2 min-h-[48px] w-full rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
      <div className="mt-2 flex gap-2">
        <input aria-label="文件说明" value={note} onChange={(e) => setNote(e.target.value)}
          placeholder="说明一句" {...FIELDS.sendFileTransfer.note}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" onClick={() => void send()}
          className="min-h-[48px] shrink-0 rounded-full bg-[var(--accent)] px-5 text-[15px] font-medium text-[var(--on-accent)]">发送评审</button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
      <div className="grp-divide mt-2">
        {(listQ.data?.transfers ?? []).map((t) => (
          <div key={t.id} className="py-3">
            <p className="text-[14px] leading-5 text-[var(--text)]">{t.fromCn} → {t.toCn}：{t.path}</p>
            <p className="mt-0.5 text-[13px] text-[var(--dim)]">
              {clockText(t.createdAt)} · {t.status === "reviewed" ? `已评审（${t.reviewer}）` : "等评审"}
              {t.note ? ` · ${t.note}` : ""}
            </p>
            {t.review && <p className="mt-1 text-[14px] leading-5 text-[var(--dim)]">评审：{cleanRecordText(t.review)}</p>}
            {t.status !== "reviewed" && (
              <div className="mt-2 flex gap-2">
                <input aria-label={`评审意见：${t.path}`} value={reviews[t.id] ?? ""}
                  onChange={(e) => setReviews((cur) => ({ ...cur, [t.id]: e.target.value }))}
                  placeholder={`${t.toCn} 的评审意见`} {...FIELDS.reviewFileTransfer.review}
                  className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
                <button type="button" onClick={() => void review(t.id, t.toCn)}
                  className="min-h-[48px] shrink-0 rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">回写评审</button>
              </div>
            )}
          </div>
        ))}
        {(listQ.data?.transfers.length ?? 0) === 0 && (
          <p className="py-2 text-[14px] text-[var(--dim)]">还没有文件互发记录。</p>
        )}
      </div>
    </section>
  );
}

// 巡检卡：watchdog 每 30 秒的逐线判定原样上屏，SSE 推送线在巡检
// 里单独标——推送死了巡检拉起、假活也判。读不到明标，不编造。
const PATROL_LINE_CN: Record<string, string> = {
  collector: "收集器", quota: "额度", orca: "Orca", infra: "基础设施",
  cost: "费用", context: "上下文压缩", queue: "消息队列", backup: "备份",
  sse: "实时更新",
};
function PatrolCard({ snap, pushMode }: { snap: Snapshot; pushMode?: "live" | "fallback" | "off" }) {
  const [filter,setFilter]=useState("all"); const [selected,setSelected]=useState("");
  const patrol = snap.patrol;
  const sseLine = patrol.lines.find((l) => l.key === "sse");
  const bad = patrol.lines.filter((l) => !l.ok);
  return (
    <section aria-label="巡检状态" className="grp px-5 py-4">
      <p className="text-[17px] font-bold leading-6 text-[var(--text)]">巡检</p>
      {patrol.lines.length === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          暂无巡检记录。{pushMode === "live" ? "实时更新中" : "20 秒刷新一次"}。
        </p>
      ) : (
        <>
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
            {patrol.at ? `${clockText(patrol.at)} 判定 · ` : ""}
            {bad.length === 0
              ? `${patrol.lines.length} 条线全正常`
              : `${bad.length} 条线有问题：${bad.map((l) => PATROL_LINE_CN[l.key] ?? l.key).join("、")}，巡检在自愈`}
            {patrol.healed.length > 0
              ? ` · 本轮已拉起 ${patrol.healed.map((k) => PATROL_LINE_CN[k] ?? k).join("、")}`
              : ""}
          </p>
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
            实时更新：
            {sseLine
              ? sseLine.ok
                ? `正常${pushMode === "live" ? "，实时更新中" : pushMode === "off" ? "，自动更新已关" : "，20 秒刷新一次"}`
                : `异常${sseLine.lastError ? `（${sseLine.lastError}）` : ""}，20 秒刷新一次`
              : "暂无巡检记录，20 秒刷新一次"}
          </p>
          <ApprovedTabs label="巡检筛选" value={filter} onChange={setFilter} items={[{id:"all",label:`全部 ${patrol.lines.length}`},{id:"bad",label:`异常 ${bad.length}`}]}/><div style={{display:"grid",gridTemplateColumns:"repeat(2,minmax(0,1fr))",gap:8,marginTop:10}}>{patrol.lines.filter(l=>filter==="all"||!l.ok).map(l=><button key={l.key} type="button" aria-label={`巡检 ${PATROL_LINE_CN[l.key]??l.key}`} onClick={()=>setSelected(l.key)} style={{border:"1px solid var(--border)",borderRadius:10,minHeight:64,padding:10,textAlign:"left"}}><span style={{color:l.ok?"var(--green)":"var(--red)"}}>● {l.ok?"正常":"异常"}</span><b style={{display:"block",overflowWrap:"anywhere"}}>{PATROL_LINE_CN[l.key]??l.key}</b></button>)}</div>{filter==="bad"&&!bad.length&&<p className="wx3-meta">本轮未记录异常。</p>}{patrol.lines.filter(l=>l.key===selected).map(l=><HomeSubpage key={l.key} title={PATROL_LINE_CN[l.key]??l.key} onClose={()=>setSelected("")} nested><section className="grp px-4 py-3"><DetailLine label="巡检判定" value={l.ok?"正常":"异常"}/><DetailLine label="最后判定" value={patrol.at?clockText(patrol.at):"未知"}/><DetailLine label="错误" value={l.lastError||"未记录"}/><DetailLine label="本轮恢复" value={patrol.healed.includes(l.key)?"已拉起":"未记录"}/></section></HomeSubpage>)}
        </>
      )}
    </section>
  );
}

function QueueBoard({ bots }: { bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [queueTab,setQueueTab]=useState("active");
  const [queueMenu,setQueueMenu]=useState("");
  const queueQ = useQuery({
    queryKey: ["queue-board"],
    queryFn: () => api.getQueue({ status: "", limit: 200 }),
    refetchInterval: 10000,
    refetchIntervalInBackground: false,
  });
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["queue-board"] });
    queryClient.invalidateQueries({ queryKey: ["queue"] });
  };
  const op = useMutation({
    mutationFn: (args: { id: string; op: "pause" | "resume" | "cancel" | "bump" | "confirmDelivered" }) =>
      api.queueOp(args),
    onSuccess: (_r, args) => {
      setError("");
      setNotice(
        args.op === "pause"
          ? "暂停了，投递员会跳过这条。"
          : args.op === "resume"
            ? "继续排队，已叫投递员。"
            : args.op === "cancel"
              ? "取消了，不会再投递，也不会复活。"
              : args.op === "bump"
                ? "插队到最前面了。"
                : "确认已送到，这条结了。",
      );
      invalidate();
    },
    onError: (e) => {
      setNotice("");
      setError(`没成：${e instanceof Error ? e.message : "服务异常"}。状态没变。`);
    },
  });
  const retry = useMutation({
    mutationFn: (id: string) => api.retryQueue({ id }),
    onSuccess: () => {
      setError("");
      setNotice("重新发送已入队，等投递确认。");
      invalidate();
    },
    onError: (e) => {
      setNotice("");
      setError(`重发没成：${e instanceof Error ? e.message : "服务异常"}。`);
    },
  });
  const data = queueQ.data;
  const entries = data?.entries ?? [];
  const isRunning = (e: QueueEntry) =>
    e.status === "delivered" && (e.roomStatus === "pending" || e.roomStatus === "delivered");
  const needsCheck = entries.filter((e) => e.status === "failed");
  const dead = entries.filter((e) => e.status === "dead");
  const active = entries.filter(
    (e) => e.status === "queued" || e.status === "sending" || e.status === "paused" || isRunning(e),
  );
  const history = entries.filter(
    (e) => e.status === "cancelled" || (e.status === "delivered" && !isRunning(e)),
  );
  const lanes = new Map<string, QueueEntry[]>();
  for (const e of active) {
    const list = lanes.get(e.to) ?? [];
    list.push(e);
    lanes.set(e.to, list);
  }
  const botByCn = new Map(bots.map((b) => [displayName(b.name), b]));
  const statusWord = (e: QueueEntry) =>
    e.status === "dead"
      ? "死信"
      : e.status === "failed"
        ? "待核对"
        : e.status === "sending"
          ? "发送中"
          : e.status === "paused"
        ? "已暂停"
        : e.status === "queued"
          ? "排队中"
          : isRunning(e)
            ? "在跑，等回复"
            : e.status === "cancelled"
              ? "已取消"
              : "已投递";
  const btn =
    "q-op flex min-h-[48px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50";
  const entryRow = (e: QueueEntry, qi = 0) => (
    <li key={e.id} className={`q-row q-st-${e.status} py-2.5`} style={{ animationDelay: `${Math.min(qi, 8) * 45}ms` }}>
      <p className="flex flex-wrap items-baseline gap-x-2 text-[14px] leading-6">
        <span className="shrink-0 font-semibold text-[var(--text)]">{e.from} → {e.to}</span>
        <span
          className={`q-badge shrink-0 rounded-full px-2 py-0.5 text-[12px] font-semibold ${
            e.status === "failed" || e.status === "dead"
              ? "bg-[var(--accent-soft)] text-[var(--red)]"
              : e.status === "paused"
                ? "bg-[var(--surface-alt)] text-[var(--amber)]"
                : "bg-[var(--surface-alt)] text-[var(--dim)]"
          }`}
        >
          {statusWord(e)}
          {e.priority > 0 && (e.status === "queued" || e.status === "paused") ? " · 已插队" : ""}
        </span>
        <span className="shrink-0 tabular-nums text-[12px] text-[var(--faint)]">
          {listTimeLabel(e.createdAt)}{e.attempts > 0 ? ` · 第 ${e.attempts}/${e.maxAttempts} 次` : ""}
        </span>
      </p>
      <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{plainQueueStory(e).cause}。{plainQueueStory(e).progress}。</p>
      {e.error && (e.status === "failed" || e.status === "dead") && (
        <details className="mt-0.5">
          <summary className="flex min-h-[32px] cursor-pointer items-center text-[13px] text-[var(--dim)]">看技术原文</summary>
          <p className="text-[13px] leading-5 text-[var(--dim)]">{e.error}</p>
        </details>
      )}
      <div className="q-flow" style={{display:"flex",gap:4,alignItems:"center",marginTop:8}} aria-label={`投递状态：${statusWord(e)}`}>
        {(["提交","排队","投递","结果"] as const).map((stage,i)=>{const step=e.status==="queued"||e.status==="paused"?1:e.status==="sending"?2:3; return <span key={stage} className={`q-stage${i===step?" q-stage-now":""}${i<step?" q-stage-done":""}`} style={{flex:1,minWidth:0,display:"grid",gap:4,textAlign:"center",fontSize:11,color:i===step?"var(--text)":"var(--dim)"}}><span className="q-seg" style={{height:4,borderRadius:2,background:i<=step?(e.status==="failed"||e.status==="dead"?"var(--amber)":"var(--accent)"):"var(--border)",animationDelay:`${i*90}ms`}}/>{stage}</span>})}
      </div>
      {(["queued","paused","failed","dead"].includes(e.status))&&<button type="button" aria-label={`管理给${e.to}的消息`} onClick={()=>setQueueMenu(e.id)} className="q-more mt-2 text-[14px] text-[var(--accent)] min-h-[36px]">更多操作 ···</button>}
      {queueMenu===e.id&&<BottomSheet open title={`消息操作 · ${e.to}`} onClose={()=>setQueueMenu("")}><p className="text-sm text-[var(--dim)]">{statusWord(e)}</p>      <div className="mt-2 flex flex-wrap gap-2">
        {(e.status === "failed" || e.status === "dead") && (
          <>
            <button type="button" aria-label={`确认给${e.to}的消息已送到`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "confirmDelivered" })} className={btn}>
              已送到
            </button>
            <button type="button" aria-label={`重新发送给${e.to}的消息`} disabled={retry.isPending}
              onClick={() => retry.mutate(e.id)} className={btn}>
              {e.status === "dead" ? "死信重投" : "重新发送"}
            </button>
            <button type="button" aria-label={`丢弃给${e.to}的待核对消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "cancel" })} className={btn}>
              丢弃
            </button>
          </>
        )}
        {e.status === "queued" && (
          <>
            <button type="button" aria-label={`暂停给${e.to}的排队消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "pause" })} className={btn}>暂停</button>
            <button type="button" aria-label={`给${e.to}的消息插队提前`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "bump" })} className={btn}>插队</button>
            <button type="button" aria-label={`取消给${e.to}的排队消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "cancel" })} className={btn}>取消</button>
          </>
        )}
        {e.status === "paused" && (
          <>
            <button type="button" aria-label={`继续给${e.to}的已暂停消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "resume" })} className={btn}>继续</button>
            <button type="button" aria-label={`给${e.to}的已暂停消息插队`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "bump" })} className={btn}>插队</button>
            <button type="button" aria-label={`取消给${e.to}的已暂停消息`} disabled={op.isPending}
              onClick={() => op.mutate({ id: e.id, op: "cancel" })} className={btn}>取消</button>
          </>
        )}
      </div>{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}</BottomSheet>}

    </li>
  );
  return (
    <section aria-label="消息队列" className="q-board grp px-5 py-4">
      <p className="text-[17px] font-bold leading-6 text-[var(--text)]">派活消息送到没有</p>
      {queueQ.isPending ? (
        <p className="mt-1 text-[14px] text-[var(--dim)]">读取队列中…</p>
      ) : queueQ.isError ? (
        <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">
          队列暂无数据。
        </p>
      ) : (
        <>
          <p className="q-counts mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[14px] leading-6 tabular-nums text-[var(--dim)]">
            <span>在跑 <b className="text-[var(--text)]">{data?.running ?? 0}</b></span>
            <span>排队中 <b className="text-[var(--text)]">{data?.queued ?? 0}</b></span>
            <span>发送中 <b className="text-[var(--text)]">{data?.sending ?? 0}</b></span>
            <span>已送到 <b className="text-[var(--text)]">{data?.delivered ?? 0}</b></span>
            <span>已暂停 <b className="text-[var(--text)]">{data?.paused ?? 0}</b></span>
            <span>
              统筹核对中 <b>{(data?.needsCheck ?? 0) + (data?.dead ?? 0)}</b>
            </span>
          </p>
          {notice && <p role="status" className="mt-1 text-[14px] font-medium text-[var(--text)]">{notice}</p>}
          {error && <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">{error}</p>}
          <ApprovedTabs label="消息队列分类" value={queueTab} onChange={v=>{setQueueTab(v);setQueueMenu("");}} items={[{id:"active",label:`进行中 ${active.length}`},{id:"error",label:`异常 ${needsCheck.length+dead.length}`},{id:"history",label:`历史 ${history.length}`}]} />
          {queueTab==="active" && (active.length===0?<p className="py-4 text-sm text-[var(--dim)]">没有在跑或排队的消息。</p>:[...lanes.entries()].map(([to,list],li)=><div key={to} className="q-lane mt-2 border-t border-[var(--border)] pt-2" style={{animationDelay:`${Math.min(li,6)*60}ms`}}><p className="flex items-center gap-2">{botByCn.get(to)&&<Avatar name={botByCn.get(to)!.name} running={botByCn.get(to)!.running} size={32}/>}<b>{to}</b><span className="text-sm text-[var(--dim)]">{list.length} 条</span></p><ul className="q-pane grp-divide">{list.map(entryRow)}</ul></div>))}
          {queueTab==="error"&&<><p className="py-2 text-sm text-[var(--dim)]">统筹负责核对未确认投递的消息。{needsCheck.length+dead.length===0?"暂无异常。":"未确认前不当作成功。"}</p><ul className="q-pane grp-divide">{[...needsCheck,...dead].map(entryRow)}</ul></>}
          {queueTab==="history"&&<>{history.length===0?<p className="py-4 text-sm text-[var(--dim)]">暂无历史消息。</p>:<ul className="q-pane grp-divide">{history.map(entryRow)}</ul>}</>}

        </>
      )}
    </section>
  );
}

// 审批闭环卡：hook pending 卡可一键批（决策文件回写执行者），
// 归口默认统筹/频道负责人，我本人也能批，谁批留痕。原文不全
// （partial）绝不显批准；答不了的只给跳回命令，不拦截。
type ApprovalCard = ApiResponse<typeof api, "getApprovals">["cards"][number];
function ApprovalCards({ snap, chiefCn: chiefKey }: { snap: Snapshot; chiefCn: string }) {
  const { displayName } = usePrefsCtx();
  const chiefCn = displayName(chiefKey);
  const queryClient = useQueryClient();
  const { hidden: decidedHidden, decide: decideCard } = useDecisionsCtx();
  const [approverMode, setApproverMode] = useState<"me" | "lead">("me");
  const [error, setError] = useState(""); const [category,setCategory]=useState("all"); const [pending,setPending]=useState<Parameters<typeof api.decideApproval>[0]|null>(null);
  const [notice, setNotice] = useState("");
  const [answers, setAnswers] = useState<Record<string, Record<string, { selected: string[]; custom: string }>>>({});
  // 后果预览：碰到/聚焦处置按钮先展开「点了会怎样」，点选流程不变。
  const [preview, setPreview] = useState<Record<string, string>>({});
  const showPreview = (id: string, text: string) => setPreview((cur) => ({ ...cur, [id]: text }));
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const approvalsQ = useQuery({
    queryKey: ["approvals"],
    queryFn: () => api.getApprovals({}),
    refetchInterval: 10000,
    refetchIntervalInBackground: false,
  });
  const roomsQ = useQuery({
    queryKey: ["rooms"],
    queryFn: () => api.getRooms({}),
    refetchInterval: 20000,
    refetchIntervalInBackground: false,
  });
  const leads = (roomsQ.data?.rooms ?? [])
    .filter((r) => r.kind !== "single" && r.leadCn && r.leadCn !== chiefCn)
    .map((r) => ({ room: r.title, leadCn: r.leadCn }));
  const leadCn = leads[0]?.leadCn ?? chiefCn;
  const approver = approverMode === "me" ? "我" : leadCn;
  const decide = useMutation({
    mutationFn: (args: Parameters<typeof api.decideApproval>[0]) => api.decideApproval(args),
    onSuccess: (_r, args) => {
      setError("");
      setNotice(
        `已${args.kind === "allow" || args.kind === "approve_plan" ? "批准" : args.kind === "deny" ? "拒绝" : args.kind === "answer" ? "答题" : "退回继续规划"}（${args.approver}），结果已回写执行者。`,
      );
      queryClient.invalidateQueries({ queryKey: ["approvals"] });
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["decisions"] });
    },
    onError: (e) => {
      setNotice("");
      setError(`没批成：${e instanceof Error ? e.message : "服务异常"}。请重试。`);
    },
  });
  const hookCards = approvalsQ.data?.cards ?? [];
  const hookKeys = new Set(hookCards.map((c) => `${c.agent}|${c.summary}`));
  const sessionCards = snap.sessionsLive.waitingForYou.filter((w, i, arr) => {
    if (decidedHidden.has(`approval:${w.id}`)) return false;
    if (hookKeys.has(`${w.agent}|${w.text}`)) return false;
    // 同一个人同一件事只留一张, 不重复上屏
    return arr.findIndex((x) => x.agent === w.agent && x.text === w.text) === i;
  });
  const history = approvalsQ.data?.history ?? [];
  const kindWord = (k: string) =>
    k === "question" ? "提问" : k === "plan" ? "计划审批" : "权限审批";
  const primaryBtn =
    "approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50";
  const plainBtn =
    "approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50";
  const cardShell = (key: string, head: ReactNode, body: ReactNode) => (
    <li key={key} className="approve-card py-3">
      {head}
      {body}
    </li>
  );
  const renderHookCard = (c: ApprovalCard) => {
    const myAnswers = answers[c.id] ?? {};
    const reason = reasons[c.id] ?? "";
    const setAnswer = (q: string, patch: Partial<{ selected: string[]; custom: string }>) =>
      setAnswers((cur) => ({
        ...cur,
        [c.id]: {
          ...(cur[c.id] ?? {}),
          [q]: { selected: [], custom: "", ...(cur[c.id]?.[q] ?? {}), ...patch },
        },
      }));
    return cardShell(
      c.id,
      <p className="flex flex-wrap items-baseline gap-x-2 text-[15px] leading-6">
        <span className="shrink-0 font-semibold text-[var(--text)]">{sessionAgentLabel(c.agent)}</span>
        <span className="shrink-0 rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--accent)]">
          {kindWord(c.kind)}
        </span>
        <span className="text-[13px] text-[var(--dim)]">归口：{leadCn}（统筹/负责人）· 你也能批</span>
        {c.createdAtMs > 0 && (
          <span className="shrink-0 tabular-nums text-[12px] text-[var(--faint)]">
            {listTimeLabel(new Date(c.createdAtMs).toISOString())}
          </span>
        )}
      </p>,
      <>
        {(() => {
          const plain = plainApproval({ agent: sessionAgentLabel(c.agent), kind: c.kind, toolName: c.toolName, text: c.summary, leadCn });
          return (
            <>
              <p className="mt-1 text-[16px] font-semibold leading-6 text-[var(--text)]">{plain.title}</p>
              <p className="mt-0.5 text-[15px] leading-6 text-[var(--text)]">{plain.what}</p>
              <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{plain.why}</p>
            </>
          );
        })()}
        {c.detail && (
          <pre className="mt-1.5 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-[13px] leading-5 text-[var(--text)]">
            {c.detail}
          </pre>
        )}
        {c.cwd && <p className="mt-1 break-all text-[13px] leading-5 text-[var(--dim)]">目录：{c.cwd}</p>}
        {c.plan && (
          <div className="mt-1.5 max-h-56 overflow-auto rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5">
            <MarkdownText text={c.plan} />
          </div>
        )}
        {c.partial && (
          <p role="alert" className="mt-1.5 text-[14px] font-medium leading-6 text-[var(--red)]">
            这张卡原文不全，不能批准。只能拒绝，或跳回原会话看全文。
          </p>
        )}
        {c.kind === "question" && c.questions.map((q) => (
          <div key={q.question} className="mt-2.5">
            <p className="text-[15px] font-medium leading-6 text-[var(--text)]">{q.question}</p>
            <div className="mt-1.5 flex flex-wrap gap-2">
              {q.options.map((o) => {
                const on = (myAnswers[q.question]?.selected ?? []).includes(o);
                return (
                  <button
                    key={o}
                    type="button"
                    aria-pressed={on}
                    aria-label={`选「${o}」回答：${q.question}`}
                    onClick={() =>
                      setAnswer(q.question, {
                        selected: on
                          ? (myAnswers[q.question]?.selected ?? []).filter((x) => x !== o)
                          : [...(myAnswers[q.question]?.selected ?? []), o],
                      })
                    }
                    className={`approve-chip flex min-h-[48px] items-center rounded-full px-4 py-2 text-[14px] font-semibold ${
                      on ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
                    }`}
                  >
                    {o}
                  </button>
                );
              })}
            </div>
            <input
              type="text"
              aria-label={`补充回答：${q.question}`}
              placeholder="补充一句（可选）"
              value={myAnswers[q.question]?.custom ?? ""}
              onChange={(e) => setAnswer(q.question, { custom: e.target.value })}
              className="mt-2 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
            />
          </div>
        ))}
        {(c.kind !== "question" || c.partial) && (
          <input
            {...FIELDS.decideApproval.message}
            type="text"
            aria-label="拒绝或退回的理由（可选）"
            placeholder="拒绝/退回理由（可选，会带给执行者）"
            value={reason}
            onChange={(e) => setReasons((cur) => ({ ...cur, [c.id]: e.target.value }))}
            className="mt-2.5 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
        )}
        <div className="mt-2.5 flex flex-wrap gap-2">
          {c.kind === "permission" && !c.partial && (
            <button type="button" aria-label={`批准${sessionAgentLabel(c.agent)}的权限申请`} disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后立刻放行，他接着干。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后立刻放行，他接着干。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后立刻放行，他接着干。")}
              onClick={() => setPending({ cardId: c.id, kind: "allow", approver, message: "", answers: {}, partial: c.partial })}
              className={primaryBtn}>批准</button>
          )}
          {c.kind === "plan" && !c.partial && (
            <button type="button" aria-label="批准这个计划" disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后他按这个计划开工。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后他按这个计划开工。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后他按这个计划开工。")}
              onClick={() => setPending({ cardId: c.id, kind: "approve_plan", approver, message: "", answers: {}, partial: c.partial })}
              className={primaryBtn}>批准计划</button>
          )}
          {c.kind === "question" && !c.partial && (
            <button type="button" aria-label="提交答案" disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后答案回写给他，他按答案接着干。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后答案回写给他，他按答案接着干。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后答案回写给他，他按答案接着干。")}
              onClick={() => {
                const filled = Object.fromEntries(
                  c.questions.map((q) => [q.question, myAnswers[q.question] ?? { selected: [], custom: "" }]),
                );
                if (c.questions.some((q) => {
                  const a = filled[q.question];
                  return !a || (a.selected.length === 0 && !a.custom.trim());
                })) {
                  setError("每道题先选一个或补一句，再提交。");
                  return;
                }
                setPending({ cardId: c.id, kind: "answer", approver, message: "", answers: filled, partial: c.partial });
              }}
              className={primaryBtn}>提交答案</button>
          )}
          {c.kind === "plan" ? (
            <button type="button" aria-label="退回继续规划" disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后计划退回，他改完再交。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后计划退回，他改完再交。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后计划退回，他改完再交。")}
              onClick={() => setPending({ cardId: c.id, kind: "keep_planning", approver, message: reason, answers: {}, partial: c.partial })}
              className={plainBtn}>继续规划</button>
          ) : (
            <button type="button" aria-label={`拒绝${sessionAgentLabel(c.agent)}的申请`} disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后不放行，他换办法或等指示。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后不放行，他换办法或等指示。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后不放行，他换办法或等指示。")}
              onClick={() => setPending({ cardId: c.id, kind: "deny", approver, message: reason, answers: {}, partial: c.partial })}
              className={plainBtn}>拒绝</button>
          )}
        </div>
        <div className={`approve-consequence ${preview[c.id] ? "open" : ""}`} aria-live="polite">
          <div className="approve-consequence-inner">
            <p className="text-[13px] leading-5 text-[var(--dim)]">{preview[c.id] ?? ""}</p>
          </div>
        </div>
      </>,
    );
  };
  const total = hookCards.length + sessionCards.length; const matches=(k:string)=>category==="all"||category===k;
  return (
    <section aria-label="审批与提问" className="grp px-5 py-4">
      <p className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-[17px] font-bold leading-6 text-[var(--text)]">
          {total > 0 ? `${total} 件等批准/回答` : "没有等批准的"}
        </span>
        <span className="text-[13px] text-[var(--dim)]">
          你点一个选项就行 · 也可以交给{leadCn}定
        </span>
      </p>
      {leads.length > 0 && (
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          频道负责人：{leads.map((l) => `${l.room} ${l.leadCn}`).join(" · ")}
        </p>
      )}
      {approvalsQ.data?.hookInstalled === false && (
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          有些申请在这里还批不了, 卡上会写清交给谁, 不用你去别处找。
        </p>
      )}
      {total > 0 && (
        <div className="mt-2 flex gap-2" role="group" aria-label="谁来批">
          {([["me", "我自己批"], ["lead", `${leadCn}批`]] as const).map(([mode, label]) => (
            <button
              key={mode}
              type="button"
              aria-pressed={approverMode === mode}
              aria-label={`以${label}的名义处置`}
              onClick={() => setApproverMode(mode)}
              className={`approve-chip flex min-h-[48px] flex-1 items-center justify-center rounded-full px-4 py-2 text-[14px] font-semibold ${
                approverMode === mode ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      )}
      {notice && <p role="status" className="mt-2 text-[14px] font-medium text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="mt-2 text-[14px] text-[var(--red)]">{error}</p>}
      {approvalsQ.data?.error && (
        <p className="mt-1 text-[13px] leading-5 text-[var(--amber)]">{approvalsQ.data.error}</p>
      )}
      <ApprovedTabs label="审批分类" value={category} onChange={setCategory} items={[{id:"all",label:`全部 ${total}`},...[["permission","权限"],["plan","计划"],["question","提问"],["history","历史"]].map(([id,label])=>({id,label}))]}/>
      {category==="history"?null:total === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          现在没有会话等你批准或回答。有人申请权限、提问或交计划，这里会出现卡，你或{leadCn}都能批；超时没人批就交回原客户端，不擅自放行。
        </p>
      ) : (
        <ul className="grp-divide mt-1 border-t border-[var(--border)]">
          {hookCards.filter(c=>matches(c.kind)).map(renderHookCard)}
          {sessionCards.filter(w=>matches(w.kind)).map((w, i) => {
            const plain = plainApproval({
              agent: sessionAgentLabel(w.agent),
              kind: w.kind,
              text: `${w.title} ${w.text}`,
              leadCn,
            });
            return cardShell(
              w.id || `session-${i}`,
              <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
                {plain.title}
              </p>,
              <>
                <p className="mt-1 text-[15px] leading-6 text-[var(--text)]">{plain.what}</p>
                <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{plain.why}</p>
                {w.questions.map((q) => (
                  <p key={q.question} className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
                    他问的是：{q.question}
                    {q.options.length > 0 ? `（备选：${q.options.join(" / ")}）` : ""}
                  </p>
                ))}
                <div className="mt-2.5 flex flex-col gap-2">
                  {plain.options.map((o, oi) => (
                    <button
                      key={o.label}
                      type="button"
                      aria-label={`${o.label}：${o.effect}`}
                      onClick={() =>
                        void decideCard({
                          key: `approval:${w.id}`,
                          title: plain.title,
                          option: o.label,
                          messageText: `审批处置：${plain.title}。我选「${o.label}」（${o.effect}）。请按这个处置并回写执行者；原文：${w.text || w.title}`,
                        }).catch((e: unknown) =>
                          setError(`没记上：${e instanceof Error ? e.message : "服务异常"}。卡还在。`),
                        )
                      }
                      className={`approve-opt flex min-h-[52px] flex-col items-start justify-center rounded-2xl px-4 py-2 text-left ${oi === 0 ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"}`}
                    >
                      <span className="text-[15px] font-semibold leading-5">{o.label}</span>
                      <span className={`approve-effect text-[13px] leading-5 ${oi === 0 ? "opacity-80" : "text-[var(--dim)]"}`}>{o.effect}</span>
                    </button>
                  ))}
                </div>
                <details className="approve-raw mt-2">
                  <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-medium text-[var(--dim)]">
                    看原文（不用看也能批）
                  </summary>
                  <div className="rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-[13px] leading-5 text-[var(--text)]">
                    {(w.text || w.title) && <p className="break-all">{w.text || w.title}</p>}
                    {w.plan && <MarkdownText text={w.plan} />}
                    {w.answerHow && <p className="mt-1 break-all text-[var(--dim)]">{w.answerHow}</p>}
                    {w.jumpCommand && <p className="mt-1 break-all text-[var(--dim)]">跳回原会话：{w.jumpCommand}{w.cwd ? `（目录 ${w.cwd}）` : ""}</p>}
                  </div>
                </details>
              </>,
            );
          })}
        </ul>
      )}
      {(category==="history"||category==="all")&&history.length > 0 && (
        <div className="mt-2 border-t border-[var(--border)] pt-2">
          <p className="text-[14px] font-semibold text-[var(--text)]">最近批过的</p>
          <ul className="mt-1 space-y-1">
            {history.map((h) => (
              <li key={h.id} className="flex flex-wrap gap-x-2 text-[13px] leading-5 text-[var(--dim)]">
                <span className="font-medium text-[var(--text)]">{sessionAgentLabel(h.agent)}</span>
                <span className="min-w-0 flex-1">{h.summary || kindWord(h.kind)}</span>
                <span>
                  {h.decisionKind === "allow" || h.decisionKind === "approve_plan"
                    ? "已批准"
                    : h.decisionKind === "deny"
                      ? "已拒绝"
                      : h.decisionKind === "answer"
                        ? "已答题"
                        : h.decisionKind === "keep_planning"
                          ? "退回规划"
                          : h.decisionKind
                            ? h.decisionKind
                            : "超时交回原客户端"}
                  {h.approver ? ` · ${h.approver}批` : ""}
                  {h.settledAtMs > 0 ? ` · ${listTimeLabel(new Date(h.settledAtMs).toISOString())}` : ""}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
      <BottomSheet open={!!pending} title="核对审批决定" onClose={()=>{if(!decide.isPending)setPending(null)}}>{pending&&<div className="space-y-3"><DetailLine label="审批人" value={pending.approver}/><DetailLine label="操作" value={pending.kind}/><p className="whitespace-pre-wrap break-words">{hookCards.find(c=>c.id===pending.cardId)?.summary||"原申请已变化"}</p>{hookCards.find(c=>c.id===pending.cardId)?.detail&&<pre className="whitespace-pre-wrap break-all text-sm">{hookCards.find(c=>c.id===pending.cardId)?.detail}</pre>}{hookCards.find(c=>c.id===pending.cardId)?.plan&&<MarkdownText text={hookCards.find(c=>c.id===pending.cardId)!.plan}/>} {pending.message&&<p>{pending.message}</p>}{Object.entries<{selected:string[];custom:string}>(pending.answers||{}).map(([q,v])=><div key={q}><p>{q}</p><p className="text-sm">{v.selected.join("、")} {v.custom}</p></div>)}<button type="button" className={primaryBtn} disabled={decide.isPending||!hookCards.some(c=>c.id===pending.cardId&&(!c.partial||!["allow","approve_plan","answer"].includes(pending.kind)))} onClick={()=>{const args=pending;setPending(null);decide.mutate(args)}}>确认审批</button></div>}</BottomSheet>
    </section>
  );
}

// 例程管理（档案页内）：新建默认关、编辑、暂停/启用、删除、立即跑。
// 到点靠现有巡检派活，漏跑明标；时刻按北京时间。
type Routine = ApiResponse<typeof api, "getRoutines">["routines"][number];
function RoutinesSection({ botKey, botCn }: { botKey: string; botCn: string }) {
  const queryClient = useQueryClient();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(""); const [menu,setMenu]=useState("");
  const [form, setForm] = useState({
    title: "",
    instruction: "",
    scheduleKind: "daily" as "daily" | "weekly" | "interval",
    timeOfDay: "09:00",
    dayOfWeek: 1,
    intervalHours: 24,
    budget: "",
    enabled: false,
    resultTarget: "",
  });
  const routinesQ = useQuery({
    queryKey: ["routines", botKey],
    queryFn: () => api.getRoutines({ botKey }),
    refetchInterval: 20000,
    refetchIntervalInBackground: false,
  });
  const routines = routinesQ.data?.routines ?? [];
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["routines", botKey] });
  const save = useMutation({
    mutationFn: (id: string) =>
      api.saveRoutine({ id, botKey, botCn, ...form }),
    onSuccess: (r) => {
      setError("");
      setNotice(
        `存好了。${r.routine.enabled ? `下次 ${r.routine.nextRunAt ? listTimeLabel(r.routine.nextRunAt) : "未定"}（北京时间）` : "默认关着，开了才跑。"}`,
      );
      setEditing(null);
      invalidate();
    },
    onError: (e) => setError(`没存上：${e instanceof Error ? e.message : "服务异常"}。草稿还在。`),
  });
  const toggle = useMutation({
    mutationFn: (r: Routine) =>
      api.saveRoutine({
        id: r.id, botKey, botCn, title: r.title, instruction: r.instruction,
        scheduleKind: r.scheduleKind, timeOfDay: r.timeOfDay,
        dayOfWeek: r.dayOfWeek, intervalHours: r.intervalHours,
        budget: r.budget, enabled: !r.enabled, resultTarget: r.resultTarget,
      }),
    onSuccess: (r) => {
      setError("");
      setNotice(r.routine.enabled ? "开了，到点自动派活。" : "暂停了，不会再自动跑。");
      invalidate();
    },
    onError: (e) => setError(`没改成：${e instanceof Error ? e.message : "服务异常"}。`),
  });
  const del = useMutation({
    mutationFn: (id: string) => api.deleteRoutine({ id }),
    onSuccess: () => {
      setError("");
      setNotice("删掉了，不会再跑。");
      setConfirmDelete("");
      invalidate();
    },
    onError: (e) => setError(`没删掉：${e instanceof Error ? e.message : "服务异常"}。`),
  });
  const runNow = useMutation({
    mutationFn: (id: string) => api.runRoutineNow({ id }),
    onSuccess: (r) => {
      setError("");
      setNotice(`已派活：${r.routine.lastStatus || "等回报"}。`);
      invalidate();
    },
    onError: (e) => setError(`没派出去：${e instanceof Error ? e.message : "服务异常"}。`),
  });
  const scheduleWord = (r: Routine) =>
    r.scheduleKind === "daily"
      ? `每天 ${r.timeOfDay}`
      : r.scheduleKind === "weekly"
        ? `每周${"一二三四五六日"[r.dayOfWeek - 1] ?? ""} ${r.timeOfDay}`
        : `每 ${r.intervalHours} 小时`;
  const inputCls =
    "mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]";
  const btn =
    "flex min-h-[48px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50";
  const startEdit = (r: Routine | null) => {
    setError("");
    if (r) {
      setEditing(r.id);
      setForm({
        title: r.title, instruction: r.instruction,
        scheduleKind: r.scheduleKind, timeOfDay: r.timeOfDay,
        dayOfWeek: r.dayOfWeek, intervalHours: r.intervalHours,
        budget: r.budget, enabled: r.enabled, resultTarget: r.resultTarget,
      });
    } else {
      setEditing("new");
      setForm({
        title: "", instruction: "", scheduleKind: "daily", timeOfDay: "09:00",
        dayOfWeek: 1, intervalHours: 24, budget: "", enabled: false, resultTarget: "",
      });
    }
  };
  return (
    <section aria-label={`${botCn}的例程`} className="grp px-5 py-4 routine-sec">
      <p className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-[17px] font-semibold text-[var(--text)]">例程</span>
        <span className="text-[13px] text-[var(--dim)]">
          定时自动干活 · {routines.filter((r) => r.enabled).length} 条开着 / 共 {routines.length} 条
        </span>
      </p>
      {notice && <p role="status" className="mt-1 text-[14px] font-medium text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">{error}</p>}
      {routines.length === 0 && editing === null && (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          还没有例程。新建后开启才会运行。
        </p>
      )}
      {routines.length>0&&<div aria-label="例程计划时间分布" className="routine-timeline" style={{padding:"10px 0"}}><p className="wx3-meta">每日 / 每周固定时间（北京时间）；间隔例程在列表显示</p><div style={{display:"flex",justifyContent:"space-between",fontSize:11,color:"var(--dim)"}}>{[0,6,12,18,24].map(h=><span key={h}>{h}</span>)}</div>{routines.filter(r=>r.scheduleKind!=="interval"&&/^\d{2}:\d{2}$/.test(r.timeOfDay)).map(r=>{const [h,m]=r.timeOfDay.split(":").map(Number);return <div key={r.id} style={{display:"flex",alignItems:"center",gap:8}}><span style={{width:72,overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap",fontSize:12}}>{r.title}</span><span style={{position:"relative",height:18,flex:1,borderBottom:"1px solid var(--border)"}}><span title={scheduleWord(r)} style={{position:"absolute",left:`${Math.min(100,(h+m/60)/24*100)}%`,width:8,height:14,background:r.enabled?"var(--accent)":"var(--dim)",borderRadius:3}} className={`routine-marker${r.enabled?" routine-marker-on":""}`}/></span></div>;})}</div>}
      <ul className="grp-divide mt-1">
        {routines.map((r, ri) => (
          <li key={r.id} className="py-3 routine-row" style={{ animationDelay: `${Math.min(ri, 8) * 55}ms` }}>
            <p className="flex flex-wrap items-baseline gap-x-2 text-[15px] leading-6">
              <span className="font-semibold text-[var(--text)]">{r.title}</span>
              <span className={`routine-badge ${r.enabled ? "routine-badge-on" : "routine-badge-off"} rounded-full px-2 py-0.5 text-[12px] font-semibold ${r.enabled ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"}`}>
                {r.enabled ? "开着" : "关着"}
              </span>
              {r.missed && (
                <span className="routine-missed rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--red)]">
                  漏跑了，下次巡检补跑
                </span>
              )}
              <span className="text-[13px] tabular-nums text-[var(--dim)]">{scheduleWord(r)}（北京时间）</span>
            </p>
            <p className="one-line mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{r.instruction}</p>
            <p className="mt-0.5 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
              {r.budget ? `预算上限 ${r.budget} · ` : ""}
              {`结果去向 ${r.resultTarget === "profile" ? "档案页" : "聊天流标记"} · `}
              {r.enabled && r.nextRunAt ? `下次 ${listTimeLabel(r.nextRunAt)} · ` : ""}
              {r.lastRunAt ? `上次 ${listTimeLabel(r.lastRunAt)} · ` : "还没跑过 · "}
              跑了 {r.runCount} 次
              {r.lastStatus ? ` · ${r.lastStatus}` : ""}
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              <button type="button" aria-label={`${r.enabled ? "暂停" : "启用"}例程 ${r.title}`}
                disabled={toggle.isPending} onClick={() => toggle.mutate(r)} role="switch" aria-checked={r.enabled} className={`${btn} routine-btn routine-switch`}>
                {r.enabled ? "暂停" : "启用"}
              </button>
              <button type="button" aria-label={`管理例程 ${r.title}`} onClick={()=>setMenu(r.id)} className={`${btn} routine-btn`}>更多</button>
              {menu===r.id&&<HomeSubpage title={`管理例程 ${r.title}`} nested onClose={()=>{setMenu("");setConfirmDelete("");}}><div className="grp px-4 py-3 space-y-2"><p>{r.instruction}</p><p className="wx3-meta">{scheduleWord(r)}</p><button type="button" aria-label={`立即跑一次例程 ${r.title}`}
                disabled={runNow.isPending} onClick={() => runNow.mutate(r.id)} className={btn}>
                立即跑一次
              </button>
              <button type="button" aria-label={`编辑例程 ${r.title}`}
                onClick={() => {setMenu("");startEdit(r);}} className={btn}>编辑</button>
              {confirmDelete === r.id ? (
                <button type="button" aria-label={`确认删除例程 ${r.title}`}
                  disabled={del.isPending} onClick={() => del.mutate(r.id)}
                  className="flex min-h-[48px] items-center justify-center rounded-full bg-[var(--red)] px-4 py-2 text-[14px] font-semibold text-white disabled:opacity-50">
                  确认删除
                </button>
              ) : (
                <button type="button" aria-label={`删除例程 ${r.title}`}
                  onClick={() => setConfirmDelete(r.id)} className={btn}>删除</button>
              )}</div></HomeSubpage>}
            </div>
          </li>
        ))}
      </ul>
      {editing !== null ? (
        <HomeSubpage title={editing==="new"?"新建例程":"编辑例程"} nested onClose={()=>setEditing(null)}><div className="grp px-4 py-3">
          <p className="text-[15px] font-semibold text-[var(--text)]">
            {editing === "new" ? "新建例程（默认关）" : "编辑例程"}
          </p>
          <label className="mt-2 block text-sm text-[var(--dim)]">
            名字
            <input {...FIELDS.saveRoutine.title} type="text" aria-label="例程名字"
              placeholder="比如：每天早上查余额" value={form.title}
              onChange={(e) => setForm({ ...form, title: e.target.value })} className={inputCls} />
          </label>
          <label className="mt-2 block text-sm text-[var(--dim)]">
            要做的事
            <textarea {...FIELDS.saveRoutine.instruction} aria-label="例程要做的事" rows={3}
              placeholder="到点派给他的活，写清做什么、交什么" value={form.instruction}
              onChange={(e) => setForm({ ...form, instruction: e.target.value })}
              className="mt-1 w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
          </label>
          <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label="例程节奏">
            {([["daily", "每天"], ["weekly", "每周"], ["interval", "每几小时"]] as const).map(([kind, label]) => (
              <button key={kind} type="button" aria-pressed={form.scheduleKind === kind}
                aria-label={`例程节奏：${label}`}
                onClick={() => setForm({ ...form, scheduleKind: kind })}
                className={`routine-chip flex min-h-[48px] flex-1 items-center justify-center rounded-full px-4 py-2 text-[14px] font-semibold ${
                  form.scheduleKind === kind ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}>
                {label}
              </button>
            ))}
          </div>
          {form.scheduleKind !== "interval" ? (
            <div className="mt-2 flex flex-wrap gap-2">
              {form.scheduleKind === "weekly" && (
                <label className="min-w-[120px] flex-1 text-sm text-[var(--dim)]">
                  星期
                  <select aria-label="例程星期" value={form.dayOfWeek}
                    onChange={(e) => setForm({ ...form, dayOfWeek: Number(e.target.value) })}
                    className={inputCls}>
                    {[1, 2, 3, 4, 5, 6, 7].map((d) => (
                      <option key={d} value={d}>周{"一二三四五六日"[d - 1]}</option>
                    ))}
                  </select>
                </label>
              )}
              <label className="min-w-[140px] flex-1 text-sm text-[var(--dim)]">
                时刻（北京时间）
                <input type="time" aria-label="例程时刻" value={form.timeOfDay}
                  onChange={(e) => setForm({ ...form, timeOfDay: e.target.value })} className={inputCls} />
              </label>
            </div>
          ) : (
            <label className="mt-2 block text-sm text-[var(--dim)]">
              每几小时
              <input {...FIELDS.saveRoutine.intervalHours} type="number" aria-label="例程间隔小时"
                value={form.intervalHours}
                onChange={(e) => setForm({ ...form, intervalHours: Math.max(1, Number(e.target.value) || 1) })}
                className={inputCls} />
            </label>
          )}
          <label className="mt-2 block text-sm text-[var(--dim)]">
            预算上限（写进派活指令，超了停并明说）
            <input {...FIELDS.saveRoutine.budget} type="text" aria-label="例程预算上限与单日封顶"
              placeholder="预算上限+单日封顶，如：单次最多 $1、单日封顶 $2，或只用免费模型" value={form.budget}
              onChange={(e) => setForm({ ...form, budget: e.target.value })} className={inputCls} />
            <select aria-label="例程结果去向" value={form.resultTarget}
              onChange={(e) => setForm({ ...form, resultTarget: e.target.value })} className={inputCls}>
              <option value="">结果去向：聊天流留标记</option>
              <option value="profile">结果去向：只进档案页</option>
            </select>
            <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">执行在聊天流留标记；队员不在时派活会提示失败。</p>
          </label>
          <label className="mt-3 flex min-h-[48px] items-center gap-3 text-[15px] text-[var(--text)]">
            <input type="checkbox" aria-label="保存后立即启用例程" checked={form.enabled}
              onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
              className="h-6 w-6 shrink-0" />
            保存后立即启用（不勾就是关着）
          </label>
          <div className="mt-2 flex gap-2">
            <button type="button" aria-label="保存例程" disabled={save.isPending}
              onClick={() => {
                if (!form.title.trim() || !form.instruction.trim()) {
                  setError("名字和要做的事都得写。");
                  return;
                }
                save.mutate(editing === "new" ? `routine-${botKey}-${Date.now()}`.slice(0, 120) : editing);
              }}
              className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50">
              保存例程
            </button>
            <button type="button" aria-label="取消编辑例程" onClick={() => setEditing(null)} className={btn}>
              取消
            </button>
          </div>
        </div></HomeSubpage>
      ) : (
        <button type="button" aria-label={`给${botCn}新建例程`} onClick={() => startEdit(null)}
          className="routine-new mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)]">
          新建例程
        </button>
      )}
    </section>
  );
}

// 队员档案页：真头像原样，状态/集群/等级分数勋章，职责与常驻指令
// 可编辑落盘，模型/思考/备用/线路/技能/记忆改了即改派活口径
// （服务端把档案写进派活指令；备用模型先登记不自动切）。
// 用户批准的十项呈现替换：复用原有页面、图标、业务接口和主题。
function ApprovedTabs({ label, items, value, onChange }: {label:string; items:{id:string;label:string}[];value:string;onChange:(id:string)=>void}) {
  return <div role="group" aria-label={label} style={{display:"flex", overflowX:"auto", gap:12, borderBottom:"1px solid var(--border)", background:"var(--surface)", padding:"0 8px"}}>{items.map(item=><button key={item.id} type="button" aria-pressed={value===item.id} onClick={()=>onChange(item.id)} style={{flex:"1 0 auto",minHeight:44,padding:"8px 4px",whiteSpace:"nowrap",fontSize:14,fontWeight:value===item.id?600:400,color:value===item.id?"var(--text)":"var(--dim)",borderBottom:`2px solid ${value===item.id?"var(--accent)":"transparent"}`}}>{item.label}</button>)}</div>;
}
function SharedApprovedView({label,initial,items}:{label:string;initial:string;items:{id:string;label:string;content:ReactNode}[]}){const [active,setActive]=useState(initial);return <div className="space-y-3"><ApprovedTabs label={label} value={active} onChange={setActive} items={items}/>{items.find(i=>i.id===active)?.content}</div>;}
function ApprovedDetail({ title, value, children }: {title:string;value?:string;children:ReactNode}) {
  const [open,setOpen]=useState(false);
  return <><HomePageRow title={title} value={value} onClick={()=>setOpen(true)}/>{open&&<HomeSubpage title={title} onClose={()=>setOpen(false)}>{children}</HomeSubpage>}</>;
}

function ProfilePage({
  bot,
  snap,
  chief,
  honor,
  awards,
  onSingle,
  onOpenTask,
  onGoTasks,
  onGoFiles,
  onRecords,
}: {
  bot: Bot;
  snap: Snapshot;
  chief: Bot | null;
  honor: HonorRow | undefined;
  awards: Award[];
  onSingle: (bot: Bot) => void;
  onOpenTask: (t: Task) => void;
  onGoTasks: () => void;
  onGoFiles: () => void;
  onRecords: () => void;
}) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const cn = displayName(bot.name);
  const isChief = bot.name === chief?.name;
  const profileQ = useQuery({
    queryKey: ["member-profile", bot.name],
    queryFn: () => api.getMemberProfile({ botKey: bot.name }),
  });
  const saved = profileQ.data?.profile;
  const [draft, setDraft] = useState<null | {
    duty: string; instructions: string; modelOverride: string;
    effortOverride: string; backupModel: string; routeNote: string;
    memoryOn: boolean; skills: string[];
  }>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [compressNotice, setCompressNotice] = useState("");
  const [profilePane, setProfilePane] = useState("");
  const cur = draft ?? {
    duty: saved?.duty ?? "",
    instructions: saved?.instructions ?? "",
    modelOverride: saved?.modelOverride ?? "",
    effortOverride: saved?.effortOverride ?? "",
    backupModel: saved?.backupModel ?? "",
    routeNote: saved?.routeNote ?? "",
    memoryOn: saved?.memoryOn ?? true,
    skills: saved?.skills ?? [],
  };
  const dirty =
    draft !== null &&
    JSON.stringify(draft) !==
      JSON.stringify({
        duty: saved?.duty ?? "", instructions: saved?.instructions ?? "",
        modelOverride: saved?.modelOverride ?? "",
        effortOverride: saved?.effortOverride ?? "",
        backupModel: saved?.backupModel ?? "",
        routeNote: saved?.routeNote ?? "",
        memoryOn: saved?.memoryOn ?? true, skills: saved?.skills ?? [],
      });
  const save = useMutation({
    mutationFn: () =>
      api.saveMemberProfile({
        botKey: bot.name,
        duty: cur.duty, instructions: cur.instructions,
        modelOverride: cur.modelOverride, effortOverride: cur.effortOverride,
        backupModel: cur.backupModel, routeNote: cur.routeNote,
        memoryOn: cur.memoryOn, skills: cur.skills,
        routines: saved?.routines ?? [],
      }),
    onSuccess: () => {
      setError("");
      setNotice("档案存好了，之后派活按这份档案交代。");
      setDraft(null);
      queryClient.invalidateQueries({ queryKey: ["member-profile", bot.name] });
    },
    onError: (e) => {
      setNotice("");
      setError(`没存上：${e instanceof Error ? e.message : "服务异常"}。改动还在页面上。`);
    },
  });
  const compress = useMutation({
    mutationFn: () =>
      api.requestContextCompress({
        botKey: bot.name, botCn: cn, platform: platformOf(bot.model, bot.name, bot.fn),
      }),
    onSuccess: (r) =>
      setCompressNotice(
        r.entry.status === "delivered"
          ? "压缩中，等他回报。"
          : "已排队，等投递。",
      ),
    onError: (e) =>
      setCompressNotice(`压缩指令没发出去：${e instanceof Error ? e.message : "服务异常"}。`),
  });
  const patch = (p: Partial<typeof cur>) => setDraft({ ...cur, ...p });
  const myTasks = snap.tasks.filter((t) => t.owner === bot.name);
  const myAwards = awards.filter((a) => a.botKey === bot.name);
  // 水位：优先 context-live 同平台最近会话的真上下文；没接上才退到
  // sessions-live 累计用量并明说不是当前上下文。没队员键，口径写清。
  const platform = platformOf(bot.model, bot.name, bot.fn).toLowerCase();
  const samePlatform = (agent: string) =>
    platform.includes(sessionAgentLabel(agent).toLowerCase()) ||
    sessionAgentLabel(agent).toLowerCase().includes(platform.split(" ")[0] ?? "");
  const waterContext = [...snap.contextLive.sessions.filter((s) => samePlatform(s.agent))].sort(
    (a, b) => (parseTime(b.lastActivityAt) ?? 0) - (parseTime(a.lastActivityAt) ?? 0),
  )[0];
  const platformSessions = snap.sessionsLive.sessions.filter((s) => samePlatform(s.agent));
  const waterSession = [...platformSessions].sort(
    (a, b) => (parseTime(b.lastActivityAt) ?? 0) - (parseTime(a.lastActivityAt) ?? 0),
  )[0];
  const inputCls =
    "mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]";
  const labelCls = "block text-sm text-[var(--dim)]";
  const statusWord = bot.running
    ? "在干活"
    : bot.stale
      ? "可能卡住"
      : bot.stopped
        ? "已停 · 旧记录"
        : "现在没在干活";
  return (
    <div className="wx-profile space-y-3">
      <section aria-label={`${cn}档案头`} className="grp px-5 py-4">
        <div className="flex items-center gap-4">
          <Avatar name={bot.name} running={bot.running} chief={isChief} size={72} />
          <div className="min-w-0 flex-1">
            <p className="flex flex-wrap items-baseline gap-x-2">
              <span className="text-[20px] font-bold leading-7 text-[var(--text)]">{cn}</span>
              {isChief && <span className="text-[13px] text-[var(--faint)]">总指挥</span>}
              {honor && (
                <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--accent)]">
                  <TierTag tier={honor.tier} /> · {honor.total} 分
                  {honor.autoMedals.length + honor.medals.length > 0
                    ? ` · ${honor.autoMedals.length + honor.medals.length} 章`
                    : ""}
                </span>
              )}
            </p>
            <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">
              {statusWord} · {fnLabel(bot.fn)}集群 · {platformTag(bot.model, bot.effort, bot.name, bot.fn)}
            </p>
            <p className="text-[13px] leading-5 tabular-nums text-[var(--dim)]">
              {bot.count} 条记录{bot.last ? ` · 最后活动 ${listTimeLabel(bot.last)}` : ""}
              {myTasks.length > 0 ? ` · 手上 ${myTasks.filter((t) => t.status !== "DONE").length} 件没做完` : ""}
            </p>
          </div>
        </div>
        {(bot.latest || bot.thinking) && (
          <p className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
            最新一句：{cleanRecordText(bot.thinking || bot.latest)}
          </p>
        )}
        <div className="wx-profile-links mt-3">
          <button type="button" aria-label={`给${cn}发消息`} onClick={() => onSingle(bot)}
            className="wx-profile-link wx-profile-primary">
            发消息
          </button>
          <button type="button" aria-label={`派活给${cn}`} onClick={() => onSingle(bot)}
            className="wx-profile-link">
            派活
          </button>
          <button type="button" aria-label={`看${cn}的任务`} onClick={() => setProfilePane("任务与奖惩")}
            className="wx-profile-link">
            看任务
          </button>
          <button type="button" aria-label="看工作区文件" onClick={onGoFiles}
            className="wx-profile-link">
            文件
          </button>
          <button type="button" onClick={onRecords} className="wx-profile-link">往来记录</button>
        </div>
      </section>

      <section className="grp grp-divide" aria-label="个人档案功能"><HomePageRow title="上下文水位" value={waterContext ? "同平台参考" : "未读到当前水位"} onClick={()=>setProfilePane("上下文水位")} /><HomePageRow title="档案配置" value={dirty ? "有未保存改动" : "职责、模型与技能"} onClick={()=>setProfilePane("档案配置")} /><HomePageRow title="定时例程" value={undefined} onClick={()=>setProfilePane("定时例程")} /><HomePageRow title="任务与奖惩" value={`${myTasks.length} 件任务${honor ? ` · ${honor.total} 分` : ""}`} onClick={()=>setProfilePane("任务与奖惩")} /></section>{profilePane==="上下文水位" && <HomeSubpage title={profilePane} onClose={()=>setProfilePane("")}><section className="grp px-4 py-3">
        {waterContext ? (
          <>
            <div className="mt-2">
              <ContextWaterLine s={waterContext} autoCompact={snap.contextLive.policy.autoCompact} reference />
            </div>
            <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
              同平台（{sessionAgentLabel(waterContext.agent)}）最近会话
              {waterContext.title ? `「${waterContext.title}」` : ""}的上下文。
            </p>
          </>
        ) : waterSession ? (
          <>
            <div className="mt-2">
              <WaterLine total={waterSession.tokens.total} />
            </div>
            <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
              上下文水位未连接。同平台（{sessionAgentLabel(waterSession.agent)}）最近会话
              {waterSession.title ? `「${waterSession.title}」` : ""}只有累计用量。
            </p>
          </>
        ) : (
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
            水位暂无数据。
          </p>
        )}
        <button type="button" aria-label={`一键压缩${cn}的上下文`} disabled={compress.isPending}
          onClick={() => compress.mutate()}
          className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50">
          一键压缩（发指令用他 CLI 自家压缩）
        </button>
        {compressNotice && (
          <p role="status" className="mt-2 text-[14px] leading-6 text-[var(--text)]">{compressNotice}</p>
        )}
      </section></HomeSubpage>}{profilePane==="档案配置" && <HomeSubpage title={profilePane} dirty={dirty} onClose={()=>setProfilePane("")}><section className="grp px-4 py-3">
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          改了存好，之后派活按这份档案。
        </p>
        {profileQ.isPending ? (
          <p className="mt-2 text-[14px] text-[var(--dim)]">读取档案中…</p>
        ) : (
          <div className="mt-3 space-y-3">
            <label className={labelCls}>
              职责（空着用「做{fnLabel(bot.fn)}这块」）
              <input {...FIELDS.saveMemberProfile.duty} type="text" aria-label={`${cn}的职责`}
                placeholder={`做${fnLabel(bot.fn)}这块`} value={cur.duty}
                onChange={(e) => patch({ duty: e.target.value })} className={inputCls} />
            </label>
            <label className={labelCls}>
              常驻指令（每次派活都带上）
              <textarea {...FIELDS.saveMemberProfile.instructions} aria-label={`${cn}的常驻指令`} rows={3}
                placeholder="比如：先报结论，证据带文件路径" value={cur.instructions}
                onChange={(e) => patch({ instructions: e.target.value })}
                className="mt-1 w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
            </label>
            <div className="flex flex-wrap gap-3">
              <label className={`${labelCls} min-w-[150px] flex-1`}>
                模型（记录里是 {modelText(bot.model)}）
                <input {...FIELDS.saveMemberProfile.modelOverride} type="text" aria-label={`${cn}的模型`}
                  placeholder={modelText(bot.model)} value={cur.modelOverride}
                  onChange={(e) => patch({ modelOverride: e.target.value })} className={inputCls} />
              </label>
              <label className={`${labelCls} min-w-[120px] flex-1`}>
                思考程度（记录里是 {effortText(bot.effort)}）
                <input {...FIELDS.saveMemberProfile.effortOverride} type="text" aria-label={`${cn}的思考程度`}
                  placeholder={effortText(bot.effort)} value={cur.effortOverride}
                  onChange={(e) => patch({ effortOverride: e.target.value })} className={inputCls} />
              </label>
            </div>
            <div className="flex flex-wrap gap-3">
              <label className={`${labelCls} min-w-[150px] flex-1`}>
                备用模型
                <input {...FIELDS.saveMemberProfile.backupModel} type="text" aria-label={`${cn}的备用模型`}
                  placeholder="主模型不行时换哪个" value={cur.backupModel}
                  onChange={(e) => patch({ backupModel: e.target.value })} className={inputCls} />
              </label>
              <label className={`${labelCls} min-w-[150px] flex-1`}>
                线路
                <input {...FIELDS.saveMemberProfile.routeNote} type="text" aria-label={`${cn}的线路`}
                  placeholder="比如：订阅快档 / 免费转发" value={cur.routeNote}
                  onChange={(e) => patch({ routeNote: e.target.value })} className={inputCls} />
              </label>
            </div>
            <label className="flex min-h-[48px] items-center gap-3 text-[15px] text-[var(--text)]">
              <input type="checkbox" aria-label={`${cn}的长期记忆开关`} checked={cur.memoryOn}
                onChange={(e) => patch({ memoryOn: e.target.checked })} className="h-6 w-6 shrink-0" />
              长期记忆{cur.memoryOn ? "开着（派活可引用）" : "关着（派活不引用长期记忆）"}
            </label>
            <div>
              <p className="text-sm text-[var(--dim)]">技能（点选，派活时交代）</p>
              <div className="mt-1.5 flex flex-wrap gap-2">
                {SKILLS.map((s) => {
                  const on = cur.skills.includes(s.cn);
                  return (
                    <button key={s.id} type="button" aria-pressed={on}
                      aria-label={`${on ? "去掉" : "加上"}技能 ${s.cn}`}
                      onClick={() =>
                        patch({
                          skills: on
                            ? cur.skills.filter((x) => x !== s.cn)
                            : [...cur.skills, s.cn],
                        })
                      }
                      className={`flex min-h-[48px] items-center rounded-full px-3.5 py-2 text-[13px] font-semibold ${
                        on ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
                      }`}>
                      {s.cn}
                    </button>
                  );
                })}
              </div>
            </div>
            {notice && <p role="status" className="text-[14px] font-medium text-[var(--text)]">{notice}</p>}
            {error && <p role="alert" className="text-[14px] text-[var(--red)]">{error}</p>}
            {dirty && (
              <button type="button" aria-label="保存档案" disabled={save.isPending}
                onClick={() => save.mutate()}
                className="flex min-h-[56px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)] disabled:opacity-50">
                保存档案
              </button>
            )}
          </div>
        )}
      </section></HomeSubpage>}{profilePane==="定时例程" && <HomeSubpage title={profilePane} onClose={()=>setProfilePane("")}><section className="grp px-4 py-3"><RoutinesSection botKey={bot.name} botCn={cn} /></section></HomeSubpage>}{profilePane==="任务与奖惩" && <HomeSubpage title={profilePane} onClose={()=>setProfilePane("")}><section className="grp px-4 py-3">
        {honor && (
          <p className="mt-1 text-[14px] leading-6 tabular-nums text-[var(--dim)]">
            <TierTag tier={honor.tier} /> · 总分 {honor.total}（交付 {honor.delivery} · 质量 {honor.quality} · 贡献 {honor.contribution} · 亲授 {honor.granted}）
          </p>
        )}
        {honor && (honor.autoMedals.length > 0 || honor.medals.length > 0) && (
          <p className="mt-1.5 flex flex-wrap gap-2">
            {honor.autoMedals.map((m) => (
              <span key={m.id} className="flex items-center gap-1.5 text-[13px] text-[var(--dim)]">
                <MedalCoin char={m.char} name={m.name} />{m.name}
              </span>
            ))}
            {honor.medals.map((a) => (
              <span key={a.id} className="flex items-center gap-1.5 text-[13px] text-[var(--dim)]">
                <MedalCoin char={grantMedalOf(a.medal)?.char ?? "章"} name={grantMedalOf(a.medal)?.name ?? "勋章"} granted />
                {grantMedalOf(a.medal)?.name ?? a.medal}
              </span>
            ))}
          </p>
        )}
        {myAwards.length > 0 ? (
          <ul className="grp-divide mt-2 border-t border-[var(--border)]">
            {myAwards.slice(0, 10).map((a) => (
              <li key={a.id} className="py-2 text-[14px] leading-6 text-[var(--dim)]">
                <span className="font-medium text-[var(--text)]">
                  {a.kind === "medal" ? grantMedalOf(a.medal)?.name ?? "勋章" : a.kind === "deduct" ? "扣分" : "加分"}
                  {a.points !== 0 ? ` ${a.points > 0 ? "+" : ""}${a.points} 分` : ""}
                </span>
                {a.reason ? ` · ${a.reason}` : ""}
                <span className="tabular-nums text-[var(--faint)]"> · {listTimeLabel(a.createdAt)}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">还没有亲授奖惩记录。</p>
        )}
        {myTasks.length > 0 && (
          <ul className="grp-divide mt-2 border-t border-[var(--border)]">
            {myTasks.map((t) => (
              <li key={t.id}>
                <button type="button" aria-label={`打开任务：${plainTaskTitle(t)}`}
                  onClick={() => {setProfilePane("");onOpenTask(t);}}
                  className="flex min-h-[52px] w-full flex-wrap items-center gap-x-2 py-2 text-left">
                  <StatusDot status={t.status} stale={false} />
                  <span className="min-w-0 flex-1 text-[15px] font-medium leading-6 text-[var(--text)]">
                    {plainTaskTitle(t)}
                  </span>
                  <span className="shrink-0 text-[13px] text-[var(--dim)]">{STATUS_LABEL[t.status]}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section></HomeSubpage>}
    </div>
  );
}

// 文件只读浏览（共享工作区）：进文件夹、返回上级、点文件预览。
// 服务端 realpath 限定在工作区内，没有写/删/改名。
function FilesPanel({ bots }: { bots: Bot[] }) {
  const [dir, setDir] = useState("");
  const [openPath, setOpenPath] = useState("");
  const [fileReview,setFileReview]=useState(false);
  const fileListRef = useRef<HTMLDivElement>(null);
  const filePreviewRef = useRef<HTMLElement>(null);
  const [lastFile, setLastFile] = useState("");
  const [fileQuery, setFileQuery] = useState("");
  const [fileKind, setFileKind] = useState<"all" | "dir" | "file">("all");
  const [pathCopied, setPathCopied] = useState<"" | "ok" | "fail">("");
  useEffect(() => { setFileQuery(""); setFileKind("all"); }, [dir]);
  useEffect(() => { if (openPath) filePreviewRef.current?.scrollIntoView({block:"start"}); else if (lastFile) { const rows = fileListRef.current?.querySelectorAll<HTMLButtonElement>("button[data-file-path]"); Array.from(rows ?? []).find(b => b.dataset.filePath === lastFile)?.scrollIntoView({block:"nearest"}); } }, [openPath, lastFile]);
  const listQ = useQuery({
    queryKey: ["work-files", dir],
    queryFn: () => api.listWorkFiles({ dir }),
  });
  const readQ = useQuery({
    queryKey: ["work-file", openPath],
    queryFn: () => api.readWorkFile({ path: openPath }),
    enabled: !!openPath,
  });
  const entries = listQ.data?.entries ?? [];
  const shownEntries = entries.filter((e) =>
    (fileKind === "all" || (fileKind === "dir" ? e.isDir : !e.isDir)) &&
    e.name.toLowerCase().includes(fileQuery.trim().toLowerCase()));
  const parent = dir.includes("/") ? dir.slice(0, dir.lastIndexOf("/")) : "";
  const sizeWord = (n: number) =>
    n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`;
  const file = readQ.data;
  const binaryLike =
    !!file?.text && (file.text.includes("�") || /\.(png|jpe?g|gif|webp|pdf|zip|db|sqlite|mp4|mp3)$/i.test(openPath));
  return (
    <div className="space-y-3">
      <div ref={fileListRef} hidden={!!openPath}><section aria-label="工作区文件" className="grp wx3-file-list">
        <div className="wx3-file-crumb"><span>工作区文件</span><span className="wx3-meta">只读</span></div><nav aria-label="文件目录" className="wx3-crumbs"><button type="button" onClick={() => {setDir("");setLastFile("");}}>根目录</button>{dir.split("/").filter(Boolean).map((part,i,parts)=><span key={i}> / <button type="button" onClick={()=>{setDir(parts.slice(0,i+1).join("/"));setLastFile("");}}>{part}</button></span>)}</nav>
        <div className="file-tools">
          <span className="file-tools-ico" aria-hidden="true"><Icon d={ICON.search} size={18} /></span>
          <input type="search" aria-label="在本目录找文件" placeholder="在本目录找文件" value={fileQuery}
            onChange={(e) => setFileQuery(e.target.value)} className="file-tools-input" />
          {fileQuery && (
            <button type="button" aria-label="清空文件搜索" onClick={() => setFileQuery("")} className="file-tools-clear">
              <Icon d={ICON.x} size={16} />
            </button>
          )}
        </div>
        <div className="file-chips" role="group" aria-label="按类型看文件">
          {([["all", "全部", entries.length], ["dir", "文件夹", entries.filter((e) => e.isDir).length], ["file", "文件", entries.filter((e) => !e.isDir).length]] as const).map(([k, label, n]) => (
            <button key={k} type="button" aria-pressed={fileKind === k} onClick={() => setFileKind(k)}
              className={`file-chip${fileKind === k ? " on" : ""}`}>{label}<span className="file-chip-n">{n}</span></button>
          ))}
          {(fileQuery || fileKind !== "all") && <span className="file-result-count" role="status">{shownEntries.length} / {entries.length} 项</span>}
        </div>
        {dir && (
          <button type="button" aria-label="返回上级目录"
            onClick={() => { setDir(parent); setOpenPath(""); }}
            className="wx3-back-row">
            ← 返回上级
          </button>
        )}
        {listQ.isPending ? (
          <p className="mt-2 text-[14px] text-[var(--dim)]">读取中…</p>
        ) : listQ.isError || listQ.data?.error ? (
          <div className="mt-2 space-y-1">
            <p role="alert" className="text-[14px] text-[var(--red)]">{listQ.data?.error || "文件列表读取失败，请重试。"}</p>
            <button type="button" onClick={() => void listQ.refetch()} disabled={listQ.isFetching} className="wx3-text-button w-full text-left disabled:opacity-50">
              {listQ.isFetching ? "正在重试…" : "重试读取"}
            </button>
          </div>
        ) : entries.length === 0 ? (
          <p className="mt-2 text-[14px] text-[var(--dim)]">这个目录是空的。</p>
        ) : shownEntries.length === 0 ? (
          <div className="file-empty">
            <p>没找到合条件的文件。</p>
            <button type="button" className="file-empty-clear" onClick={() => { setFileQuery(""); setFileKind("all"); }}>看全部</button>
          </div>
        ) : (
          <ul className="grp-divide mt-1">
            {shownEntries.map((e, i) => (
              <li key={e.path}>
                <button
                  type="button"
                  aria-label={e.isDir ? `打开文件夹 ${e.name}` : `预览文件 ${e.name}`}
                  data-file-path={e.path}
                  style={{ animationDelay: `${Math.min(i, 8) * 45}ms` }}
                  onClick={() => (e.isDir ? (setDir(e.path), setOpenPath(""), setLastFile("")) : (setLastFile(e.path), setOpenPath(e.path)))}
                  className="file-row file-row-in flex w-full items-center gap-3 text-left"
                >
                  <span className="type-tile file-tile" aria-hidden="true">
                    {e.isDir ? "夹" : (e.name.split(".").pop() || "文").slice(0, 3).toUpperCase()}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block break-all text-[15px] font-medium leading-6 text-[var(--text)]">{e.name}</span>
                    <span className="block text-[12px] tabular-nums text-[var(--dim)]">
                      {e.isDir ? "文件夹" : sizeWord(e.size)} · {listTimeLabel(new Date(e.mtimeMs).toISOString())}
                    </span>
                  </span>
                  <span className="file-chev shrink-0 text-[var(--faint)]"><Icon d={ICON.chevRight} size={16} /></span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section><section className="grp mt-3"><ApprovedDetail title="文件互发评审"><FileTransferSection bots={bots}/></ApprovedDetail></section></div>
      {openPath && (
        <section ref={filePreviewRef} aria-label="文件预览" className="grp wx3-file-preview file-preview-in"><button type="button" aria-label="关闭文件预览" onClick={() => setOpenPath("")} className="wx3-back-row file-back">‹ 返回文件列表</button>
          <div className="flex items-center gap-2"><p className="min-w-0 flex-1 break-all text-[16px] font-semibold leading-6 text-[var(--text)]">{openPath.split("/").pop() || openPath}</p><button type="button" aria-label="复制文件路径" className="file-copy-btn min-h-[48px] shrink-0 text-sm text-[var(--accent)]" onClick={async () => { try { await navigator.clipboard.writeText(openPath); setPathCopied("ok"); } catch { setPathCopied("fail"); } setTimeout(() => setPathCopied(""), 1800); }}>{pathCopied === "ok" ? "已复制 ✓" : pathCopied === "fail" ? "复制没成" : "复制路径"}</button><button type="button" aria-label="发给智能体评审" className="min-h-[48px] shrink-0 text-sm text-[var(--accent)]" onClick={()=>setFileReview(true)}>发起评审 ›</button></div>{fileReview&&<HomeSubpage title="文件评审" onClose={()=>setFileReview(false)}><FileTransferSection bots={bots} initialPath={openPath}/></HomeSubpage>}<details className="compact-detail"><summary>完整路径</summary><p className="break-all">{openPath}</p></details>
          {readQ.isPending ? (
            <p className="mt-1 text-[14px] text-[var(--dim)]">读取中…</p>
          ) : readQ.isError || file?.error ? (
            <p role="alert" className="mt-1 text-[14px] leading-6 text-[var(--red)]">{file?.error || "文件读取失败，请返回重试。"}</p>
          ) : binaryLike ? (
            <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
              二进制文件（{sizeWord(file?.size ?? 0)}），暂无预览。
            </p>
          ) : (
            <>
              <p className="mt-0.5 text-[13px] tabular-nums text-[var(--dim)]">
                {sizeWord(file?.size ?? 0)}{file?.truncated ? " · 太长，只显示前 60000 字" : ""}
              </p>
              <pre className="file-pre mt-2 max-h-[60dvh] overflow-auto whitespace-pre-wrap break-all rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[13px] leading-6 text-[var(--text)]">
                {file?.text ?? ""}
              </pre>
            </>
          )}

        </section>
      )}
    </div>
  );
}

// 浏览器只看面：多标签 + 地址栏 + 只读 iframe，操控后置明标。
// 被站点拦截（X-Frame-Options/CSP）时明说并给外部打开。
// 下方是浏览器任务真事件（browser-events.jsonl），等接管明标。
function BrowserPanel({ snap, bots }: { snap: Snapshot; bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const frameRef = useRef<HTMLIFrameElement | null>(null);
  const ctrlQ = useQuery({ queryKey: ["browser-control"], queryFn: () => api.getBrowserControl({}) });
  const [section,setSection]=useState("web"); const [authPending,setAuthPending]=useState<{name:string;grant:boolean}|null>(null);
  const [actor, setActor] = useState("我");
  const [grantName, setGrantName] = useState("");
  const [typeText, setTypeText] = useState("");
  const authorizedNames = ["我", "小总", ...(ctrlQ.data?.authorized.map((x) => x.name) ?? [])];
  const canControl = authorizedNames.includes(actor);
  const control = async (op: string, fn: (w: Window) => void) => {
    let ok = false; let detail = "";
    if (!canControl) { setNotice(`${actor} 未授权操控，只能看。先在下面授权名单里加上。`); return; }
    try {
      const w = frameRef.current?.contentWindow;
      if (!w) throw new Error("页面还没打开");
      fn(w); ok = true;
    } catch (e) {
      detail = "这个页面不能在控制台内操控，请外部打开。";
      setNotice(detail);
    }
    try {
      await api.recordBrowserOp({ id: `bop-${Date.now()}`, actor, op, detail: detail || (active?.url ?? ""), ok });
      await queryClient.invalidateQueries({ queryKey: ["browser-control"] });
      if (ok) setNotice(`${actor} 已${op}，留痕了。`);
    } catch (e) {
      setNotice(`操控留痕没成：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  const [tabs, setTabs] = useState<{ id: number; url: string }[]>([{ id: 1, url: "" }]);
  const [activeId, setActiveId] = useState(1);
  const [address, setAddress] = useState("");
  const [frameKey, setFrameKey] = useState(0);
  const [frameLoading, setFrameLoading] = useState(false);
  const [notice, setNotice] = useState("");
  const active = tabs.find((t) => t.id === activeId) ?? tabs[0];
  const go = () => {
    let url = address.trim();
    if (!url) {
      setNotice("先填地址。");
      return;
    }
    if (!/^https?:\/\//i.test(url)) url = `https://${url}`;
    try {
      new URL(url);
    } catch {
      setNotice("这个地址不像网址，检查一下。");
      return;
    }
    setNotice("");
    setTabs((cur) => cur.map((t) => (t.id === activeId ? { ...t, url } : t)));
    setFrameLoading(true);
    setFrameKey((k) => k + 1);
  };
  return (
    <div className="space-y-3">
      <section aria-label="浏览器只看面" className="grp bw-panel px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">浏览器</p>
        <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="浏览器标签">
          {tabs.map((t, i) => (
            <span key={t.id} className="flex items-center gap-1">
              <button type="button" aria-pressed={t.id === activeId}
                aria-label={`切换到标签 ${i + 1}${t.url ? `：${t.url}` : ""}`}
                onClick={() => { setActiveId(t.id); setAddress(t.url); setFrameLoading(!!t.url); }}
                className={`bw-tab flex min-h-[48px] max-w-[180px] items-center rounded-full px-4 py-2 text-[13px] font-semibold ${
                  t.id === activeId ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}>
                <span className="one-line">{t.url ? t.url.replace(/^https?:\/\//, "") : `标签 ${i + 1}`}</span>
              </button>
              {tabs.length > 1 && (
                <button type="button" aria-label={`关闭标签 ${i + 1}`}
                  onClick={() => {
                    const next = tabs.filter((x) => x.id !== t.id);
                    setTabs(next);
                    if (t.id === activeId && next[0]) {
                      setActiveId(next[0].id);
                      setAddress(next[0].url);
                    }
                  }}
                  className="bw-tab-close grid h-12 w-10 place-items-center rounded-full bg-[var(--surface-alt)] text-[var(--dim)]">
                  <Icon d={ICON.x} size={16} />
                </button>
              )}
            </span>
          ))}
          <button type="button" aria-label="新建浏览器标签"
            onClick={() => {
              const id = Date.now();
              setTabs((cur) => [...cur, { id, url: "" }]);
              setActiveId(id);
              setAddress("");
            }}
            className="bw-btn flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
            + 新标签
          </button>
        </div>
        <div className="mt-2 flex gap-2">
          <input type="url" inputMode="url" aria-label="浏览器地址栏" placeholder="填网址，比如 example.com"
            value={address} onChange={(e) => setAddress(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") go(); }}
            className="bw-addr min-h-[52px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
          <button type="button" aria-label="打开这个网址" onClick={go}
            className="bw-open flex min-h-[52px] shrink-0 items-center rounded-full bg-[var(--accent)] px-5 py-2.5 text-[15px] font-semibold text-[var(--on-accent)]">
            打开
          </button>
        </div>
        {notice && <p role="alert" className="bw-notice mt-2 text-[14px] text-[var(--red)]">{notice}</p>}
        {active?.url ? (
          <>
            <div className="mt-3 flex flex-wrap gap-2">
              <button type="button" aria-label="刷新当前页" aria-busy={frameLoading} onClick={() => { setFrameLoading(true); setFrameKey((k) => k + 1); }}
                className="bw-btn flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
                刷新
              </button>
              <a href={active.url} target="_blank" rel="noreferrer" aria-label="在外部打开当前页"
                className="bw-btn flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
                外部打开
              </a>
              <button type="button" aria-label="复制当前地址"
                onClick={() => {
                  void navigator.clipboard?.writeText(active.url)
                    .then(() => setNotice("地址复制好了。"))
                    .catch(() => setNotice("复制没成，长按地址栏手动复制。"));
                }}
                className="bw-btn flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
                复制地址
              </button>
            </div>
            {frameLoading && <div aria-hidden="true" className="bw-loadbar"><span /></div>}
            <iframe
              onLoad={() => setFrameLoading(false)}
              ref={frameRef}
              key={`${active.id}-${frameKey}`}
              title={`浏览器只看：${active.url}`}
              src={active.url}
              sandbox="allow-scripts allow-same-origin allow-forms allow-popups"
              className="bw-frame mt-3 h-[55dvh] w-full rounded-[24px] border border-[var(--border)] bg-white"
            />
            <p className="mt-1.5 text-[13px] leading-5 text-[var(--dim)]">
              白屏多半是站点不让内嵌，点外部打开看。页面里的点击输入不回传控制台。
            </p>
          </>
        ) : (
          <p className="mt-3 text-[14px] leading-6 text-[var(--dim)]">填个网址点打开，就能在这里看。</p>
        )}
        <div className="mt-3"><ApprovedTabs label="浏览器工作区" items={[{"id": "web", "label": "操控"}, {"id": "auth", "label": "授权"}, {"id": "ops", "label": "记录"}]} value={section} onChange={setSection}/><div className="mt-2 flex items-center gap-2 text-sm"><span className="min-w-0 flex-1 rounded-lg bg-[var(--surface-alt)] p-2">{actor} · {canControl?"已授权":"未授权"}</span><span aria-hidden="true">→</span><span className="min-w-0 flex-1 rounded-lg bg-[var(--surface-alt)] p-2">{active?.url?"网页已指定":"未打开网页"}</span></div><div hidden={section!=="web"}>        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          多标签、地址栏，能看能停。有些站点不让内嵌，会白屏——点外部打开。
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <select aria-label="谁在操控浏览器" value={actor} onChange={(e) => setActor(e.target.value)}
            className="bw-select min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
            <option value="我">我（我）</option>
            <option value="小总">小总（Muse）</option>
            {bots.map((b) => <option key={b.name} value={displayName(b.name)}>{displayName(b.name)}</option>)}
          </select>
          <span className="text-[13px] text-[var(--dim)]">{canControl ? `${actor} 已授权可操控` : `${actor} 未授权，只能看不能操控`}</span>
        </div>
        <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label="浏览器操控">
          <button type="button" aria-label="向上滚动当前页" onClick={() => void control("向上滚动", (w) => w.scrollBy(0, -400))}
            className="bw-btn min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">上滚</button>
          <button type="button" aria-label="向下滚动当前页" onClick={() => void control("向下滚动", (w) => w.scrollBy(0, 400))}
            className="bw-btn min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">下滚</button>
          <button type="button" aria-label="点按当前页中心" onClick={() => void control("点按中心", (w) => { const el = w.document.elementFromPoint(w.innerWidth / 2, w.innerHeight / 2) as HTMLElement | null; if (!el) throw new Error("中心没元素"); el.click(); })}
            className="bw-btn min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">点中心</button>
          <button type="button" aria-label="停止加载当前页" onClick={() => void control("停止加载", (w) => w.stop())}
            className="bw-btn min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">停</button>
        </div>
        <div className="mt-2 flex gap-2">
          <input aria-label="往当前页输入文字" value={typeText} onChange={(e) => setTypeText(e.target.value)}
            placeholder="输入/填表文字" {...FIELDS.recordBrowserOp.detail}
            className="bw-addr min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
          <button type="button" aria-label="把文字填进当前页焦点框"
            onClick={() => void control("输入填表", (w) => { const el = w.document.activeElement as HTMLInputElement | null; if (!el || !("value" in el)) throw new Error("当前页没有焦点输入框"); el.value = typeText; el.dispatchEvent(new Event("input", { bubbles: true })); })}
            className="min-h-[48px] shrink-0 rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">填入</button>
        </div>
        </div><div hidden={section!=="auth"} className="mt-3"><p className="text-sm text-[var(--dim)]">我、小总恒可；已授权 {(ctrlQ.data?.authorized.length??0)} 人</p>
          <div className="grp-divide">
            {(ctrlQ.data?.authorized ?? []).map((x) => (
              <div key={x.name} className="flex min-h-[48px] flex-wrap items-center gap-2 py-1">
                <span className="flex-1 text-[14px] text-[var(--text)]">{x.name}<span className="text-[13px] text-[var(--dim)]"> · {x.grantedBy} 授权</span></span>
                <button type="button" aria-label={`收回${x.name}的操控授权`}
                  onClick={()=>setAuthPending({name:x.name,grant:false})}
                  className="bw-btn min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--red)]">收回</button>
              </div>
            ))}
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <select aria-label="授权给谁操控" value={grantName} onChange={(e) => setGrantName(e.target.value)}
              className="bw-select min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
              <option value="">授权给…</option>
              {bots.map((b) => <option key={b.name} value={displayName(b.name)}>{displayName(b.name)}</option>)}
            </select>
            <button type="button" aria-label="确认授权操控"
              onClick={() => { if (!grantName) { setNotice("先选授权给谁。"); return; } setAuthPending({name:grantName,grant:true}); }}
              className="bw-open min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)]">授权</button>
          </div>
</div><div hidden={section!=="ops"}>{(ctrlQ.data?.ops.length ?? 0) > 0 ? (
            <div className="grp-divide mt-2">
              {(ctrlQ.data?.ops ?? []).map((o) => (
                <p key={o.id} className="bw-op-row py-1.5 text-[13px] leading-5 text-[var(--dim)]">
                  {clockText(o.createdAt)} · {o.actor} {o.op} · {o.ok ? "成了" : "没成"}
                </p>
              ))}
            </div>
          ) : <p className="py-3 text-sm text-[var(--dim)]">暂无操作记录</p>}</div></div>
      </section>
      <BottomSheet open={!!authPending} title="核对浏览器权限" onClose={()=>setAuthPending(null)}>{authPending&&<div className="space-y-3 py-3"><DetailLine label="操作者" value={actor}/><DetailLine label="对象" value={authPending.name}/><DetailLine label="变更" value={authPending.grant?"授予操控权限":"收回操控权限"}/><p className="text-sm text-[var(--dim)]">保留原有服务端授权检查和同源限制。</p><button className="min-h-[48px] w-full rounded-xl bg-[var(--accent)] text-[var(--on-accent)]" onClick={()=>{const a=authPending;setAuthPending(null);void api.setBrowserAuth({...a,grantedBy:actor}).then(()=>queryClient.invalidateQueries({queryKey:["browser-control"]})).catch(e=>setNotice(e instanceof Error?e.message:"授权未完成"))}}>确认变更</button></div>}</BottomSheet>
      <ScreenshotAsk bots={bots} />
      <section aria-label="浏览器任务事件" className="grp bw-replay px-4 py-3">
        <p className="mb-3 text-[17px] font-semibold text-[var(--text)]">浏览器任务回放</p>
        <BrowserExecutionReplay events={snap.browserEvents}/>
      </section>
    </div>
  );
}

// ACP 统一接入面：逐家入口实测（--version 探针），协议本身未通明标，
// 现行 argv 适配继续用，不推倒。未接入本控制台的平台停用不测。
const ACP_PROVIDERS: { id: string; name: string; note: string }[] = [
  { id: "claude-code", name: "Claude Code", note: "现行 argv 适配在用" },
  { id: "codex", name: "Codex CLI", note: "现行 argv 适配在用" },
  { id: "opencode", name: "OpenCode", note: "现行 argv 适配在用" },
  { id: "qoder", name: "Qoder 国际版", note: "现行 argv 适配在用" },
  { id: "qoder-cn", name: "Qoder CN", note: "现行 argv 适配在用" },
  { id: "zcode", name: "ZCode", note: "现行 argv 适配在用" },
  { id: "minimax", name: "MiniMax Code", note: "现行 argv 适配在用" },
  { id: "gemini", name: "Gemini CLI", note: "现行 argv 适配在用" },
  { id: "muse", name: "Muse", note: "总指挥本机，无本地 CLI 入口探针" },
  { id: "deepseek", name: "DeepSeek", note: "经 OpenCode 用，无独立入口" },
  { id: "glm", name: "GLM API", note: "API 接入，无本地入口" },
  { id: "today", name: "Today", note: "网页/App，无 CLI/API" },
  { id: "orca", name: "Orca", note: "编排服务，按需启停" },
  { id: "antigravity", name: "谷歌反重力", note: "未启用" },
];
function AcpPanel({ snap }: { snap: Snapshot }) {
  const [tab,setTab]=useState("status"); const [selected,setSelected]=useState(""); const [tested,setTested]=useState(false);
  const [prompt, setPrompt] = useState("");
  const [reply, setReply] = useState("");
  const [acpError, setAcpError] = useState("");
  const session = useMutation({
    mutationFn: (text: string) => api.acpSession({ prompt: text }),
    onSuccess: (r) => {
      setTested(r.ok);
      if (r.ok) {
        setAcpError("");
        setReply(
          r.streamedText +
            (r.permissionCards > 0
              ? `\n（${r.permissionCards} 张权限卡进了待我定，批了才继续）`
              : ""),
        );
      } else {
        setReply(r.streamedText);
        setAcpError(r.error || "ACP 会话没完成。");
      }
    },
    onError: (e) => {setTested(false);setAcpError(`没发成：${e instanceof Error ? e.message : "服务异常"}。`);},
  });
  const probeQ = useQuery({
    queryKey: ["acp-probe"],
    queryFn: () => api.acpProbe({}),
    staleTime: 60000,
  });
  const probed = new Map<string, ApiResponse<typeof api, "acpProbe">["providers"][number]>((probeQ.data?.providers ?? []).map((p) => [p.id, p]));
  const sessionsByAgent = new Map<string, number>(snap.sessionsLive.byAgent.map((b) => [b.agent, b.count]));
  return (
    <div className="space-y-3"><ApprovedTabs label="ACP 接入视图" value={tab} onChange={setTab} items={[{id:"status",label:"接入状态"},{id:"test",label:"会话测试"}]}/>
      <section aria-label="ACP 接入状态" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">ACP 统一接入</p>
        <p className="mt-1 text-[13px] tabular-nums text-[var(--dim)]">
          {probeQ.isPending
            ? "正在检测…"
            : probeQ.isError
              ? "暂无结果。"
              : `检测于 ${probeQ.data?.probedAt ? listTimeLabel(probeQ.data.probedAt) : "刚刚"}`}
        </p>
        {tab==="test"&&<><label className="mt-3 block text-[13px] text-[var(--dim)]">
          发一句给 OpenCode（ACP 真会话）
          <input
            aria-label="ACP 会话输入"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="比如：只回两个字：收到"
            className="mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
        </label>
        <button type="button" aria-label="发送 ACP 会话" disabled={session.isPending || !prompt.trim()}
          onClick={() => session.mutate(prompt.trim())}
          className="mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2 text-[14px] font-semibold text-[var(--on-accent)] disabled:opacity-50">
          {session.isPending ? "会话进行中…（权限卡去待我定批）" : "发送"}
        </button>
        {reply && (
          <p className="mt-2 whitespace-pre-wrap rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[14px] leading-6 text-[var(--text)]">
            {reply}
          </p>
        )}
        {acpError && <p role="alert" className="mt-2 text-[14px] text-[var(--red)]">{acpError}</p>}
        </>}{tab==="status"&&<><button type="button" aria-label="重新检测" disabled={probeQ.isFetching}
          onClick={() => void probeQ.refetch()}
          className="mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50">
          重新检测
        </button>
        <details className="wx4-disclosure"><summary>接入方式与限制<span aria-hidden="true">›</span></summary><div className="wx4-detail">        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          OpenCode 已连接；其余各家状态如下。
        </p>
</div></details></>}
      </section>
      {tab==="status"&&<section aria-label="各家入口" className="grp px-4 py-3"><div style={{display:"grid",gridTemplateColumns:"minmax(0,1fr) 80px 74px",gap:8,alignItems:"center"}}><b>平台</b><small>入口</small><small>协议</small>{ACP_PROVIDERS.map(p=>{const probe=probed.get(p.id);return <button key={p.id} type="button" onClick={()=>setSelected(p.id)} style={{gridColumn:"1 / -1",display:"grid",gridTemplateColumns:"minmax(0,1fr) 80px 74px",gap:8,textAlign:"left",minHeight:48,alignItems:"center",borderTop:"1px solid var(--border)"}}><span>{p.name}</span><small>{p.id==="antigravity"?"停用":probe?probe.found?"已发现":"未发现":"未测"}</small><small>{p.id==="opencode"&&tested?"本次成功":p.id==="antigravity"?"停用":p.id==="opencode"?"未连接":"未连接"}</small></button>;})}</div>{ACP_PROVIDERS.filter(p=>p.id===selected).map(p=><HomeSubpage key={p.id} title={p.name} onClose={()=>setSelected("")} nested><section className="grp px-4 py-3"><p>{p.note}</p><DetailLine label="入口版本" value={probed.get(p.id)?.version||"未知"}/><DetailLine label="会话数" value={String(sessionsByAgent.get(p.id)??"未记录")}/><DetailLine label="协议" value={p.id==="opencode"&&tested?"本次测试成功":p.id==="opencode"?"未连接":"未连接"}/></section></HomeSubpage>)}</section>}

    </div>
  );
}

// 技能落盘区（技能库页顶）：页面状态以文件为准，装/卸/启停真写文件，
// 变更留记录可回滚，刷新不回弹。不做市场、不外网自动装。
function SkillDiskSection() {
  const queryClient = useQueryClient();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [form, setForm] = useState({ slug: "", name: "", description: "", body: "" });
  const [confirmUninstall, setConfirmUninstall] = useState("");
  const [skillPane,setSkillPane]=useState("");
  const diskQ = useQuery({
    queryKey: ["skills-disk"],
    queryFn: () => api.getSkillsDisk({}),
    refetchInterval: 20000,
    refetchIntervalInBackground: false,
  });
  const op = useMutation({
    mutationFn: (args: Parameters<typeof api.skillOp>[0]) => api.skillOp(args),
    onSuccess: (r) => {
      setError("");
      setNotice(r.message);
      setConfirmUninstall("");
      queryClient.invalidateQueries({ queryKey: ["skills-disk"] });
    },
    onError: (e) => {
      setNotice("");
      setError(`没成：${e instanceof Error ? e.message : "服务异常"}。文件状态没变。`);
    },
  });
  const skills = diskQ.data?.skills ?? [];
  const history = diskQ.data?.history ?? [];
  const btn =
    "flex min-h-[48px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50";
  const inputCls =
    "mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]";
  return (
    <section aria-label="装新技能" className="grp px-5 py-4">
      <p className="text-[17px] font-semibold text-[var(--text)]">装新技能</p>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        启用、停用、卸下都在这里操作。
      </p>
      {notice && <p role="status" className="mt-1 text-[14px] font-medium text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">{error}</p>}
      {diskQ.isPending ? (
        <p className="mt-2 text-[14px] text-[var(--dim)]">读取技能目录中…</p>
      ) : diskQ.data?.error ? (
        <p role="alert" className="mt-2 text-[14px] text-[var(--red)]">{diskQ.data.error}</p>
      ) : skills.length === 0 ? (
        <p className="mt-2 text-[14px] text-[var(--dim)]">技能目录里还没有技能文件。</p>
      ) : (
        <ul className="grp-divide mt-1">
          {skills.map((s) => (
            <li key={s.slug} className="py-3">
              <p className="flex flex-wrap items-baseline gap-x-2">
                <span className="min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
                  {s.title || s.slug}
                </span>
                <span className={`shrink-0 rounded-full px-2.5 py-1 text-[12px] font-semibold ${
                  s.enabled ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"
                }`}>
                  {s.enabled ? "启用中" : "已停用"}
                </span>
              </p>
              {s.description && (
                <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{s.description}</p>
              )}
              <div className="mt-1 flex items-center gap-2"><button type="button" role="switch" aria-checked={s.enabled} aria-label={`切换技能 ${s.title || s.slug}`} disabled={op.isPending} onClick={()=>op.mutate({op:s.enabled?"disable":"enable",slug:s.slug,name:"",description:"",body:""})} style={{width:44,height:26,padding:3,borderRadius:15,background:s.enabled?"var(--accent)":"var(--border)",display:"flex",justifyContent:s.enabled?"flex-end":"flex-start",alignItems:"center"}}><span style={{width:20,height:20,borderRadius:"50%",background:"var(--surface)"}}/></button><button type="button" className="ml-auto min-h-[44px] text-sm text-[var(--accent)]" onClick={()=>{setConfirmUninstall("");setSkillPane(s.slug);}}>管理技能 ···</button></div>{skillPane===s.slug&&<HomeSubpage nested title={s.title||s.slug} onClose={()=>{setSkillPane("");setConfirmUninstall("");}}><section className="grp p-4"><p>{s.description}</p>              <div className="mt-2 flex flex-wrap gap-2">
                <button type="button" aria-label={`${s.enabled ? "停用" : "启用"}技能 ${s.title || s.slug}`}
                  disabled={op.isPending}
                  onClick={() => op.mutate({ op: s.enabled ? "disable" : "enable", slug: s.slug, name: "", description: "", body: "" })}
                  className={btn}>
                  {s.enabled ? "停用" : "启用"}
                </button>
                {s.hasBackup && (
                  <button type="button" aria-label={`回滚技能 ${s.title || s.slug} 到上一版`}
                    disabled={op.isPending}
                    onClick={() => op.mutate({ op: "rollback", slug: s.slug, name: "", description: "", body: "" })}
                    className={btn}>
                    回滚上一版
                  </button>
                )}
                {confirmUninstall === s.slug ? (
                  <button type="button" aria-label={`确认卸下技能 ${s.title || s.slug}`}
                    disabled={op.isPending}
                    onClick={() => op.mutate({ op: "uninstall", slug: s.slug, name: "", description: "", body: "" })}
                    className="flex min-h-[48px] items-center justify-center rounded-full bg-[var(--red)] px-4 py-2 text-[14px] font-semibold text-white disabled:opacity-50">
                    确认卸下
                  </button>
                ) : (
                  <button type="button" aria-label={`卸下技能 ${s.title || s.slug}`}
                    onClick={() => setConfirmUninstall(s.slug)} className={btn}>
                    卸下
                  </button>
                )}
              </div>
{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}</section></HomeSubpage>}
            </li>
          ))}
        </ul>
      )}
      <HomePageRow title="安装新技能" onClick={()=>setSkillPane("@install")}/>{skillPane==="@install"&&<HomeSubpage nested title="安装新技能" onClose={()=>setSkillPane("")}><section className="grp p-4">      <div className="mt-2 border-t border-[var(--border)] pt-3">
        <p className="text-[15px] font-semibold text-[var(--text)]">装一个新技能（真写文件）</p>
        <div className="mt-2 space-y-2">
          <label className="block text-sm text-[var(--dim)]">
            编号（小写字母/数字/-/_）
            <input {...FIELDS.skillOp.slug} type="text" aria-label="新技能编号"
              placeholder="比如 check-balance-first" value={form.slug}
              onChange={(e) => setForm({ ...form, slug: e.target.value })} className={inputCls} />
          </label>
          <label className="block text-sm text-[var(--dim)]">
            显示名
            <input {...FIELDS.skillOp.name} type="text" aria-label="新技能显示名"
              placeholder="比如：查账先行" value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })} className={inputCls} />
          </label>
          <label className="block text-sm text-[var(--dim)]">
            用途一句话（干什么、什么时候用）
            <input {...FIELDS.skillOp.description} type="text" aria-label="新技能用途"
              placeholder="查账时先看余额再决定派谁" value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })} className={inputCls} />
          </label>
          <label className="block text-sm text-[var(--dim)]">
            正文（步骤、规矩）
            <textarea {...FIELDS.skillOp.body} aria-label="新技能正文" rows={4}
              placeholder="把做法写清：先做什么、再做什么、什么不能做" value={form.body}
              onChange={(e) => setForm({ ...form, body: e.target.value })}
              className="mt-1 w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
          </label>
          <button type="button" aria-label="安装新技能到文件" disabled={op.isPending}
            onClick={() => {
              if (!/^[a-z0-9][a-z0-9_-]{1,63}$/.test(form.slug.trim())) {
                setError("编号只能用小写字母、数字、-、_，2–64 字。");
                return;
              }
              if (form.description.trim().length < 6) {
                setError("用途至少 6 个字，一句话说清。");
                return;
              }
              if (form.body.trim().length < 20) {
                setError("正文太短，至少 20 字，内容太短。");
                return;
              }
              op.mutate({ op: "install", slug: form.slug.trim(), name: form.name, description: form.description, body: form.body });
            }}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50">
            装上（写文件）
          </button>
        </div>
      </div>
{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}</section></HomeSubpage>}
      {history.length > 0 && (
        <div className="mt-3 border-t border-[var(--border)] pt-2">
          <p className="text-[14px] font-semibold text-[var(--text)]">变更记录</p>
          <ul className="mt-1 space-y-1">
            {history.slice(0, 10).map((h, i) => (
              <li key={`${h.ts}-${i}`} className="flex flex-wrap gap-x-2 text-[13px] leading-5 text-[var(--dim)]">
                <span className="tabular-nums">{h.ts ? listTimeLabel(h.ts) : ""}</span>
                <span className="font-medium text-[var(--text)]">{h.slug}</span>
                <span>{h.note || h.op}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

// 费用真账逐条 + 记账入口（费用页按人区内）：逐条加总与汇总一致，
// 订阅/免费记额度消耗不硬折钱，分不清归属进 unknown 不摊派。
function CostLedgerSection({ snap, initialDay="" }: { snap: Snapshot; initialDay?:string }) {
  const queryClient = useQueryClient();
  const [section,setSection]=useState("rows"); const [channel,setChannel]=useState("all"); const [whoFilter,setWhoFilter]=useState("all"); const [selectedRow,setSelectedRow]=useState<Snapshot["costLive"]["rows"][number]|null>(null); const [recordOpen,setRecordOpen]=useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [form, setForm] = useState({ who: "", model: "", channel: "metered" as "subscription" | "free" | "metered" | "preset", costUsd: "", taskId: "", note: "" });
  const live = snap.costLive;
  const record = useMutation({
    mutationFn: (args: Parameters<typeof api.recordCost>[0]) => api.recordCost(args),
    onSuccess: () => {
      setError("");
      setNotice("记上了。");
      queryClient.invalidateQueries({ queryKey: ["live"] });
    },
    onError: (e) => {
      setNotice("");
      setError(`没记上：${e instanceof Error ? e.message : "服务异常"}。`);
    },
  });
  const inputCls =
    "mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]";
  const [dayFilter,setDayFilter]=useState(initialDay);
  const rowDay=(ts:string)=>{const d=new Date(ts);return ts&&Number.isFinite(d.getTime())?`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,"0")}-${String(d.getDate()).padStart(2,"0")}`:"未知日期"};
  const baseRows=live.rows.map((r,i)=>({r,i})).filter(({r})=>(channel==="all"||r.channel===channel)&&(whoFilter==="all"||(r.who||"unknown")===whoFilter));
  const days=Array.from(new Set<string>(baseRows.map(({r})=>rowDay(r.ts)))).sort().map(day=>({day,sum:baseRows.filter(({r})=>rowDay(r.ts)===day).reduce((v,{r})=>v+r.usd,0)}));
  const filteredRows=baseRows.filter(({r})=>!dayFilter||rowDay(r.ts)===dayFilter);
  const aa = live.amountAccount;
  return (
    <div className="mt-3 border-t border-[var(--border)] pt-3">
      <ApprovedTabs label="费用流水" items={[{"id": "rows", "label": "流水"}, {"id": "est", "label": "摊销估算"}]} value={section} onChange={setSection}/><div hidden={section!=="est"}>{aa && aa.channels.length > 0 && (
        <div className="mb-3">
          <p className="text-[15px] font-semibold text-[var(--text)]">金额口径（摊销估算）</p>
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
            {aa.estimateNote || "订阅按月费摊销、按量按实价、免费记 0；估算不是实付。"}
          </p>
          <ul className="grp-divide mt-1">
            {aa.channels.map((c) => (
              <li key={c.label} className="flex flex-wrap items-baseline gap-x-2 py-2 text-[14px] leading-6">
                <span className="min-w-0 flex-1 text-[var(--text)]">{c.label}</span>
                <span className="tabular-nums font-medium text-[var(--text)]">
                  {(typeof c.amount !== "number" || !Number.isFinite(c.amount))
                    ? c.amountStatus || "待填"
                    : `${c.currency} ${c.amount.toFixed(2)}`}
                </span>
                <span className="w-full text-[13px] tabular-nums text-[var(--dim)]">
                  {c.rows} 行 · {fmtTokens(c.tokensTotal)} token
                  {c.creditsUsed !== null ? ` · ${c.creditsUsed} credits` : ""}
                  {c.missingConfig.length > 0 ? ` · 待填 ${c.missingConfig.join("/")}` : ""}
                </span>
              </li>
            ))}
          </ul>
          {Object.entries(aa.totalsByCurrency as Record<string, number>).length > 0 && (
            <p className="mt-1 text-[13px] tabular-nums text-[var(--dim)]">
              已算渠道合计（不同币种不相加）：
              {Object.entries(aa.totalsByCurrency as Record<string, number>)
                .map(([cur, v]) => `${cur} ${v.toFixed(2)}`)
                .join(" · ")}
            </p>
          )}
        </div>
      )}
      </div><div hidden={section!=="rows"}>
      <div className="flex items-center justify-between gap-2"><p className="text-[15px] font-semibold text-[var(--text)]">账单明细</p><button className="min-h-[44px] text-[var(--accent)]" onClick={()=>setRecordOpen(true)}>+ 记账</button></div>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        订阅和免费只记用量。记错了用负数冲正。
      </p>
      <div className="mt-3 flex flex-wrap gap-2"><select aria-label="流水渠道" value={channel} onChange={e=>{setChannel(e.target.value)}} className={inputCls}><option value="all">所有渠道</option>{[...new Set<string>(live.rows.map(r=>r.channel))].map(c=><option key={c} value={c}>{c||"未记录"}</option>)}</select><select aria-label="流水成员" value={whoFilter} onChange={e=>{setWhoFilter(e.target.value)}} className={inputCls}><option value="all">所有成员</option>{[...new Set<string>(live.rows.map(r=>r.who||"unknown"))].map(w=><option key={w} value={w}>{w==="unknown"?"归属不明":w}</option>)}</select></div>
      {days.length>0&&<div className="mt-3 space-y-2"><div className="flex justify-between gap-2 text-sm"><b>按日净额</b><button onClick={()=>setDayFilter("")} className="text-[var(--accent)] min-h-[44px]">{dayFilter?"清除日期筛选":"全部日期"}</button></div><div className="flex overflow-x-auto gap-2 pb-2">{days.map(d=><button key={d.day} aria-pressed={dayFilter===d.day} onClick={()=>setDayFilter(dayFilter===d.day?"":d.day)} className="flex min-w-[66px] flex-col items-center justify-end gap-1 rounded-lg border p-1" style={{borderColor:dayFilter===d.day?"var(--accent)":"var(--border)"}}><span className="text-xs tabular-nums">${d.sum.toFixed(2)}</span><span className="flex h-16 w-5 items-end rounded-sm bg-[var(--surface-alt)]"><span className="block w-full rounded-sm" style={{height:`${Math.abs(d.sum)/Math.max(.01,...days.map(x=>Math.abs(x.sum)))*100}%`,background:d.sum<0?"var(--red)":"var(--accent)"}}/></span><span className="text-xs">{d.day==="未知日期"?d.day:d.day.slice(5)}</span></button>)}</div><p className="text-xs text-[var(--dim)]">仅显示有记录的日期，负数为净冲正，未记录日期不补零。</p></div>}
      {dayFilter&&<p className="wx3-meta">日期：{dayFilter} <button type="button" className="min-h-[44px] underline" onClick={()=>setDayFilter("")}>清除日期</button></p>}<p className="mt-3 text-sm text-[var(--dim)]">当前筛选金额</p><div className="text-2xl font-semibold tabular-nums">{filteredRows.length?`$${filteredRows.reduce((v,{r})=>v+r.usd,0).toFixed(2)}`:"暂无匹配记录"}</div>
      <div className="grp-divide mt-2">{[...filteredRows].reverse().map(({r,i})=><button key={i} onClick={()=>setSelectedRow(r)} className="flex min-h-[52px] w-full items-center gap-2 py-2 text-left"><span className="min-w-0 flex-1"><b className="block break-words">{r.who||"归属不明"}</b><span className="text-sm text-[var(--dim)]">{r.model||"未记录模型"} · {r.channel||"未记录渠道"} · {r.ts?listTimeLabel(r.ts):"未知时间"}</span></span><span className="tabular-nums">${r.usd.toFixed(2)} ›</span></button>)}</div>
      {filteredRows.length===0&&<p className="text-sm text-[var(--dim)]">暂无匹配流水。</p>}
      <BottomSheet open={selectedRow!==null} title="账单详情" onClose={()=>setSelectedRow(null)}>{selectedRow!==null&&(()=>{const r=selectedRow;return <div className="space-y-3 py-3"><div className="text-3xl tabular-nums">${r.usd.toFixed(2)}</div>{[["成员",r.who],["模型",r.model],["渠道",r.channel],["时间",r.ts],["任务",r.taskId],["备注",r.note]].map(([k,v])=><DetailLine key={k} label={k} value={v||"未记录"}/>)}{r.usd>0&&<button className="min-h-[48px] text-[var(--accent)]" onClick={()=>{setForm({who:r.who||"",model:r.model||"",channel:["metered","subscription","free","preset"].includes(r.channel)?r.channel as typeof form.channel:"metered",costUsd:String(-r.usd),taskId:r.taskId||"",note:"冲正依据："});setSelectedRow(null);setRecordOpen(true)}}>准备负数冲正</button>}</div>})()}</BottomSheet>
      <BottomSheet open={recordOpen} title="新增账目 / 冲正" onClose={()=>setRecordOpen(false)}>
      <div className="mt-3 space-y-2">
        <div className="flex flex-wrap gap-2">
          <label className="min-w-[130px] flex-1 text-sm text-[var(--dim)]">
            队员中文名（分不清留空）
            <input {...FIELDS.recordCost.who} type="text" aria-label="记账队员" value={form.who}
              onChange={(e) => setForm({ ...form, who: e.target.value })} className={inputCls} />
          </label>
          <label className="min-w-[130px] flex-1 text-sm text-[var(--dim)]">
            模型
            <input {...FIELDS.recordCost.model} type="text" aria-label="记账模型" value={form.model}
              onChange={(e) => setForm({ ...form, model: e.target.value })} className={inputCls} />
          </label>
        </div>
        <div className="flex flex-wrap gap-2">
          <label className="min-w-[130px] flex-1 text-sm text-[var(--dim)]">
            渠道
            <select aria-label="记账渠道" value={form.channel}
              onChange={(e) => setForm({ ...form, channel: e.target.value as typeof form.channel })}
              className={inputCls}>
              <option value="metered">按量付费</option>
              <option value="subscription">订阅（记额度消耗）</option>
              <option value="free">免费（记额度消耗）</option>
              <option value="preset">预置钥匙</option>
            </select>
          </label>
          <label className="min-w-[130px] flex-1 text-sm text-[var(--dim)]">
            金额（美元，订阅/免费填 0 并在备注写额度）
            <input {...FIELDS.recordCost.costUsd} type="number" step="0.01" aria-label="记账金额" value={form.costUsd}
              onChange={(e) => setForm({ ...form, costUsd: e.target.value })} className={inputCls} />
          </label>
        </div>
        <div className="flex flex-wrap gap-2">
          <label className="min-w-[130px] flex-1 text-sm text-[var(--dim)]">
            任务（可空）
            <input {...FIELDS.recordCost.taskId} type="text" aria-label="记账任务" value={form.taskId}
              onChange={(e) => setForm({ ...form, taskId: e.target.value })} className={inputCls} />
          </label>
          <label className="min-w-[160px] flex-1 text-sm text-[var(--dim)]">
            备注（来源/口径）
            <input {...FIELDS.recordCost.note} type="text" aria-label="记账备注" value={form.note}
              placeholder="比如：查账余额差" onChange={(e) => setForm({ ...form, note: e.target.value })}
              className={inputCls} />
          </label>
        </div>
        {notice && <p role="status" className="text-[14px] font-medium text-[var(--text)]">{notice}</p>}
        {error && <p role="alert" className="text-[14px] text-[var(--red)]">{error}</p>}
        <button type="button" aria-label="记一笔" disabled={record.isPending}
          onClick={() => {
            const usd = Number(form.costUsd);
            if (form.costUsd.trim() === "" || !Number.isFinite(usd)) {
              setError("金额得填数字；订阅/免费填 0，额度写备注。");
              return;
            }
            record.mutate({
              who: form.who.trim(), model: form.model.trim(), channel: form.channel,
              costUsd: usd, taskId: form.taskId.trim(), note: form.note.trim(),
            });
          }}
          className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50">
          记一笔
        </button>
      </div>
    </BottomSheet></div></div>
  );
}

// ---------- reference pages: 更多网格 / 设置分组 / 站点列表 ----------
// Bottom big capsule search shared by the three pages （照截图）.
function BottomSearch({
  value,
  onChange,
  placeholder,
  label,
}: {
  value: string;
  onChange: (v: string) => void;
  placeholder: string;
  label: string;
}) {
  return (
    <div className="sticky bottom-3 z-10 mt-6">
      <div className="wx-bottom-search flex min-h-[48px] items-center gap-2 border border-[var(--border)] bg-[var(--surface)] py-1 pl-3 pr-1">
        <span className="shrink-0 text-[var(--text)]">
          <Icon d={ICON.search} size={22} />
        </span>
        <input
          type="text"
          inputMode="search"
          aria-label={label}
          placeholder={placeholder}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="min-w-0 flex-1 bg-transparent text-[16px] text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        {value ? (
          <button
            type="button"
            aria-label="清空搜索"
            onClick={() => onChange("")}
            className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--surface-alt)]"
          >
            <Icon d={ICON.x} size={18} />
          </button>
        ) : null}
      </div>
    </div>
  );
}

type MoreItem = {
  label: string;
  meta: string;
  icon: string;
  color: string;
  run: () => void;
  isGroup?: boolean;
};

// Retain the existing two-column grid. Group entries navigate, never expand in place.
// 2026-12-18 增补（只增加）：顶部搜索过滤 + 最近用过快捷行，卡片与网格原样。
const MORE_RECENT_KEY = "more-recent-v1";
function MorePage({ items }: { items: MoreItem[] }) {
  const [query, setQuery] = useState("");
  const [recent, setRecent] = useState<string[]>(() => {
    try {
      const raw = JSON.parse(localStorage.getItem(MORE_RECENT_KEY) ?? "[]");
      return Array.isArray(raw) ? raw.filter((x) => typeof x === "string") : [];
    } catch { return []; }
  });
  const runItem = (item: MoreItem) => {
    setRecent((prev) => {
      const next = [item.label, ...prev.filter((l) => l !== item.label)].slice(0, 6);
      try { localStorage.setItem(MORE_RECENT_KEY, JSON.stringify(next)); } catch { /* 存不下不挡打开 */ }
      return next;
    });
    item.run();
  };
  const q = query.trim().toLowerCase();
  const shown = q ? items.filter((it) => `${it.label} ${it.meta}`.toLowerCase().includes(q)) : items;
  const recentItems = q ? [] : recent.flatMap((l) => items.filter((it) => it.label === l));
  return <div>
    <div className="more-tools">
      <span aria-hidden="true" className="more-tools-ico"><Icon d={ICON.search} size={20} /></span>
      <input type="search" inputMode="search" aria-label="搜索功能" placeholder="搜索功能"
        value={query} onChange={(e) => setQuery(e.target.value)} className="more-search-input" />
      {query && <button type="button" aria-label="清空搜索" onClick={() => setQuery("")} className="more-search-clear">
        <Icon d={ICON.x} size={18} /></button>}
    </div>
    {recentItems.length > 0 && (
      <div className="more-recent" aria-label="最近用过">
        <span className="more-recent-label">最近用过</span>
        <span className="chips-scroll more-recent-chips">
          {recentItems.map((item) => (
            <button key={item.label} type="button" aria-label={`打开${item.label}`}
              onClick={() => runItem(item)} className="more-chip">
              <Icon d={item.icon} size={16} />{item.label}
            </button>
          ))}
        </span>
      </div>
    )}
    {q && <p role="status" className="more-result-count">找到 {shown.length} 个功能</p>}
    {shown.length === 0 ? (
      <div className="more-empty">
        <p>没有这个功能，换个词试试。</p>
        <button type="button" onClick={() => setQuery("")} className="more-empty-clear">清除搜索</button>
      </div>
    ) : <div className="more-grid">{shown.map((item, i) => (
    <button key={item.label} type="button" aria-label={`打开${item.label}`} onClick={() => runItem(item)}
      style={{ "--lc-i": i } as React.CSSProperties} className="more-card">
      <span className="more-card-top">
        <span aria-hidden="true" className="more-card-ico"><Icon d={item.icon} size={26} /></span>
        {item.isGroup && <span aria-hidden="true" className="more-card-chev">›</span>}
      </span>
      <span className="more-card-text">
        <span className="more-card-label">{item.label}</span>
        {item.meta && <span className="more-card-meta">{item.meta.split(/(\d[\d,.]*)/g).map((part, k) => /^\d/.test(part) ? <span key={k} className="more-card-num">{part}</span> : part)}</span>}
      </span>
    </button>
  ))}</div>}
  </div>;
}

type SettingsRow = {
  label: string;
  icon: string;
  meta?: string;
  sub?: string;
  run?: () => void;
};

// 设置：账户卡 + 自定义卡 + 分组大圆角卡列表，底部搜索设置胶囊（照截图）.
function SettingsPage({
  chiefKey,
  chiefCn,
  groups,
  query,
  setQuery,
  footer,
}: {
  chiefKey: string;
  chiefCn: string;
  groups: SettingsRow[][];
  query: string;
  setQuery: (v: string) => void;
  footer: string;
}) {
  const q = query.trim().toLowerCase();
  const match = (r: SettingsRow) =>
    !q || `${r.label} ${r.meta ?? ""} ${r.sub ?? ""}`.toLowerCase().includes(q);
  const shownGroups = groups
    .map((g) => g.filter(match))
    .filter((g) => g.length > 0);
  const row = (r: SettingsRow) => (
    <button
      key={r.label}
      disabled={!r.run}
      type="button"
      aria-label={r.label}
      onClick={r.run}
      className="settings-row flex w-full items-center text-left hover:bg-[var(--surface-alt)]"
    >
      <span className="s-ico">
        <Icon d={r.icon} size={21} />
      </span>
      <span className="min-w-0 flex-1">
        <span className="block text-[17px] leading-6 text-[var(--text)]">
          {r.label}
        </span>
        {r.sub && (
          <span className="block text-[14px] leading-5 text-[var(--dim)]">
            {r.sub}
          </span>
        )}
      </span>
      {r.meta && (
        <span className="s-meta shrink-0 text-[14.5px] tabular-nums text-[var(--dim)]">
          {r.meta}
        </span>
      )}
      {r.run && <span className="shrink-0 text-[var(--faint)]"><Icon d={ICON.chevRight} size={18} /></span>}
    </button>
  );
  return (
    <div className="wx3-settings space-y-3">
      {(!q || "账户 我".includes(q)) && (
        <div className="grp grp-divide">
          <div className="flex min-h-[62px] items-center gap-4 px-5 py-3">
            <Avatar name={chiefKey} chief size={34} />
            <span className="flex-1 text-[17px] text-[var(--text)]">账户</span>
            <span className="text-[15px] text-[var(--dim)]">我</span>
          </div>
          <div className="flex min-h-[62px] items-center gap-4 px-5 py-3">
            <span className="shrink-0 text-[var(--text)]">
              <Icon d={ICON.refresh} size={24} />
            </span>
            <span className="flex-1 text-[17px] text-[var(--text)]">总指挥</span>
            <span className="text-[15px] text-[var(--dim)]">{chiefCn}</span>
          </div>
        </div>
      )}
      {shownGroups.map((g, i) => (
        <div key={i} className="grp grp-divide">
          {g.map(row)}
        </div>
      ))}
      {shownGroups.length === 0 && q && (
        <p className="py-10 text-center text-[15px] text-[var(--dim)]">
          设置里没有这个，换个词试试。
        </p>
      )}
      <p className="px-2 text-[14px] leading-6 text-[var(--dim)]">{footer}</p>
      <BottomSearch
        value={query}
        onChange={setQuery}
        placeholder="搜索设置"
        label="搜索设置"
      />
    </div>
  );
}

// 站点：标题下分段（由你所有/与我共享），列表行缩略图+名字+状态，
// 底部搜索胶囊（照截图）。由你所有 = 六条线/仓；与我共享 = 集群工作区。
function SitesPage({
  snap,
  bots,
  fnOrder,
  tab,
  setTab,
  query,
  setQuery,
  open,
  setOpen,
  onTasks,
  onComposeLine,
  onOpenRoom,
}: {
  snap: Snapshot;
  bots: Bot[];
  fnOrder: string[];
  tab: "mine" | "shared";
  setTab: (t: "mine" | "shared") => void;
  query: string;
  setQuery: (v: string) => void;
  open: string;
  setOpen: (v: string) => void;
  onTasks: () => void;
  onComposeLine: (name: string) => void;
  onOpenRoom: (room: RoomRef) => void;
}) {
  const { displayName } = usePrefsCtx(); const [projectTab,setProjectTab]=useState("tasks");
  const q = query.trim().toLowerCase();
  const lineRows = LINES.map((line) => {
    const repo = line.gitKey
      ? snap.git.repos.find((r) => r.key === line.gitKey)
      : undefined;
    const tasks = snap.tasks.filter((t) => t.line === line.id);
    const done = tasks.filter((t) => t.status === "DONE").length;
    const running = tasks.filter((t) => t.status === "RUNNING").length;
    return { line, repo, tasks, done, running };
  }).filter(
    ({ line }) => !q || `${line.name} ${line.desc}`.toLowerCase().includes(q),
  );
  const extraRepos = snap.git.repos.filter(
    (r) => !LINES.some((l) => l.gitKey === r.key),
  );
  const clusters = clusterGroups(bots, fnOrder).filter(
    (c) => !q || fnLabel(c.fn).toLowerCase().includes(q),
  );
  const seg = (id: "mine" | "shared", label: string) => (
    <button
      key={id}
      type="button"
      aria-pressed={tab === id}
      aria-label={label}
      onClick={() => setTab(id)}
      className={`flex min-h-[52px] items-center rounded-full px-6 py-2.5 text-[17px] ${
        tab === id
          ? "bg-[var(--hover)] font-semibold text-[var(--text)]"
          : "font-medium text-[var(--dim)]"
      }`}
    >
      {label}
    </button>
  );
  return (
    <div>
      <div className="flex items-center gap-1" role="group" aria-label="站点分类">
        {seg("mine", "由你所有")}
        {seg("shared", "与我共享")}
      </div>
      {tab === "mine" ? (
        <div className="mt-4">
          {lineRows.map(({ line, repo, tasks, done, running }) => {
            const expanded = open === line.id;
            return (
              <div key={line.id} className="border-b border-[var(--border)]">
                <button
                  type="button"
                  aria-expanded={expanded}
                  aria-label={`${line.name}，${line.desc}`}
                  onClick={() => {setOpen(line.id);setProjectTab("tasks");}}
                  className="flex min-h-[76px] w-full items-center gap-4 px-1 py-3 text-left hover:bg-[var(--surface-alt)]"
                >
                  <span
                    aria-hidden="true"
                    className="grid h-[54px] w-[54px] shrink-0 place-items-center rounded-[16px] border border-[var(--border)] bg-[var(--surface-alt)] text-[20px] font-semibold text-[var(--text)]"
                  >
                    {line.name.slice(0, 1)}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="one-line block text-[17px] font-semibold leading-6 text-[var(--text)]">
                      {line.name}
                    </span>
                    <span className="one-line block text-[14px] leading-5 text-[var(--dim)]">
                      {tasks.length > 0
                        ? `${tasks.length} 件任务 · 做完 ${done} 件${running ? ` · ${running} 件在做` : ""}`
                        : line.desc}
                      {repo ? ` · ${gitShort(repo)}` : ""}
                    </span>
                  </span>
                  <span
                    aria-hidden="true"
                    className={`chevron shrink-0 text-[var(--faint)] ${expanded ? "open" : ""}`}
                  >
                    ›
                  </span>
                </button>
                {expanded && (
                  <HomeSubpage title={line.name} onClose={()=>setOpen("")}><section className="grp px-4 py-3 space-y-3"><p>{line.desc}</p><p className="text-xl font-semibold">{done} / {tasks.length} 件完成</p><div style={{height:8,borderRadius:4,background:"var(--surface-alt)",overflow:"hidden"}}><div style={{height:"100%",background:"var(--accent)",width:`${tasks.length?done/tasks.length*100:0}%`}}/></div><ApprovedTabs label="项目详情分类" value={projectTab} onChange={setProjectTab} items={[{id:"tasks",label:"任务"},{id:"repo",label:"仓库"},{id:"deploy",label:"部署与验收"}]}/>{projectTab==="tasks"&&<>{tasks.map(t=><DetailLine key={t.id} label={plainTaskTitle(t)} value={t.status}/>)}{!tasks.length&&<p className="wx3-meta">没有已关联任务</p>}</>}{projectTab==="repo"&&(repo?<><DetailLine label="仓库位置" value={repo.pathLabel}/><GitSection snap={{...snap,git:{...snap.git,repos:[repo]}}}/></>:<p>{line.gitNote||"还没登记 git 仓。"}</p>)}{projectTab==="deploy"&&<><DetailLine label="最近提交" value={repo?.lastCommit||"未记录"}/><p className="wx3-meta">暂无部署记录。</p>{tasks.filter(t=>t.status==="VERIFYING"||t.status==="FAILED").map(t=><details key={t.id}><summary>{plainTaskTitle(t)} · {t.status}</summary><p>{t.evidence||"暂无验收证据"}</p></details>)}</>}                    <div className="flex flex-wrap gap-2 pt-1">
                      <button
                        type="button"
                        onClick={()=>{setOpen("");onTasks();}}
                        className="flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-5 py-2.5 text-[15px] font-medium text-[var(--on-accent)]"
                      >
                        看这条线的任务
                      </button>
                      <button
                        type="button"
                        onClick={() => {setOpen("");onComposeLine(line.name);}}
                        className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-5 py-2.5 text-[15px] font-medium text-[var(--text)]"
                      >
                        跟总指挥说这个站点
                      </button>
                    </div>
</section></HomeSubpage>
                )}
              </div>
            );
          })}
          {extraRepos.map((repo) => (
            <div
              key={repo.key}
              className="flex min-h-[76px] items-center gap-4 border-b border-[var(--border)] px-1 py-3"
            >
              <span
                aria-hidden="true"
                className="grid h-[54px] w-[54px] shrink-0 place-items-center rounded-[16px] border border-[var(--border)] bg-[var(--surface-alt)] text-[var(--text)]"
              >
                <Icon d={ICON.folder} size={24} />
              </span>
              <span className="min-w-0 flex-1">
                <span className="one-line block text-[17px] font-semibold leading-6 text-[var(--text)]">
                  {repo.name || repo.pathLabel}
                </span>
                <span className="one-line block text-[14px] leading-5 text-[var(--dim)]">
                  {gitShort(repo)}
                </span>
              </span>
            </div>
          ))}
          {lineRows.length === 0 && extraRepos.length === 0 && (
            <p className="py-16 text-center text-[15px] text-[var(--dim)]">
              {q ? "没有这个站点，换个词试试。" : "还没读到站点，刷新看看。"}
            </p>
          )}
        </div>
      ) : (
        <div className="mt-4">
          {clusters.map((c) => {
            const running = c.bots.filter((b) => b.running).length;
            return (
              <button
                key={c.fn}
                type="button"
                aria-label={`打开${fnLabel(c.fn)}群工作区`}
                onClick={() => onOpenRoom(clusterRoomRef(c.fn, c.bots, displayName))}
                className="flex min-h-[76px] w-full items-center gap-4 border-b border-[var(--border)] px-1 py-3 text-left hover:bg-[var(--surface-alt)]"
              >
                <span
                  aria-hidden="true"
                  className="grid h-[54px] w-[54px] shrink-0 place-items-center rounded-[16px] border border-[var(--border)] bg-[var(--surface-alt)] text-[var(--text)]"
                >
                  <Icon d={ICON.users} size={24} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="one-line block text-[17px] font-semibold leading-6 text-[var(--text)]">
                    {fnLabel(c.fn)}群
                  </span>
                  <span className="one-line block text-[14px] leading-5 text-[var(--dim)]">
                    {c.bots.length} 个人共享这个工作区
                    {running ? ` · ${running} 人在干活` : ""}
                  </span>
                </span>
                <span className="shrink-0 text-[var(--faint)]">
                  <Icon d={ICON.chevRight} size={18} />
                </span>
              </button>
            );
          })}
          {clusters.length === 0 && (
            <p className="py-16 text-center text-[15px] text-[var(--dim)]">
              没有共享的工作区。
            </p>
          )}
        </div>
      )}
      <BottomSearch
        value={query}
        onChange={setQuery}
        placeholder="搜索网站"
        label="搜索站点"
      />
    </div>
  );
}

export function App() {
  const routeOwner = useId();
  const queryClient = useQueryClient();
  const [auto, setAuto] = useState(true);
  const [notice, setNotice] = useState("");
  const [view, setView] = useState<View>(() =>
    typeof window !== "undefined" &&
    window.matchMedia("(max-width: 767px)").matches
      ? { kind: "chat" }
      : { kind: "tasks" },
  );
  const viewRef = useRef(view);
  viewRef.current = view;
  const routeIdRef = useRef(0);
  const nextRouteIdRef = useRef(1);
  const routeViewsRef = useRef(new Map<number, View>());
  const routeStackRef = useRef<number[]>([0]);
  const pendingRouteRef = useRef<{
    id: number;
    fromId: number;
    view: View;
    routeState: Record<string, unknown>;
    remainingHomeSubpages: number;
  } | null>(null);
  const profileOrigin = useRef<View>({ kind: "agents" });
  const roomOrigins = useRef<Map<string,View>>(new Map());
  const detailOrigins = useRef<Map<string, View>>(new Map());
  const [mobileOpen, setMobileOpen] = useState(true);
  // Side big-type menu （照截图） + the three reference pages' local state.
  const [menuOpen, setMenuOpen] = useState(false);
  const [settingsQuery, setSettingsQuery] = useState("");
  const [sitesQuery, setSitesQuery] = useState("");
  const [sitesTab, setSitesTab] = useState<"mine" | "shared">("mine");
  const [sitesOpen, setSitesOpen] = useState("");
  const [sideSearch, setSideSearch] = useState("");
  const [onlyRunning, setOnlyRunning] = useState(false);
  // Sidebar clusters fold by default too: one row per cluster
  // （群名 + 人数）, member list only when tapped open (or editing).
  const [sideOpen, setSideOpen] = useState<Set<string>>(new Set());
  const [composer, setComposer] = useState("");
  const [templateRoom, setTemplateRoom] = useState<RoomRef | null>(null);
  const [pendingDraft, setPendingDraft] = useState<{
    roomId: string;
    text: string;
    nonce: number;
  } | null>(null);
  const [highlight, setHighlight] = useState<{ roomId: string; messageId: string } | null>(null);
  const [searchText, setSearchText] = useState("");
  const [kindFilter, setKindFilter] = useState("");
  const [groupMeta, setGroupMeta] = useState<{
    kinds: { name: string; count: number }[];
    total: number;
    source: string;
  }>({ kinds: [], total: 0, source: "" });
  const now = useNow(1000);
  const searchRef = useRef<HTMLInputElement | null>(null);
  const scrollRef = useRef<HTMLDivElement | null>(null);
  // Chat scroll state: away from the newest message shows 回到底部；
  // a message landing while reading above turns it into 有新消息.
  const [awayFromBottom, setAwayFromBottom] = useState(false);
  const [newBelow, setNewBelow] = useState(false);
  const latestSeenRef = useRef("");
  const scrollPosRef = useRef<Map<string, number>>(new Map());
  const touchRef = useRef<{ x: number; y: number } | null>(null);
  const onMainScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
    scrollPosRef.current.set(viewKeyRef.current, el.scrollTop);
    const away =
      el.scrollHeight - el.scrollTop - el.clientHeight > 320;
    setAwayFromBottom(away);
    if (!away) setNewBelow(false);
  };
  const scrollToBottom = () => {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTo({
      top: el.scrollHeight,
      behavior: prefersReducedMotion() ? "auto" : "smooth",
    });
    setNewBelow(false);
  };
  const sideScrollRef = useRef<HTMLDivElement | null>(null);
  // Each page starts at its top on the phone; conversation pages keep
  // their own stick-to-bottom behaviour instead.
  const viewKey = routeViewKey(view);
  const viewKeyRef = useRef(viewKey);
  viewKeyRef.current = viewKey;
  useEffect(() => {
    if (["room", "bot", "group"].includes(view.kind)) return;
    // 返回主页面恢复上次位置，不每次回顶部重找（参考图 P1）
    scrollRef.current?.scrollTo({ top: scrollPosRef.current.get(viewKey) ?? 0 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [viewKey]);
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  useEffect(() => {
    if (!composer && composerRef.current) composerRef.current.style.height = "auto";
  }, [composer]);

  // 实时态：SSE 推送为主（服务端 waitLiveEvents 持宿主 sse_server.py
  // 的 EventSource，sessions/quota/health/context 一变就推，页面收到
  // 立即刷 live/队列）；SSE 没接上时明标 fallback、20 秒轮询兜底，
  // 巡检（watchdog sse 线）负责拉起。切后台暂停，回前台立即刷。
  const [pushMode, setPushMode] = useState<"live" | "fallback" | "off">("fallback");
  useEffect(() => {
    if (!auto) { setPushMode("off"); return; }
    let cancelled = false;
    let seq = 0;
    const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
    void (async () => {
      while (!cancelled) {
        if (typeof document !== "undefined" && document.hidden) { await sleep(2000); continue; }
        try {
          const r = await api.waitLiveEvents({ sinceSeq: seq, waitMs: seq === 0 ? 0 : 20000 });
          if (cancelled) return;
          if (!r.ok) { setPushMode("fallback"); await sleep(5000); continue; }
          setPushMode("live");
          seq = Math.max(seq, r.latestSeq);
          if (r.resync || r.events.length > 0) {
            queryClient.invalidateQueries({ queryKey: ["live"] });
            queryClient.invalidateQueries({ queryKey: ["queue"] });
            queryClient.invalidateQueries({ queryKey: ["queue-board"] });
          }
        } catch {
          if (cancelled) return;
          setPushMode("fallback");
          await sleep(5000);
        }
      }
    })();
    return () => { cancelled = true; };
  }, [auto, queryClient]);
  const live = useQuery({
    queryKey: ["live"],
    queryFn: () => api.getLiveState({}),
    // 推送通时只留 60 秒安全网；没通才 20 秒轮询兜底。
    refetchInterval: auto ? (pushMode === "live" ? 60000 : 20000) : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
  });
  const routesQ = useQuery({
    queryKey: ["routes"],
    queryFn: () => api.getRoutes({}),
    // 名册变化远慢于消息：60 秒一轮，减轻整份 routes 解析的卡顿。
    refetchInterval: auto ? 60000 : false,
    refetchIntervalInBackground: false,
  });
  // 实时搜查：后端 realtime_search.py 读 realtime_watch 账本后写快照；
  // 30 秒一轮与搜查器自身节奏相当，读不到时 api 层回空状态。
  const realtimeQ = useQuery({
    queryKey: ["realtime-search"],
    queryFn: () => api.getRealtimeSearch({}),
    refetchInterval: auto ? 30000 : false,
    refetchIntervalInBackground: false,
  });
  const realtime = (realtimeQ.data ?? null) as RealtimeData | null;
  const sanshengQ = useQuery({
    queryKey: ["sansheng"],
    queryFn: () => api.getSansheng({}),
    refetchInterval: auto ? 30000 : false,
    refetchIntervalInBackground: false,
  });
  const sansheng = (sanshengQ.data ?? null) as SanshengData | null;
  const dashboardQ = useQuery({
    queryKey: ["dashboard"],
    queryFn: () => api.getDashboard({}),
    refetchInterval: auto ? 60000 : false,
    refetchIntervalInBackground: false,
  });
  const dashboard = (dashboardQ.data ?? null) as DashboardData | null;
  const refresh = useMutation({
    mutationFn: () => api.refreshFromWorkspace({}),
    onSuccess: (r) => {
      setNotice(r.message);
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["messages"] });
      queryClient.invalidateQueries({ queryKey: ["routes"] });
      queryClient.invalidateQueries({ queryKey: ["agent-route"] });
    },
    onError: () => setNotice("刷新没派出去，稍后再试。"),
  });
  // 数据过期时自动拉取（静默，不弹通知）；5 分钟内只触发一次，
  // 防重复派活。触发条件在下面 dataStale 的 effect 里。
  const autoRefresh = useMutation({
    mutationFn: () => api.refreshFromWorkspace({}),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["routes"] });
    },
  });
  const lastAutoRefreshRef = useRef(0);

  // ----- 传话： composer sends to the chief; search mode keeps filtering --
  const [composerMode, setComposerMode] = useState<"send" | "search">("send");
  const [quickOpen, setQuickOpen] = useState(false);
  const [composerError, setComposerError] = useState("");
  const [noticeAction, setNoticeAction] = useState<{
    label: string;
    run: () => void;
  } | null>(null);
  const [botTabRequest, setBotTabRequest] = useState<{
    tab: "inbox" | "route" | "traffic";
    nonce: number;
  } | null>(null);
  const inboxQ = useQuery({
    queryKey: ["inbox"],
    queryFn: () => api.getInbox({ limit: 100 }),
    refetchInterval: auto ? 5000 : false,
    refetchIntervalInBackground: false,
  });
  const unreplied = inboxQ.data?.unreplied ?? 0;
  const roomsQ = useQuery({
    queryKey: ["rooms"],
    queryFn: () => api.getRooms({}),
    refetchInterval: auto ? 10000 : false,
    refetchIntervalInBackground: false,
  });
  // Cards she just decided: key -> chosen option. Keeps the card on
  // screen briefly （已定 + 撤销） before it joins the hidden decided set.
  // localDecided is the optimistic copy of decisions not yet confirmed
  // by a live fetch: it keeps the card hidden (and the count dropped)
  // even if the linger timer expires before the server list refreshes,
  // so a decided card can never flash back.
  const [justDecided, setJustDecided] = useState<Record<string, string>>({});
  const [localDecided, setLocalDecided] = useState<Record<string, DecisionEntry>>({});
  const justDecidedTimers = useRef<Record<string, ReturnType<typeof setTimeout>>>({});
  const sendMessage = useMutation({
    mutationFn: (args: Parameters<typeof api.sendMessage>[0]) => api.sendMessage(args),
    onMutate: async (args) => {
      await queryClient.cancelQueries({ queryKey: ["inbox"] });
      const nowIso = new Date().toISOString();
      queryClient.setQueryData<InboxData>(["inbox"], (old) => ({
        messages: [
          ...(old?.messages ?? []),
          {
            id: args.id,
            text: args.text,
            contextName: args.contextName ?? "",
            contextSeat: args.contextSeat ?? 0,
            contextFn: args.contextFn ?? "",
            contextModel: args.contextModel ?? "",
            contextEffort: args.contextEffort ?? "",
            contextLatest: args.contextLatest ?? "",
            status: "pending" as const,
            reply: "",
            error: "",
            createdAt: nowIso,
            updatedAt: nowIso,
            repliedAt: null,
          },
        ],
        unreplied: (old?.unreplied ?? 0) + 1,
      }));
    },
    onSuccess: (r) => {
      queryClient.setQueryData<InboxData>(["inbox"], (old) =>
        old
          ? {
              ...old,
              messages: old.messages.map((m) => (m.id === r.message.id ? r.message : m)),
            }
          : old,
      );
      if (r.message.status === "failed") {
        setNotice(r.message.error || "没能唤醒总指挥，稍后重发。");
        setNoticeAction(null);
      }
    },
    onError: (e, args) => {
      queryClient.setQueryData<InboxData>(["inbox"], (old) =>
        old
          ? { ...old, messages: old.messages.filter((m) => m.id !== args.id) }
          : old,
      );
      setComposer((cur) => (cur.trim() ? cur : args.text));
      setNotice(
        `没发出去：${e instanceof Error ? e.message : "网络或服务异常"}。原文已放回输入框。`,
      );
      setNoticeAction(null);
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["inbox"] }),
  });
  const resendMessage = useMutation({
    mutationFn: (id: string) => api.resendMessage({ id }),
    onSuccess: () => {
      setNotice("已叫总指挥了，他回复会直接出现在这里。");
      setNoticeAction(null);
    },
    onError: (e) =>
      setNotice(`重发失败：${e instanceof Error ? e.message : "稍后再试。"}`),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["inbox"] }),
  });
  const resendingId = resendMessage.isPending
    ? (resendMessage.variables ?? "")
    : "";

  // ----- self-edit （自动编辑）: local prefs state, autosaved whole -----
  const [editMode, setEditMode] = useState(false);
  const [prefs, setPrefs] = useState<Prefs>(DEFAULT_PREFS);
  const [prefsLoaded, setPrefsLoaded] = useState(false);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [confirmReset, setConfirmReset] = useState(false);
  const prefsQ = useQuery({
    queryKey: ["prefs"],
    queryFn: () => api.getPrefs({}),
    staleTime: Infinity,
  });
  useEffect(() => {
    if (prefsQ.data && !prefsLoaded) {
      setPrefs(prefsQ.data.prefs);
      setPrefsLoaded(true);
    }
  }, [prefsQ.data, prefsLoaded]);
  // Text-only font scaling: theme.css keys text sizes off this
  // attribute. Icons/layout are never scaled, so nothing distorts.
  useEffect(() => {
    document.documentElement.dataset.fontscale = prefs.fontScale;
  }, [prefs.fontScale]);
  const savePrefs = useMutation({
    mutationFn: (p: Prefs) => api.savePrefs({ prefs: p }),
    onSuccess: () => setSaveState("saved"),
    onError: () => setSaveState("error"),
  });
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const updatePrefs = (next: Prefs) => {
    setPrefs(next);
    setSaveState("saving");
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => savePrefs.mutate(next), 500);
  };
  const botPref = (name: string): BotPref => prefs.bots[name] ?? EMPTY_BOT_PREF;
  const setBotPref = (name: string, patch: Partial<BotPref>) =>
    updatePrefs({
      ...prefs,
      bots: { ...prefs.bots, [name]: { ...botPref(name), ...patch } },
    });
  const noteOf = (name: string) => prefs.bots[name]?.note.trim() ?? "";
  const consoleTitle = prefs.title.trim() || "工程控制台";

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setMobileOpen(false);
        searchRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const snap = live.data?.snapshot ?? null;
  const source = live.data?.source ?? "none";
  // 三档真状态随时间老化：没新数据时人也会从在干变可能卡住/已停，
  // 所以按 30 秒粒度的时间重算，不等下一次轮询。
  const botNow = Math.floor(now / 30000) * 30000;
  const bots = useMemo(
    () => (snap ? buildBots(snap, routesQ.data, botNow) : []),
    [snap, routesQ.data, botNow],
  );
  const chief = useMemo(
    () =>
      bots.find((b) => b.name === "总指挥") ??
      bots.find((b) => b.fn === "总控调度" && b.running) ??
      bots.find((b) => b.fn === "总控调度") ??
      null,
    [bots],
  );
  // Chinese display names for everyone she can see: roster in seat
  // order first, then anyone else named in records/tasks. Her own
  // rename (prefs) always wins. Internal keys never render.
  const cnNames = useMemo(() => {
    const keys: string[] = [...bots]
      .sort((a, b) => (a.seat || 9999) - (b.seat || 9999))
      .map((b) => b.name);
    for (const m of snap?.messages ?? []) keys.push(m.from, m.to);
    for (const t of snap?.tasks ?? []) keys.push(t.owner, t.reviewer);
    return assignCnNames(keys, chief?.name ?? "");
  }, [bots, snap, chief]);
  const displayName = (name: string) =>
    prefs.bots[name]?.displayName.trim() ||
    cnNames.get(name) ||
    fallbackCnName(name);
  const prefsCtx = useMemo<PrefsCtx>(
    () => ({ prefs, displayName, noteOf }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [prefs, cnNames],
  );
  const sameModel = useMemo(() => {
    const groups = new Map<string, Bot[]>();
    for (const b of bots) {
      const model = modelText(b.model);
      if (model === "模型未记录" || b.seat <= 0) continue;
      groups.set(model, [...(groups.get(model) ?? []), b]);
    }
    const out = new Map<string, { index: number; total: number }>();
    for (const list of groups.values()) {
      [...list]
        .sort((a, b) => a.seat - b.seat)
        .forEach((b, i) => out.set(b.name, { index: i + 1, total: list.length }));
    }
    return out;
  }, [bots]);

  const openBot = (name: string) => {
    openView({ kind: "bot", name });
  };
  const openView = (v: View, returning = false) => {
    if (scrollRef.current) scrollPosRef.current.set(viewKeyRef.current, scrollRef.current.scrollTop);
    if (!returning && v.kind !== view.kind && !["chat", "decision", "tasks", "agents", "more", "room", "profile"].includes(v.kind)) {
      detailOrigins.current.set(v.kind === "panel" ? `panel:${v.panel}` : v.kind, view);
    }
    if (routeViewKey(viewRef.current) !== routeViewKey(v)) {
      const currentId = routeIdRef.current;
      const stateObject = window.history.state && typeof window.history.state === "object"
        ? window.history.state as Record<string, unknown>
        : {};
      if (returning) {
        const currentIndex = routeStackRef.current.indexOf(currentId);
        const previousId = currentIndex > 0 ? routeStackRef.current[currentIndex - 1] : undefined;
        const previousView = previousId === undefined ? undefined : routeViewsRef.current.get(previousId);
        if (previousView && routeViewKey(previousView) === routeViewKey(v)) {
          window.history.back();
          setSearchText("");
          setComposerError("");
          setKindFilter("");
          setMobileOpen(true);
          return;
        }
        const id = nextRouteIdRef.current++;
        routeViewsRef.current.set(id, v);
        routeIdRef.current = id;
        if (currentIndex >= 0) {
          routeStackRef.current[currentIndex] = id;
          routeStackRef.current.splice(currentIndex + 1);
        } else routeStackRef.current = [id];
        window.history.replaceState({ ...stateObject, [ROUTE_OWNER_STATE_KEY]: routeOwner, [ROUTE_VIEW_STATE_KEY]: id }, "");
      } else {
        const id = nextRouteIdRef.current++;
        const routeState: Record<string, unknown> = { ...stateObject, [ROUTE_OWNER_STATE_KEY]: routeOwner, [ROUTE_VIEW_STATE_KEY]: id };
        const activeHomeSubpages = document.querySelectorAll("[data-home-subpage]").length;
        if (stateObject.consoleDetail !== undefined) {
          delete routeState.consoleDetail;
          if (activeHomeSubpages > 0) {
            pendingRouteRef.current = {
              id,
              fromId: currentId,
              view: v,
              routeState,
              remainingHomeSubpages: activeHomeSubpages,
            };
            window.history.back();
            return;
          }
          // Forward can revisit a closed HomeSubpage history entry. If its UI
          // is no longer mounted, discard that marker and continue navigation.
          const cleanState = { ...stateObject };
          delete cleanState.consoleDetail;
          window.history.replaceState(cleanState, "");
        }
        const currentIndex = routeStackRef.current.indexOf(currentId);
        if (currentIndex >= 0) routeStackRef.current.splice(currentIndex + 1);
        else routeStackRef.current = [currentId];
        routeStackRef.current.push(id);
        routeViewsRef.current.set(id, v);
        routeIdRef.current = id;
        window.history.pushState(routeState, "");
      }
    }
    viewRef.current = v;
    setView(v);
    setSearchText("");
    setComposerError("");
    setKindFilter("");
    setMobileOpen(true);
  };
  useEffect(() => {
    const stateObject = (state: unknown): Record<string, unknown> =>
      state && typeof state === "object" ? state as Record<string, unknown> : {};
    routeViewsRef.current.clear();
    routeViewsRef.current.set(0, viewRef.current);
    routeStackRef.current = [0];
    routeIdRef.current = 0;
    nextRouteIdRef.current = 1;
    const current = stateObject(window.history.state);
    const staleDetailMarker = current.consoleDetail !== undefined;
    if (staleDetailMarker) delete current.consoleDetail;
    if (staleDetailMarker || current[ROUTE_OWNER_STATE_KEY] !== routeOwner || current[ROUTE_VIEW_STATE_KEY] !== 0) {
      window.history.replaceState({ ...current, [ROUTE_OWNER_STATE_KEY]: routeOwner, [ROUTE_VIEW_STATE_KEY]: 0 }, "");
    }
    const onPop = (event: PopStateEvent) => {
      const state = stateObject(event.state);
      if (state[ROUTE_OWNER_STATE_KEY] !== routeOwner || typeof state[ROUTE_VIEW_STATE_KEY] !== "number") return;
      if (state.consoleDetail !== undefined && document.querySelectorAll("[data-home-subpage]").length === 0) {
        const cleanState = { ...state };
        delete cleanState.consoleDetail;
        window.history.replaceState(cleanState, "");
      }
      const id = state[ROUTE_VIEW_STATE_KEY] as number;
      const pendingRoute = pendingRouteRef.current;
      if (pendingRoute && id === pendingRoute.fromId) {
        window.setTimeout(() => {
          if (pendingRouteRef.current !== pendingRoute) return;
          const activeHomeSubpages = document.querySelectorAll("[data-home-subpage]").length;
          if (activeHomeSubpages >= pendingRoute.remainingHomeSubpages) {
            pendingRouteRef.current = null;
            return;
          }
          pendingRoute.remainingHomeSubpages = activeHomeSubpages;
          if (activeHomeSubpages > 0) {
            window.history.back();
            return;
          }
          pendingRouteRef.current = null;
          const currentIndex = routeStackRef.current.indexOf(id);
          if (currentIndex >= 0) routeStackRef.current = routeStackRef.current.slice(0, currentIndex + 1);
          else routeStackRef.current = [id];
          routeStackRef.current.push(pendingRoute.id);
          routeViewsRef.current.set(pendingRoute.id, pendingRoute.view);
          routeIdRef.current = pendingRoute.id;
          window.history.pushState(pendingRoute.routeState, "");
          viewRef.current = pendingRoute.view;
          setView(pendingRoute.view);
          setSearchText("");
          setComposerError("");
          setKindFilter("");
          setMobileOpen(true);
        }, 0);
        return;
      }
      const restored = routeViewsRef.current.get(id);
      if (!restored) {
        const currentState = stateObject(window.history.state);
        window.history.replaceState({ ...currentState, [ROUTE_OWNER_STATE_KEY]: routeOwner, [ROUTE_VIEW_STATE_KEY]: routeIdRef.current }, "");
        return;
      }
      if (id === routeIdRef.current) return;
      const index = routeStackRef.current.indexOf(id);
      if (index >= 0) routeStackRef.current = routeStackRef.current.slice(0, index + 1);
      else routeStackRef.current.push(id);
      routeIdRef.current = id;
      viewRef.current = restored;
      setView(restored);
      setSearchText("");
      setComposerError("");
      setKindFilter("");
      setMobileOpen(true);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [routeOwner]);
  const openChiefInbox = () => {
    if (!chief) return;
    openView({ kind: "bot", name: chief.name });
    setBotTabRequest({ tab: "inbox", nonce: Date.now() });
  };
  const openRoom = (room: RoomRef) => {
    if (view.kind !== "room" || view.room.id !== room.id) {
      const origin=view.kind==="room"?roomOrigins.current.get(view.room.id):undefined;
      if(!(origin?.kind==="room"&&origin.room.id===room.id))roomOrigins.current.set(room.id,view);
    }
    openView({ kind: "room", room });
  };
  // Single chat with anyone; the chief's single chat is his own
  // full-screen conversation, same as everyone else's.
  const openSingle = (bot: Bot) => {
    if (chief && bot.name === chief.name) openChiefInbox();
    else openRoom(singleRoomRef(bot, displayName));
  };
  const openProfileByName = (name: string) => {
    if (view.kind !== "profile") profileOrigin.current = view;
    openView({ kind: "profile", name });
  };
  const openProfile = (bot: Bot) => openProfileByName(bot.name);

  const heartbeatMs = snap ? parseTime(snap.heartbeat) : null;
  const heartbeatAge = heartbeatMs !== null ? now - heartbeatMs : null;
  const fresh =
    source === "workspace" && heartbeatAge !== null && heartbeatAge < 15 * 60 * 1000;
  // 数据本身的更新时间：心跳、feed 文件时间、快照更新时间取最新。
  // 页面读取时间不算——读得再勤，数据旧了就是旧了。
  const dataMs = snap
    ? Math.max(
        heartbeatMs ?? 0,
        live.data?.feedMtimeMs ?? 0,
        parseTime(snap.updated) ?? 0,
        parseTime(snap.sessionsLive.generatedAt) ?? 0,
        parseTime(snap.quota.fetchedAt ?? "") ?? 0,
        parseTime(snap.orca.liveReadAt ?? "") ?? 0,
        parseTime(snap.costLive.generatedAt) ?? 0,
        parseTime(snap.infra.generatedAt ?? "") ?? 0,
        parseTime(realtime?.generatedAt ?? "") ?? 0,
      ) || null
    : null;
  const dataAge = dataMs !== null ? now - dataMs : null;
  const dataStale = !!snap && (dataMs === null || (dataAge ?? 0) > 15 * 60 * 1000);
  const runningBots = bots.filter((b) => b.running).length;
  const realtimeMeta = realtime
    ? `${realtime.counts.sources} 源 · 最后查 ${
        realtime.lastCheckedAt ? listTimeLabel(realtime.lastCheckedAt) : "还没"
      } · ${realtime.eventsTotal ?? 0} 条变化`
    : "还没读到";
  const staleBots = bots.filter((b) => b.stale).length;
  const stoppedBots = bots.filter((b) => b.stopped).length;
  // 数据超 15 分钟未更新：顶部明示（下面横条）并自动触发
  // refreshFromWorkspace 重新拉取；5 分钟内只触发一次，后台不触发。
  const autoRefreshMutate = autoRefresh.mutate;
  useEffect(() => {
    if (!dataStale) return;
    if (typeof document !== "undefined" && document.hidden) return;
    if (Date.now() - lastAutoRefreshRef.current < 5 * 60 * 1000) return;
    lastAutoRefreshRef.current = Date.now();
    autoRefreshMutate();
  }, [dataStale, now, autoRefreshMutate]);
  // 回前台立即刷真数据，不等下一个 20 秒轮询点。
  useEffect(() => {
    const onVisible = () => {
      if (document.hidden) return;
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["inbox"] });
      queryClient.invalidateQueries({ queryKey: ["rooms"] });
      queryClient.invalidateQueries({ queryKey: ["routes"] });
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("focus", onVisible);
    return () => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("focus", onVisible);
    };
  }, [queryClient]);
  // 奖惩：她亲授的勋章/加分/扣分（服务端）+ 真实记录算的基础分。
  const awardsQ = useQuery({
    queryKey: ["awards"],
    queryFn: () => api.getAwards({}),
    refetchInterval: auto ? 15000 : false,
    refetchIntervalInBackground: false,
  });
  const awards = awardsQ.data?.awards ?? [];
  const scoreMeta = awardsQ.data
    ? { wired: !!awardsQ.data.wired, autoCount: awardsQ.data.autoCount ?? 0, readError: awardsQ.data.readError ?? "" }
    : null;
  const honorRows = useMemo(
    () => (snap ? computeHonors(bots, snap, awards) : []),
    [snap, bots, awards],
  );
  const honorByName = useMemo(
    () => new Map(honorRows.map((r) => [r.bot.name, r])),
    [honorRows],
  );
  const doneTasks = snap?.tasks.filter((t) => t.status === "DONE").length ?? 0;
  const openTasks = (snap?.tasks.length ?? 0) - doneTasks;
  const verifying = snap?.tasks.filter((t) => t.status === "VERIFYING").length ?? 0;
  // Decided cards vanish from every list/count at once; the card she
  // just tapped lingers a few seconds (justDecided) showing 已定 + 撤销.
  // decided = server decisions merged with the optimistic local copy,
  // so counts drop the moment she taps and stay dropped until the
  // server confirms (local entries are pruned once it does).
  const decidedMap = useMemo(() => {
    const m = new Map<string, DecisionEntry>();
    for (const d of live.data?.decisions ?? [])
      m.set(d.taskId, { option: d.option, decidedAt: d.decidedAt });
    for (const [k, v] of Object.entries(localDecided)) m.set(k, v);
    return m;
  }, [live.data?.decisions, localDecided]);
  const decidedHidden = useMemo(
    () => new Set(decidedMap.keys()),
    [decidedMap],
  );
  const cardHidden = useMemo(() => {
    const s = new Set(decidedHidden);
    for (const k of Object.keys(justDecided)) s.delete(k);
    return s;
  }, [decidedHidden, justDecided]);
  useEffect(() => {
    const server = new Set((live.data?.decisions ?? []).map((d) => d.taskId));
    setLocalDecided((prev) => {
      const keys = Object.keys(prev).filter((k) => !server.has(k));
      if (keys.length === Object.keys(prev).length) return prev;
      const next: Record<string, DecisionEntry> = {};
      for (const k of keys) {
        const v = prev[k];
        if (v) next[k] = v;
      }
      return next;
    });
  }, [live.data?.decisions]);
  // 待我定全站同一口径（waitingDecisionCount）：侧栏/底栏角标、待我定
  // 页首句、任务页汇总、页头副标题都用这个数。
  const decisionGates = snap
    ? waitingDecisionCount(snap, decidedHidden, decidedMap, now)
    : 0;
  // Newest visible message identity; a change while scrolled up flags
  // 有新消息 on the back-to-bottom button instead of yanking the reader.
  const latestMsgKey = `${snap?.messages[0]?.id ?? ""}|${inboxQ.data?.messages[inboxQ.data.messages.length - 1]?.id ?? ""}|${inboxQ.data?.messages[inboxQ.data.messages.length - 1]?.repliedAt ?? ""}|${roomsQ.data?.rooms[0]?.id ?? ""}|${roomsQ.data?.rooms[0]?.lastAt ?? ""}`;
  useEffect(() => {
    if (!latestSeenRef.current) {
      latestSeenRef.current = latestMsgKey;
      return;
    }
    if (latestMsgKey !== latestSeenRef.current) {
      latestSeenRef.current = latestMsgKey;
      if (awayFromBottom) setNewBelow(true);
    }
  }, [latestMsgKey, awayFromBottom]);
  // Native listener + an immediate position check on view/content
  // change, so 回到底部 is right even before the first scroll event.
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const check = () => {
      const away =
      el.scrollHeight - el.scrollTop - el.clientHeight > 320;
      setAwayFromBottom(away);
      if (!away) setNewBelow(false);
    };
    el.addEventListener("scroll", check, { passive: true });
    const raf = requestAnimationFrame(check);
    return () => {
      el.removeEventListener("scroll", check);
      cancelAnimationFrame(raf);
    };
  }, [view.kind, latestMsgKey]);
  const decideTask = (t: Task) => {
    setComposerMode("send");
    setComposer(
      `【等我定的事「${plainTaskTitle(t)}」】我的决定：`,
    );
    openChiefInbox();
    requestAnimationFrame(() => composerRef.current?.focus());
  };
  const sendToChief = (text: string) => {
    if (sendMessage.isPending) return;
    const id =
      typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    sendMessage.mutate({
      id,
      text,
      contextName: "",
      contextSeat: 0,
      contextFn: "",
      contextModel: "",
      contextEffort: "",
      contextLatest: "",
    });
  };
  const newMsgId = () =>
    typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  // One tap decides, for every 待我定 card kind: the choice is stored
  // server-side under the card's stable key and sent to the chief in
  // the same action. The card shows 已定 + 撤销 for a few seconds, then
  // disappears for good (return, reload, and snapshot refresh
  // included). The optimistic local copy + merging the server's reply
  // into the live cache mean the card cannot flash back while a poll
  // is still in flight; a failed save restores the card and throws so
  // the card itself says it did not save.
  const startJustDecidedTimer = (key: string) => {
    const old = justDecidedTimers.current[key];
    if (old) clearTimeout(old);
    justDecidedTimers.current[key] = setTimeout(() => {
      setJustDecided((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
    }, 6000);
  };
  const decideCard = async ({ key, title, option, messageText }: DecideArgs) => {
    setLocalDecided((prev) => ({
      ...prev,
      [key]: { option, decidedAt: new Date().toISOString() },
    }));
    setJustDecided((prev) => ({ ...prev, [key]: option }));
    try {
      const r = await api.decideGate({
        id: newMsgId(),
        taskId: key,
        taskTitle: title,
        option,
        messageText: messageText ?? "",
      });
      // Merge the confirmed decision into the live cache at once; the
      // refetch that follows reads the same row back from the server.
      queryClient.setQueryData<Live>(["live"], (old) =>
        old
          ? {
              ...old,
              decisions: [
                ...old.decisions.filter((d) => d.taskId !== r.decision.taskId),
                r.decision,
              ],
            }
          : old,
      );
      setLocalDecided((prev) => ({
        ...prev,
        [key]: { option: r.decision.option, decidedAt: r.decision.decidedAt },
      }));
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["inbox"] });
      if (r.message.status === "failed") {
        setNotice(
          `决定已存下：${option}。但没能唤醒总指挥，去聊天里重发那条。`,
        );
        setNoticeAction(null);
      }
      startJustDecidedTimer(key);
    } catch (e) {
      const timer = justDecidedTimers.current[key];
      if (timer) clearTimeout(timer);
      setLocalDecided((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      setJustDecided((prev) => {
        const next = { ...prev };
        delete next[key];
        return next;
      });
      throw e;
    }
  };
  const undoCard = async ({ key, altKeys, title, option, messageText }: UndoArgs) => {
    const keys = [key, ...(altKeys ?? [])];
    const timer = justDecidedTimers.current[key];
    if (timer) clearTimeout(timer);
    const prevLocal = localDecided[key];
    setJustDecided((prev) => {
      const next = { ...prev };
      delete next[key];
      return next;
    });
    setLocalDecided((prev) => {
      const next = { ...prev };
      for (const k of keys) delete next[k];
      return next;
    });
    queryClient.setQueryData<Live>(["live"], (old) =>
      old
        ? { ...old, decisions: old.decisions.filter((d) => !keys.includes(d.taskId)) }
        : old,
    );
    try {
      for (const k of keys) {
        await api.undoDecision({
          id: newMsgId(),
          taskId: k,
          // Alt keys are the same card under its fallback key: clear
          // the row silently, one undo message to the chief is enough.
          taskTitle: k === key ? title : "",
          option,
          messageText: k === key ? (messageText ?? "") : "",
        });
      }
    } catch (e) {
      // Undo did not save: the decision stands, say so on the card.
      if (prevLocal)
        setLocalDecided((prev) => ({ ...prev, [key]: prevLocal }));
      setJustDecided((prev) => ({ ...prev, [key]: option }));
      startJustDecidedTimer(key);
      queryClient.invalidateQueries({ queryKey: ["live"] });
      throw e;
    }
    await queryClient.invalidateQueries({ queryKey: ["live"] });
    queryClient.invalidateQueries({ queryKey: ["inbox"] });
    setNotice("已撤销，卡片回来了，重新点就行。");
    setNoticeAction(null);
  };
  const chooseDecision = (t: Task, option: string) =>
    decideCard({ key: t.id, title: t.title, option });
  const undoDecision = (t: Task, option: string) =>
    undoCard({ key: t.id, title: t.title, option });
  const decisionsCtx = useMemo<DecisionsCtx>(
    () => ({
      hidden: decidedHidden,
      cardHidden,
      decided: decidedMap,
      justDecided,
      decide: decideCard,
      undo: undoCard,
    }),
    // decideCard/undoCard close over fresh state each render; the memo
    // is only to keep the context value stable between polls.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [decidedHidden, cardHidden, decidedMap, justDecided, localDecided],
  );
  const quickAsk = (text: string) => {
    sendToChief(text);
    setNotice("");
    setNoticeAction(null);
    openChiefInbox();
  };
  const openTask = (t: Task) => openView({ kind: "task", id: t.id });
  // Diff annotation relays through the chief (the scheduling lead), who
  // forwards it to the task's workstation; the reply lands in 传话.
  const annotateTask = (t: Task, file: string, text: string) => {
    setComposerMode("send");
    setComposer(
      `【改动意见「${plainTaskTitle(t)}」${file ? ` · ${file}` : ""}】${text}（请转给${t.owner ? displayName(t.owner) : "负责的人"}处理，处理完回我）`,
    );
    openChiefInbox();
  };
  // Task-card actions （派活/催办/验收） prefill the chief composer with
  // the task named; she confirms before anything is sent.
  const composeTask = (t: Task, verb: string) => {
    setComposerMode("send");
    setComposer(`【任务「${plainTaskTitle(t)}」】${verb}`);
    openChiefInbox();
    requestAnimationFrame(() => composerRef.current?.focus());
  };
  const talkTask = (t: Task) => {
    setComposerMode("send");
    setComposer(`【任务「${plainTaskTitle(t)}」】`);
    openChiefInbox();
    requestAnimationFrame(() => composerRef.current?.focus());
  };
  // Prefill the composer (e.g. an Orca diff annotation) so the user
  // writes her own words before anything is sent to the chief.
  const composeToChief = (text: string) => {
    setComposerMode("send");
    setComposer(text);
    openChiefInbox();
    requestAnimationFrame(() => composerRef.current?.focus());
  };

  const useTemplate = (text: string) => {
    if (templateRoom) {
      setPendingDraft({ roomId: templateRoom.id, text, nonce: Date.now() });
      openRoom(templateRoom);
      setNotice(`模板填进「${templateRoom.title}」草稿了，确认再发。`);
    } else {
      composeToChief(text);
      setNotice(`模板填进跟${chiefDisplay}的草稿了，确认再发。`);
    }
    setNoticeAction(null);
  };
  const jumpToHit = (hit: SearchHitItem) => {
    if (hit.roomId) {
      const room: RoomRef = {
        id: hit.roomId,
        kind: hit.roomKind,
        title: hit.roomTitle || hit.where,
        members: hit.roomMembers,
      };
      setHighlight({ roomId: hit.roomId, messageId: hit.messageId });
      openRoom(room);
      return;
    }
    if (hit.kind === "task" && hit.taskId) {
      openView({ kind: "task", id: hit.taskId });
      return;
    }
    if (hit.botKey === "chief") {
      openChiefInbox();
      return;
    }
    if (hit.botKey && bots.some((b) => b.name === hit.botKey)) {
      openBot(hit.botKey);
      return;
    }
    setNotice("这条的原处现在打不开（人或任务不在名单里了）。");
    setNoticeAction(null);
  };

  const searchQ = sideSearch.trim().toLowerCase();
  // Custom order first (edit mode), then the roster's own order. Hidden
  // bots leave the list outside edit mode; pinned bots get their own
  // section on top.
  const byCustomOrder = (list: Bot[]) =>
    [...list].sort((a, b) => {
      const oa = prefs.bots[a.name]?.order;
      const ob = prefs.bots[b.name]?.order;
      if (oa != null && ob != null) return oa - ob;
      if (oa != null) return -1;
      if (ob != null) return 1;
      return 0;
    });
  const isHidden = (b: Bot) => !editMode && Boolean(prefs.bots[b.name]?.hidden);
  const hiddenCount = bots.filter((b) => prefs.bots[b.name]?.hidden).length;
  const pinnedBots = byCustomOrder(
    bots.filter((b) => b !== chief && prefs.bots[b.name]?.pinned && !isHidden(b)),
  );
  const visibleBots = byCustomOrder(
    bots.filter(
      (b) =>
        !isHidden(b) &&
        (!onlyRunning || b.running) &&
        (!searchQ ||
          `${b.name} ${displayName(b.name)} ${noteOf(b.name)} ${b.fn} ${b.model} ${seatText(b.seat)}`
            .toLowerCase()
            .includes(searchQ)),
    ),
  );
  // Move within the list the bot currently sits in (pinned section or its
  // function group); order values are rewritten for that whole list.
  const moveBot = (list: Bot[], bot: Bot, dir: -1 | 1) => {
    const i = list.findIndex((b) => b.name === bot.name);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= list.length) return;
    const next = [...list];
    const [moved] = next.splice(i, 1);
    if (!moved) return;
    next.splice(j, 0, moved);
    const botsNext = { ...prefs.bots };
    next.forEach((b, idx) => {
      botsNext[b.name] = { ...(botsNext[b.name] ?? EMPTY_BOT_PREF), order: idx };
    });
    updatePrefs({ ...prefs, bots: botsNext });
  };
  const dragRef = useRef<{ listKey: string; name: string } | null>(null);
  const dropBot = (listKey: string, list: Bot[], target: Bot) => {
    const drag = dragRef.current;
    dragRef.current = null;
    if (!drag || drag.listKey !== listKey || drag.name === target.name) return;
    const from = list.findIndex((b) => b.name === drag.name);
    const to = list.findIndex((b) => b.name === target.name);
    if (from < 0 || to < 0) return;
    const next = [...list];
    const [moved] = next.splice(from, 1);
    if (!moved) return;
    next.splice(to, 0, moved);
    const botsNext = { ...prefs.bots };
    next.forEach((b, idx) => {
      botsNext[b.name] = { ...(botsNext[b.name] ?? EMPTY_BOT_PREF), order: idx };
    });
    updatePrefs({ ...prefs, bots: botsNext });
  };
  const fnOrder = useMemo(() => {
    const order = (routesQ.data?.functions ?? []).map((f) => f.name);
    for (const b of bots) if (!order.includes(b.fn)) order.push(b.fn);
    return order;
  }, [routesQ.data, bots]);

  const currentBot =
    view.kind === "bot" || view.kind === "profile"
      ? bots.find((b) => b.name === view.name) ?? null
      : null;
  const currentTask =
    view.kind === "task" ? snap?.tasks.find((t) => t.id === view.id) ?? null : null;
  const headerTitle =
    view.kind === "chat"
      ? "聊天"
      : view.kind === "more"
        ? "更多"
        : view.kind === "more-group"
          ? view.group
        : view.kind === "settings"
          ? "设置"
          : view.kind === "sites"
            ? "站点"
      : view.kind === "agents"
        ? "谁在干活"
        : view.kind === "tasks"
          ? "任务"
      : view.kind === "task"
        ? (currentTask ? plainTaskTitle(currentTask) : "一件事")
        : view.kind === "orchestration"
          ? "谁等谁"
          : view.kind === "decision"
            ? "待我定"
            : view.kind === "group"
              ? "大家的记录"
              : view.kind === "fleet"
                ? "所有人全景"
                : view.kind === "bot"
                  ? displayName(view.name)
                  : view.kind === "profile"
                    ? `${displayName(view.name)}的档案`
                  : view.kind === "room"
                    ? view.room.title
                    : { honors: "奖惩榜", vision: "愿景导图", platforms: "平台", disputes: "验收与争议", replay: "以前的情况", budget: "费用", templates: "任务模板", daily: "日报", search: "历史搜索", feishu: "飞书提问", archlog: "日志与索引", memory: "记忆时间线", skills: "技能库", eval: "评测榜", browser: "浏览器", acp: "ACP 接入", files: "文件", events: "事件流", memaudit: "记忆审计", remote: "远程直连", realtime: "实时搜查", sansheng: "三省六部", dashboard: "数据仪表盘" }[view.panel];
  const headerSub =
    view.kind === "more"
      ? "细分功能都在这里"
      : view.kind === "more-group"
        ? "选择功能"
      : view.kind === "settings"
        ? "费用、平台、奖惩和常规设置"
        : view.kind === "sites"
          ? "项目、站点和工作区"
          : view.kind === "chat"
      ? decisionGates
        ? `${decisionGates} 件事等你拍板，点选项就行`
        : "没有等你拍板的事，有事在下面打字"
      : view.kind === "agents"
        ? `${bots.length} 个人 · ${runningBots} 人在干${staleBots ? ` · ${staleBots} 人可能卡住` : ""}${stoppedBots ? ` · ${stoppedBots} 人已停` : ""}`
        : view.kind === "tasks"
      ? `${snap?.tasks.length ?? 0} 个任务 · 完成 ${doneTasks}/${snap?.tasks.length ?? 0}${decisionGates ? ` · ${decisionGates} 个等你拍板` : ""}`
      : view.kind === "task" && currentTask
        ? plainTaskSentence(currentTask, now)
        : view.kind === "orchestration"
          ? `${snap?.tasks.length ?? 0} 件事 · 做完 ${doneTasks} 件 · 谁等谁、并排对照`
          : view.kind === "decision"
            ? decisionGates
              ? `${decisionGates} 件事等你拍板`
              : "没有等你拍板的事"
            : view.kind === "fleet"
      ? `${bots.length} 个人 · ${runningBots} 个正在干活${staleBots ? ` · ${staleBots} 个可能卡住` : ""} · 点一个人只看他`
      : view.kind === "group"
      ? `${bots.length} 个人 · ${groupMeta.total || snap?.messages.length || 0} 条记录${
          groupMeta.source === "stored" ? " · 存下来的情况" : ""
        }`
      : view.kind === "profile" && currentBot
        ? `${fnLabel(currentBot.fn)}集群 · 职责模型技能例程都在这改`
        : view.kind === "bot" && currentBot
        ? currentBot.name === chief?.name
          ? `总指挥 · 管派活的${currentBot.running ? " · 正在干活" : ""}`
          : `${fnLabel(currentBot.fn)}${currentBot.running ? " · 正在干活" : currentBot.stale ? " · 可能卡住" : " · 现在没在干活"}`
        : view.kind === "room"
          ? view.room.kind === "single"
            ? "单聊 · 直接跟他说话派活"
            : `${view.room.members.length} 人群聊 · @名字派给那个人`
          : view.kind === "panel"
            ? {
              honors: honorRows[0]
                ? `第一名 ${displayName(honorRows[0].bot.name)} ${honorRows[0].total} 分 · 你可以亲授勋章`
                : "积分排行榜 · 你可以亲授勋章",
              vision: "六条线 · 点卡片看详情",
              platforms: `${PLATFORMS.length} 个平台 · 等级 · 模型 · 思考程度`,
              disputes: `等验收 ${verifying} 件`,
              replay: `${live.data?.history.length ?? 0} 个以前的时间点`,
              budget: snap?.costs.balanceUsd != null ? `中转还剩 $${snap.costs.balanceUsd.toFixed(2)} · 每模型费用明细` : "每模型费用明细",
              templates: "填参预览后填入草稿，不直接发",
              daily: "结论先行",
              search: "跨聊天任务想法，点跳回原处",
              feishu: "未绑定 · 绑定步骤和测试草稿",
              archlog: "现行 v1.3.164 RC6 · 总索引 528 条",
              memory: "新说法在上，旧说法已作废",
              skills: "装卸启停",
              eval: "按记录统计",
              browser: "只看面 · 任务步骤真事件",
              acp: "入口状态",
              files: "共享工作区 · 互发评审",
              events: "游标补齐 · 每行标数据源与时刻",
              memaudit: "谁改了记忆 · 可查可撤",
              remote: "待配对",
            }[view.panel]
          : "";

  // Chat surfaces are white and full-screen: a room or the chief's
  // conversation hides the phone tab bar so the talk owns the screen,
  // exactly like the reference; records pages share the white surface.
  const chiefChat = view.kind === "bot" && view.name === chief?.name;
  const fullChat = view.kind === "room" || chiefChat;
  const chatSurface = fullChat || view.kind === "bot" || view.kind === "group";

  // "@名字" alone jumps to a bot; anything longer is a message to send.
  const activeText = composerMode === "send" ? composer : searchText;
  const atQuery = /^@[^\s]*$/.test(activeText.trim())
    ? activeText.trim().slice(1).toLowerCase()
    : null;
  const atMatches =
    atQuery !== null
      ? bots
          .filter(
            (b) =>
              !prefs.bots[b.name]?.hidden &&
              (!atQuery ||
                `${b.name} ${displayName(b.name)} ${b.fn} ${seatText(b.seat)}`
                  .toLowerCase()
                  .includes(atQuery)),
          )
          .slice(0, 8)
      : [];
  const filterText =
    composerMode === "search" && atQuery === null ? searchText : "";
  // Sending from a workstation's conversation carries that bot as context;
  // the chief relays or answers — the message never pretends to reach a
  // closed workstation directly.
  const contextBot =
    view.kind === "bot" && currentBot && currentBot.name !== chief?.name
      ? currentBot
      : null;
  const chiefDisplay = chief ? displayName(chief.name) : "小总";
  const composerPlaceholder =
    composerMode === "search"
      ? "找这条对话里的话，或 @ 找人"
      : contextBot
        ? `关于${displayName(contextBot.name)}，跟${chiefDisplay}说…`
        : chiefChat
          ? "发消息…"
          : `跟${chiefDisplay}说话…`;
  const doSend = () => {
    const text = composer.trim();
    if (!text) {
      setComposerError("先写点什么再发。");
      return;
    }
    if (sendMessage.isPending) return;
    setComposerError("");
    setComposer("");
    const id =
      typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    sendMessage.mutate({
      id,
      text,
      contextName: contextBot?.name ?? "",
      contextSeat: contextBot?.seat ?? 0,
      contextFn: contextBot?.fn ?? "",
      contextModel: contextBot?.model ?? "",
      contextEffort: contextBot?.effort ?? "",
      contextLatest: (contextBot?.thinking || contextBot?.latest || "").slice(0, 1000),
    });
    if (contextBot) {
      setNotice(
        `已发给${chiefDisplay}，带了${displayName(contextBot.name)}的上下文。`,
      );
      setNoticeAction({ label: "看聊天", run: openChiefInbox });
    } else {
      setNotice("");
      setNoticeAction(null);
      if (view.kind === "chat" || view.kind === "group") openChiefInbox();
    }
  };

  const botRow = (bot: Bot, chiefRow = false) => {
    const selected = view.kind === "bot" && view.name === bot.name;
    const note = noteOf(bot.name);
    // One plain line only; seat / model / thinking live in the detail.
    const line =
      note ||
      (chiefRow && bot.stale
        ? "可能卡住了，很久没动静"
        : bot.running
        ? bot.task
          ? `正在干活：${cleanRecordText(bot.task)}`
          : "正在干活"
          : `做${fnLabel(bot.fn)}这块`);
    return (
      <button
        key={bot.name}
        type="button"
        aria-label={`跟${displayName(bot.name)}单聊`}
        aria-current={selected || undefined}
        onClick={() => openSingle(bot)}
        className={`flex min-h-[64px] w-full items-center gap-3 rounded-[20px] px-3 py-2.5 text-left ${
          selected ? "md:bg-[var(--surface)]" : ""
        } hover:bg-[var(--surface)]`}
      >
        <Avatar name={bot.name} running={bot.running} chief={chiefRow} size={44} />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-1.5">
            <span className="min-w-0 flex-1 truncate text-[16px] font-semibold leading-6 text-[var(--text)]">
              {chiefRow ? `${shortBotName(displayName(bot.name))} · 管派活的` : shortBotName(displayName(bot.name))}
              {prefs.bots[bot.name]?.pinned && !chiefRow ? " 📌" : ""}
            </span>
            {chiefRow && unreplied > 0 && (
              <span className="shrink-0 rounded-full bg-[var(--accent)] px-1.5 py-0.5 text-[11px] font-medium tabular-nums text-[var(--on-accent)]">
                {unreplied} 待回复
              </span>
            )}
            {bot.last && (
              <span className="shrink-0 text-xs tabular-nums text-[var(--faint)]">
                {clockText(bot.last)}
              </span>
            )}
          </span>
          <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
            {bot.running && bot.task
              ? line
              : `${line} · ${platformTag(bot.model, bot.effort, bot.name, bot.fn)}`}
          </span>
        </span>
        <span
          aria-hidden="true"
          className={`h-2.5 w-2.5 shrink-0 rounded-full ${
            bot.running
              ? "live-dot bg-[var(--green)]"
              : bot.stale
                ? "bg-[var(--amber)]"
                : "bg-[var(--border)]"
          }`}
        />
      </button>
    );
  };

  // Edit-mode row: rename, note, pin, hide, move up/down, drag to reorder.
  const botEditRow = (bot: Bot, listKey: string, list: Bot[], chiefRow = false) => {
    const pref = botPref(bot.name);
    const idx = list.findIndex((b) => b.name === bot.name);
    const iconBtn = (active: boolean) =>
      `grid h-12 w-12 shrink-0 place-items-center rounded-full md:h-9 md:w-9 ${
        active
          ? "bg-[var(--accent)] text-[var(--on-accent)]"
          : "bg-[var(--hover)] text-[var(--dim)]"
      } disabled:opacity-30`;
    return (
      <div
        key={bot.name}
        draggable
        onDragStart={() => {
          dragRef.current = { listKey, name: bot.name };
        }}
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          dropBot(listKey, list, bot);
        }}
        className={`rounded-xl border border-dashed border-[var(--border)] px-2.5 py-2 ${
          pref.hidden ? "opacity-45" : ""
        }`}
      >
        <div className="flex max-w-full flex-wrap items-center gap-2">
          <span aria-hidden="true" className="hidden shrink-0 cursor-grab text-[var(--faint)] sm:block" title="拖动排序">
            ⠿
          </span>
          <Avatar name={bot.name} running={bot.running} chief={chiefRow} size={32} />
          <span className="min-w-0 flex-1">
            <span className="block truncate text-sm font-medium text-[var(--text)]">
              {displayName(bot.name)}
              {pref.hidden ? "（已隐藏）" : ""}
              {pref.pinned ? "（置顶）" : ""}
            </span>
            <span className="block truncate text-xs text-[var(--dim)]">
              {fnLabel(bot.fn)} · {shortModel(bot.model)}
            </span>
          </span>
          <button
            type="button"
            aria-label={`上移 ${displayName(bot.name)}`}
            disabled={idx <= 0}
            onClick={() => moveBot(list, bot, -1)}
            className={iconBtn(false)}
          >
            <Icon d={ICON.chevUp} size={16} />
          </button>
          <button
            type="button"
            aria-label={`下移 ${displayName(bot.name)}`}
            disabled={idx < 0 || idx >= list.length - 1}
            onClick={() => moveBot(list, bot, 1)}
            className={iconBtn(false)}
          >
            <Icon d={ICON.chevDown} size={16} />
          </button>
          <button
            type="button"
            aria-label={pref.pinned ? `取消置顶 ${displayName(bot.name)}` : `置顶 ${displayName(bot.name)}`}
            aria-pressed={pref.pinned}
            onClick={() => setBotPref(bot.name, { pinned: !pref.pinned })}
            className={iconBtn(pref.pinned)}
          >
            <Icon d={ICON.pin} size={16} />
          </button>
          <button
            type="button"
            aria-label={pref.hidden ? `显示 ${displayName(bot.name)}` : `隐藏 ${displayName(bot.name)}`}
            aria-pressed={pref.hidden}
            onClick={() => setBotPref(bot.name, { hidden: !pref.hidden })}
            className={iconBtn(pref.hidden)}
          >
            <Icon d={pref.hidden ? ICON.eyeOff : ICON.eye} size={16} />
          </button>
        </div>
        <div className="mt-2 flex max-w-full flex-wrap gap-2 sm:pl-6">
          <input
            type="text"
            aria-label={`${displayName(bot.name)} 的名字`}
            placeholder={`名字（现在叫${displayName(bot.name)}，改了就叫新名字）`}
            value={pref.displayName}
            maxLength={40}
            onChange={(e) => setBotPref(bot.name, { displayName: e.target.value })}
            className="min-w-0 flex-1 basis-[130px] rounded-[16px] bg-[var(--surface)] px-2.5 py-1.5 text-sm text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)]"
          />
          <input
            type="text"
            aria-label={`${displayName(bot.name)} 的备注`}
            placeholder="备注"
            value={pref.note}
            maxLength={200}
            onChange={(e) => setBotPref(bot.name, { note: e.target.value })}
            className="min-w-0 flex-1 basis-[130px] rounded-[16px] bg-[var(--surface)] px-2.5 py-1.5 text-sm text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)]"
          />
        </div>
      </div>
    );
  };

  // Long-press reactions, persisted server-side; optimistic so the
  // emoji pins to the bubble the instant she taps it.
  const reactionsQ = useQuery({
    queryKey: ["reactions"],
    queryFn: () => api.getReactions({}),
    staleTime: 30000,
  });
  const setReaction = useMutation({
    mutationFn: (args: { messageKey: string; reaction: string }) =>
      api.setReaction(args),
    onMutate: async (args) => {
      await queryClient.cancelQueries({ queryKey: ["reactions"] });
      queryClient.setQueryData<{ reactions: Record<string, string> }>(
        ["reactions"],
        (old) => {
          const next = { ...(old?.reactions ?? {}) };
          if (args.reaction) next[args.messageKey] = args.reaction;
          else delete next[args.messageKey];
          return { reactions: next };
        },
      );
    },
    onError: () => {
      setNotice("反应没存上，稍后再试。");
      setNoticeAction(null);
      queryClient.invalidateQueries({ queryKey: ["reactions"] });
    },
  });
  const msgActions: MsgActions = {
    reactions: reactionsQ.data?.reactions ?? {},
    toggleReaction: (key, emoji) =>
      setReaction.mutate({
        messageKey: key,
        reaction:
          (reactionsQ.data?.reactions ?? {})[key] === emoji ? "" : emoji,
      }),
    // Quote into the chief composer (rooms override with their own).
    onReply: (who, text) => {
      setComposerMode("send");
      setComposer(
        (cur) =>
          `引用 ${who}：「${text.replace(/\s+/g, " ").slice(0, 160)}」\n${cur}`,
      );
      if (view.kind !== "bot" && view.kind !== "group") openChiefInbox();
      requestAnimationFrame(() => composerRef.current?.focus());
    },
  };

  const panelNav: { id: Panel; label: string; icon: string; meta: string }[] = [
    {
      id: "honors",
      label: "奖惩榜",
      icon: ICON.rank,
      meta: honorRows[0]
        ? `第一 ${displayName(honorRows[0].bot.name)} ${honorRows[0].total} 分`
        : "",
    },
    { id: "vision", label: "愿景导图", icon: ICON.vision, meta: "六条线" },
    { id: "platforms", label: "平台", icon: ICON.platform, meta: `${PLATFORMS.length} 个平台` },
    { id: "disputes", label: "验收与争议", icon: ICON.disputes, meta: verifying ? `等验收 ${verifying}` : "" },
    { id: "replay", label: "以前的情况", icon: ICON.replay2, meta: `${live.data?.history.length ?? 0} 个时间点` },
    {
      id: "budget",
      label: "费用",
      icon: ICON.cost,
      meta: snap?.costs.balanceUsd != null ? `$${snap.costs.balanceUsd.toFixed(2)}` : "",
    },
    { id: "templates", label: "任务模板", icon: ICON.tmpl, meta: "填参填草稿" },
    { id: "daily", label: "日报", icon: ICON.daily2, meta: "" },
    { id: "search", label: "历史搜索", icon: ICON.hsearch, meta: "跳回原处" },
    { id: "feishu", label: "飞书提问", icon: ICON.feishu2, meta: "未绑定" },
    { id: "archlog", label: "日志", icon: ICON.list, meta: "总索引 528 条" },
    { id: "memory", label: "记忆时间线", icon: ICON.clock, meta: "新说法替代旧说法" },
    { id: "skills", label: "技能库", icon: ICON.star, meta: "25 个 · 5 缺说明头" },
    { id: "eval", label: "评测榜", icon: ICON.chart, meta: "按记录算" },
    { id: "browser", label: "浏览器", icon: ICON.site, meta: "只看 · 任务事件" },
    { id: "acp", label: "ACP 接入", icon: ICON.platform, meta: "入口状态" },
    { id: "files", label: "文件", icon: ICON.folder, meta: "工作区 · 互发评审" },
    { id: "events", label: "事件流", icon: ICON.list, meta: "游标补齐不漏不重" },
    { id: "memaudit", label: "记忆审计", icon: ICON.clock, meta: "谁改了记忆可查可撤" },
    { id: "remote", label: "远程直连", icon: ICON.site, meta: "待配对" },
  ];

  return (
    <PrefsContext.Provider value={prefsCtx}>
    <DecisionsContext.Provider value={decisionsCtx}>
    <MsgActionsContext.Provider value={msgActions}>
    <OneScreen
      maxWidth="100%"
      className="relative overflow-hidden bg-[var(--bg)] text-[var(--text)]"
    >
      <OneScreen.Fill className="overflow-hidden">
        {/* Font size scales text only (theme.css html[data-fontscale]):
            no transform/zoom on the page, so icons and layout keep
            their real shapes and reflow instead of distorting. */}
        <div className="flex h-full w-full max-w-none">
      {/* ---------- sidebar: the bot roster ---------- */}
      <aside
        aria-label="bot 列表"
        className={`${mobileOpen ? "hidden" : "flex"} min-h-0 min-w-0 w-full shrink-0 flex-col bg-[var(--sidebar)] md:flex md:w-[300px]`}
      >
        <div className="shrink-0 px-4 pb-2 pt-2 md:pt-4">
          <div className="mt-2 flex max-w-full flex-wrap items-center gap-2 px-1">
            <h2 className="hidden min-w-0 flex-1 truncate text-[22px] font-bold tracking-tight md:block">{consoleTitle}</h2>
            <button
              type="button"
              aria-pressed={editMode}
              aria-label={editMode ? "改完了" : "改这个页面"}
              onClick={() => {
                setEditMode((v) => !v);
                setConfirmReset(false);
              }}
              className={`flex shrink-0 items-center gap-1 rounded-full px-3 py-1.5 text-xs font-medium ${
                editMode
                  ? "bg-[var(--accent)] text-[var(--on-accent)]"
                  : "bg-[var(--hover)] text-[var(--dim)]"
              }`}
            >
              <Icon d={editMode ? ICON.check : ICON.pencil} size={13} />
              {editMode ? "完成" : "编辑"}
            </button>
          </div>
          {editMode && (
            <div className="obs-panel thin-scroll mt-3 max-h-[52dvh] overflow-y-auto rounded-[24px] bg-[var(--surface)] px-5 py-4">
              <p className="flex items-center gap-2 text-xs font-semibold text-[var(--text)]">
                编辑中
                <span role="status" className="font-normal text-[var(--dim)]">
                  {saveState === "saving"
                    ? "保存中…"
                    : saveState === "saved"
                      ? "已自动保存"
                      : saveState === "error"
                        ? "保存失败，改动还在页面上，再改一下重试"
                        : "改动自动保存"}
                </span>
              </p>
              <label className="mt-2 block text-xs text-[var(--dim)]">
                标题
                <input
                  type="text"
                  aria-label="控制台标题"
                  placeholder="工程控制台"
                  value={prefs.title}
                  maxLength={40}
                  onChange={(e) => updatePrefs({ ...prefs, title: e.target.value })}
                  className="mt-1 w-full rounded-lg bg-[var(--surface-alt)] px-2.5 py-1.5 text-sm text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)]"
                />
              </label>
              <div className="mt-2.5 flex max-w-full flex-wrap items-center gap-x-4 gap-y-2">
                <span className="flex max-w-full flex-wrap items-center gap-1.5 text-xs text-[var(--dim)]">
                  密度
                  {(
                    [
                      ["compact", "紧凑"],
                      ["cozy", "宽松"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={prefs.density === id}
                      aria-label={`密度${label}`}
                      onClick={() => updatePrefs({ ...prefs, density: id })}
                      className={`flex min-w-[64px] shrink-0 items-center justify-center whitespace-nowrap rounded-full px-3 py-1.5 text-xs font-medium ${
                        prefs.density === id
                          ? "bg-[var(--accent)] text-[var(--on-accent)]"
                          : "bg-[var(--surface-alt)] text-[var(--dim)]"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </span>
                <span className="flex max-w-full flex-wrap items-center gap-1.5 text-xs text-[var(--dim)]">
                  字号
                  {(
                    [
                      ["s", "小"],
                      ["m", "中"],
                      ["l", "大"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={prefs.fontScale === id}
                      aria-label={`字号${label}`}
                      onClick={() => updatePrefs({ ...prefs, fontScale: id })}
                      className={`flex min-w-[64px] shrink-0 items-center justify-center whitespace-nowrap rounded-full px-3 py-1.5 text-xs font-medium ${
                        prefs.fontScale === id
                          ? "bg-[var(--accent)] text-[var(--on-accent)]"
                          : "bg-[var(--surface-alt)] text-[var(--dim)]"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </span>
                {confirmReset ? (
                  <span className="flex max-w-full flex-wrap items-center gap-1.5 text-xs">
                    <span className="text-[var(--dim)]">恢复默认？改名/备注/置顶/隐藏/排序全清。</span>
                    <button
                      type="button"
                      onClick={() => {
                        updatePrefs(DEFAULT_PREFS);
                        setConfirmReset(false);
                      }}
                      className="rounded-full bg-[var(--red)] px-2.5 py-1 font-medium text-white"
                    >
                      确认恢复
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmReset(false)}
                      className="rounded-full bg-[var(--hover)] px-2.5 py-1 font-medium text-[var(--dim)]"
                    >
                      取消
                    </button>
                  </span>
                ) : (
                  <button
                    type="button"
                    onClick={() => setConfirmReset(true)}
                    className="ml-auto shrink-0 whitespace-nowrap rounded-full bg-[var(--hover)] px-2.5 py-1 text-xs font-medium text-[var(--dim)]"
                  >
                    恢复默认
                  </button>
                )}
              </div>
              <p className="mt-2 text-xs leading-5 text-[var(--dim)]">
                下面每个人可改显示名、加备注、置顶、隐藏，上下移或拖动排序。隐藏的人
                退出编辑后不显示{hiddenCount > 0 ? `（现在隐藏 ${hiddenCount} 个）` : ""}。
              </p>
            </div>
          )}
          <div className="relative mt-2">
            <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--faint)]">
              <Icon d={ICON.search} size={16} />
            </span>
            <input
              ref={searchRef}
              type="search"
              aria-label="找人"
              placeholder="找人"
              value={sideSearch}
              onChange={(e) => setSideSearch(e.target.value)}
              className="w-full rounded-[20px] bg-[var(--surface)] py-2 pl-9 pr-3 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)] focus:border-[var(--faint)] md:text-sm"
            />
          </div>
          <div className="mt-2 flex max-w-full flex-wrap items-center gap-2 px-1 text-xs text-[var(--dim)]">
            <span className="tabular-nums">
              <span className="text-base font-semibold text-[var(--text)]">{bots.length}</span> 个人
              {" · "}
              <span className="text-base font-semibold text-[var(--text)]">{runningBots}</span> 人在干活
            </span>
            <button
              type="button"
              aria-pressed={onlyRunning}
              onClick={() => setOnlyRunning((v) => !v)}
              className={`ml-auto shrink-0 whitespace-nowrap rounded-full px-2.5 py-1 font-medium ${
                onlyRunning
                  ? "bg-[var(--accent)] text-[var(--on-accent)]"
                  : "bg-[var(--hover)] text-[var(--dim)]"
              }`}
            >
              只看正在干活的
            </button>
          </div>
        </div>

        <div ref={sideScrollRef} className="thin-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 pb-2">
          {live.isPending && !snap ? (
            <p className="px-3 py-10 text-center text-sm text-[var(--dim)]">读取中…</p>
          ) : !snap ? (
            <div className="px-3 py-10 text-center">
              <p className="text-sm text-[var(--dim)]">还没有数据。</p>
              <button
                type="button"
                onClick={() => refresh.mutate()}
                className="mt-3 rounded-full bg-[var(--accent)] px-5 py-2 text-sm font-medium text-[var(--on-accent)]"
              >
                从工作区读取
              </button>
            </div>
          ) : (
            <>
              {(
                [
                  {
                    id: "tasks",
                    label: "任务",
                    icon: ICON.branch,
                    sub: `共 ${snap.tasks.length} 件 · 做完 ${doneTasks} 件`,
                    badge: decisionGates > 0 ? `${decisionGates} 等你拍板` : "",
                    active: view.kind === "tasks" || view.kind === "task",
                    run: () => openView({ kind: "tasks" }),
                  },
                  {
                    id: "orchestration",
                    label: "谁等谁",
                    icon: ICON.waits,
                    sub: "谁等谁 · 并排对照",
                    badge: "",
                    active: view.kind === "orchestration",
                    run: () => openView({ kind: "orchestration" }),
                  },
                  {
                    id: "decision",
                    label: "待我定",
                    icon: ICON.gate,
                    sub: decisionGates ? `${decisionGates} 件事等你拍板` : "没有等你拍板的事",
                    badge: decisionGates > 0 ? String(decisionGates) : "",
                    active: view.kind === "decision",
                    run: () => openView({ kind: "decision" }),
                  },
                ] as const
              ).map((item) => (
                <button
                  key={item.id}
                  type="button"
                  aria-label={`打开${item.label}`}
                  aria-current={item.active || undefined}
                  onClick={item.run}
                  className={`flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left ${
                    item.active ? "md:bg-[var(--hover)] hover:bg-[var(--hover)]" : "hover:bg-[var(--hover)]"
                  }`}
                >
                  <span
                    aria-hidden="true"
                    className="grid h-9 w-9 shrink-0 place-items-center rounded-[10px] bg-[var(--surface-alt)] text-[var(--accent)]"
                  >
                    <Icon d={item.icon} size={17} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-2">
                      <span className="text-sm font-medium text-[var(--text)]">{item.label}</span>
                      {item.badge && (
                        <span className="rounded-full bg-[var(--accent)] px-1.5 py-0.5 text-[11px] font-semibold tabular-nums text-[var(--on-accent)]">
                          {item.badge}
                        </span>
                      )}
                    </span>
                    <span className="block truncate text-xs text-[var(--dim)]">{item.sub}</span>
                  </span>
                </button>
              ))}
              <button
                type="button"
                aria-label="打开大家的记录"
                aria-current={view.kind === "group" || undefined}
                onClick={() => openView({ kind: "group" })}
                className={`flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left ${
                  view.kind === "group" ? "md:bg-[var(--hover)] hover:bg-[var(--hover)]" : "hover:bg-[var(--hover)]"
                }`}
              >
                <span
                  aria-hidden="true"
                  className="grid h-9 w-9 shrink-0 place-items-center rounded-[10px] bg-[var(--surface-alt)] text-[var(--accent)]"
                >
                  <Icon d={ICON.records} size={17} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium text-[var(--text)]">大家的记录</span>
                  <span className="block truncate text-sm text-[var(--dim)]">
                    所有人说过的话
                    {groupMeta.total ? ` · ${groupMeta.total} 条` : ""}
                    {snap.messages[0]
                      ? ` · 最近 ${clockText(snap.messages[0].time)}`
                      : ""}
                  </span>
                </span>
              </button>
              <button
                type="button"
                aria-label="打开所有人全景"
                aria-current={view.kind === "fleet" || undefined}
                onClick={() => openView({ kind: "fleet" })}
                className={`flex w-full items-start gap-2.5 rounded-xl px-2.5 py-2 text-left ${
                  view.kind === "fleet" ? "md:bg-[var(--hover)] hover:bg-[var(--hover)]" : "hover:bg-[var(--hover)]"
                }`}
              >
                <span
                  aria-hidden="true"
                  className="grid h-9 w-9 shrink-0 place-items-center rounded-[10px] bg-[var(--surface-alt)] text-[var(--accent)]"
                >
                  <Icon d={ICON.panorama} size={17} />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block text-sm font-medium text-[var(--text)]">所有人全景</span>
                  <span className="block truncate text-xs text-[var(--dim)]">
                    所有人 · 任务 · 往来
                  </span>
                  <span className="block truncate text-xs tabular-nums text-[var(--faint)]">
                    {bots.length} 个人 · {runningBots} 个正在干活{staleBots ? ` · ${staleBots} 个人可能卡住` : ""}
                  </span>
                </span>
              </button>
              {chief && (!searchQ || visibleBots.includes(chief)) &&
                (editMode ? botEditRow(chief, "chief", [chief], true) : botRow(chief, true))}

              {pinnedBots.length > 0 && !searchQ && !onlyRunning && (
                <div className="mt-2">
                  <p className="px-2.5 py-1 text-xs font-semibold text-[var(--dim)]">
                    置顶{" "}
                    <span className="font-normal tabular-nums text-[var(--faint)]">
                      {pinnedBots.length} bot
                    </span>
                  </p>
                  <div className={editMode ? "space-y-1.5" : undefined}>
                    {pinnedBots.map((b) =>
                      editMode ? botEditRow(b, "pinned", pinnedBots) : botRow(b),
                    )}
                  </div>
                </div>
              )}

              {searchQ || onlyRunning ? (
                <div className={`mt-1 ${editMode ? "space-y-1.5" : ""}`}>
                  {visibleBots
                    .filter((b) => b !== chief)
                    .map((b) =>
                      editMode
                        ? botEditRow(b, "search", visibleBots.filter((x) => x !== chief))
                        : botRow(b),
                    )}
                  {visibleBots.length === 0 && (
                    <p className="px-3 py-8 text-center text-sm text-[var(--dim)]">
                      没有这样的人。
                    </p>
                  )}
                </div>
              ) : (
                clusterGroups(
                  bots.filter(
                    (b) =>
                      b !== chief &&
                      !isHidden(b) &&
                      !prefs.bots[b.name]?.pinned,
                  ),
                  fnOrder,
                ).map((g) => {
                  const list = byCustomOrder(g.bots).sort(
                    (x, y) =>
                      Number(y.running) - Number(x.running) ||
                      (parseTime(y.last) ?? 0) - (parseTime(x.last) ?? 0),
                  );
                  if (list.length === 0) return null;
                  const running = list.filter((b) => b.running).length;
                  const isCollapsed = !sideOpen.has(g.fn);
                  return (
                    <div key={g.fn} className="mt-1">
                      <div className="sticky top-0 z-10 flex items-center gap-1 rounded-lg bg-[var(--sidebar)] px-1 py-0.5">
                        <button
                          type="button"
                          aria-expanded={!isCollapsed}
                          aria-label={`${isCollapsed ? "展开" : "收起"}${fnLabel(g.fn)}的 ${list.length} 个人`}
                          onClick={() =>
                            setSideOpen((prev) => {
                              const next = new Set(prev);
                              if (next.has(g.fn)) next.delete(g.fn);
                              else next.add(g.fn);
                              return next;
                            })
                          }
                          className="flex min-h-[48px] min-w-0 flex-1 items-center gap-2 rounded-lg px-1.5 py-1.5 text-left hover:bg-[var(--hover)]"
                        >
                          <span
                            aria-hidden="true"
                            className={`h-2 w-2 shrink-0 rounded-full ${
                              running > 0
                                ? "live-dot bg-[var(--green)]"
                                : "bg-[var(--border)]"
                            }`}
                          />
                          <span className="one-line min-w-0 text-sm font-semibold text-[var(--text)]">
                            {fnLabel(g.fn)}群
                            <span className="ml-1 text-[13px] font-normal text-[var(--faint)]">
                              ({list.length}){running > 0 ? ` · ${running} 人在干活` : ""}
                            </span>
                          </span>
                          <span aria-hidden="true" className={`chevron ml-auto shrink-0 text-[var(--faint)] ${isCollapsed ? "" : "open"}`}>▾</span>
                        </button>
                        <button
                          type="button"
                          aria-label={`进${fnLabel(g.fn)}群聊`}
                          onClick={() =>
                            openRoom(
                              clusterRoomRef(
                                g.fn,
                                bots.filter((b) => b.fn === g.fn && !isHidden(b)),
                                displayName,
                              ),
                            )
                          }
                          className="flex min-h-[48px] shrink-0 items-center gap-1 rounded-full bg-[var(--surface-alt)] px-3 py-1.5 text-[13px] font-medium text-[var(--text)]"
                        >
                          <Icon d={ICON.users} size={14} />
                          群聊
                        </button>
                      </div>
                      <div className={`obs-collapse ${isCollapsed && !editMode ? "" : "open"}`}>
                        <div className={editMode ? "space-y-1.5" : undefined}>
                          {list.map((b) =>
                            editMode ? botEditRow(b, `cluster-${g.fn}`, list) : botRow(b),
                          )}
                        </div>
                      </div>
                    </div>
                  );
                })
              )}
            </>
          )}
        </div>

        <div className="hidden shrink-0 border-t border-[var(--border)] px-2 py-2 md:block">
          <div className="grid grid-cols-5 gap-1">
            {panelNav.map((p) => {
              const selected = view.kind === "panel" && view.panel === p.id;
              return (
                <button
                  key={p.id}
                  type="button"
                  aria-label={`查看${p.label}`}
                  aria-current={selected || undefined}
                  onClick={() => openView({ kind: "panel", panel: p.id })}
                  className={`flex flex-col items-center gap-0.5 rounded-xl px-1 py-1.5 text-xs font-medium ${
                    selected
                      ? "bg-[var(--hover)] text-[var(--text)]"
                      : "text-[var(--dim)] hover:bg-[var(--hover)]"
                  }`}
                >
                  <Icon d={p.icon} size={16} />
                  <span className="one-line max-w-full">{p.label}</span>
                </button>
              );
            })}
          </div>
          <div className="mt-1.5 flex items-center gap-2 px-1.5 text-xs text-[var(--dim)]">
            <span
              aria-hidden="true"
              className={`h-2 w-2 shrink-0 rounded-full ${fresh ? "live-dot bg-[var(--green)]" : "bg-[var(--faint)]"}`}
            />
            <span className="min-w-0 flex-1 truncate">
              {source === "workspace" ? "" : ""}
              {heartbeatAge !== null ? ` · 最后更新 ${ageText(heartbeatAge)}` : ""}
            </span>
            <button
              type="button"
              aria-pressed={auto}
              aria-label={auto ? "暂停自动更新" : "恢复自动更新"}
              onClick={() => setAuto((v) => !v)}
              className="shrink-0 rounded-full bg-[var(--hover)] px-2.5 py-1 font-medium"
            >
              自动{auto ? "开" : "关"}
            </button>
            <button
              type="button"
              aria-label="刷新看看最新情况"
              disabled={refresh.isPending}
              onClick={() => {
                live.refetch();
                routesQ.refetch();
                refresh.mutate();
              }}
              className="shrink-0 rounded-full bg-[var(--accent)] px-3 py-1 font-medium text-[var(--on-accent)] disabled:opacity-50"
            >
              {refresh.isPending ? "派发中…" : "刷新"}
            </button>
          </div>
        </div>
      </aside>

      {/* ---------- main: conversation ---------- */}
      <main
        data-view={view.kind} data-panel={view.kind === "panel" ? view.panel : undefined} className={`wx-main ${mobileOpen ? "flex" : "hidden"} relative min-h-0 min-w-0 flex-1 flex-col md:flex ${chatSurface ? "bg-[var(--chat-bg)]" : "bg-[var(--bg)]"}`}
      >
        <header className={`wx-page-header relative z-20 shrink-0 bg-[var(--bg)] ${view.kind === "room" ? "hidden" : ""}`}>
          {/* Reference top bar: circular floating button left (menu on
              main pages, back on sub pages), centred title, circular
              action right. Desktop keeps title left + text actions. */}
          <div className="mx-auto flex w-full max-w-[768px] items-center justify-between gap-2.5 px-4 pb-1 pt-2 md:justify-start md:px-5 md:py-2.5">
            {["chat", "decision", "tasks", "agents", "more"].includes(view.kind) ? (
              <button
                type="button"
                aria-label="打开菜单"
                aria-expanded={menuOpen}
                onClick={() => setMenuOpen(true)}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.menu} size={22} />
              </button>
            ) : (
              <button
                type="button"
                aria-label="返回上一页"
                onClick={() => {
                  if (view.kind === "profile") openView(profileOrigin.current, true);
                  else {
                    const origin = detailOrigins.current.get(view.kind === "panel" ? `panel:${view.panel}` : view.kind);
                    openView(origin ?? (view.kind === "task" ? {kind:"tasks"} : view.kind === "bot" ? {kind:"chat"} : {kind:"more"}), true);
                  }
                }}
                className={`float-btn ${view.kind === "more-group" || (view.kind === "panel" && detailOrigins.current.get(`panel:${view.panel}`)?.kind === "more-group") ? "" : "md:hidden"}`}
              >
                <Icon d={ICON.back} size={20} />
              </button>
            )}
            <div className="wx-page-title min-w-0 flex-1 text-center md:text-left">
              <h1
className="flex items-center justify-center gap-2 truncate text-base font-bold leading-6 tracking-tight text-[var(--text)] md:justify-start"
              >
                {view.kind === "bot" && currentBot && (
                  <Avatar
                    name={currentBot.name}
                    running={currentBot.running}
                    chief={isChief(currentBot.name, currentBot.fn)}
                    size={32}
                  />
                )}
                <span className="one-line min-w-0">{headerTitle}</span>
              </h1>
              {headerSub && (
                <p
                  className="one-line hidden text-[12px] leading-4 text-[var(--chat-meta)] md:block md:text-xs"
                >
                  {headerSub}
                </p>
              )}
            </div>
            {/* phone right action, per page */}
            {view.kind === "chat" || view.kind === "tasks" ? (
              <button
                type="button"
                aria-label="新建：跟总指挥派活"
                onClick={() => composeToChief("派个活：")}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.plus} size={22} />
              </button>
            ) : view.kind === "more" ? (
              <button
                type="button"
                aria-label="打开设置"
                onClick={() => openView({ kind: "settings" })}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.gear} size={22} />
              </button>
            ) : view.kind === "sites" ? (
              <button
                type="button"
                aria-label="新建站点：跟总指挥说"
                onClick={() => composeToChief("建个新站点：")}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.plus} size={22} />
              </button>
            ) : view.kind === "settings" ? (
              <button
                type="button"
                aria-label="数据从哪来"
                onClick={() => {
                  setNotice(
                    `${source === "workspace" ? "" : ""}${heartbeatAge !== null ? `，最后更新 ${ageText(heartbeatAge)}` : ""}。`,
                  );
                  setNoticeAction(null);
                }}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.info} size={22} />
              </button>
            ) : (
              <button
                type="button"
                aria-label="刷新看看最新情况"
                onClick={() => {
                  live.refetch();
                  routesQ.refetch();
                  queryClient.invalidateQueries({ queryKey: ["messages"] });
                  queryClient.invalidateQueries({ queryKey: ["agent-route"] });
                }}
                className="float-btn md:hidden"
              >
                <Icon d={ICON.refresh} size={20} />
              </button>
            )}
            <span className={`hidden shrink-0 items-center gap-3 text-xs tabular-nums text-[var(--dim)] ${chatSurface ? "" : "md:flex"}`}>
              <span>
                <span className="text-base font-semibold text-[var(--text)]">{runningBots}</span> 人在干活
              </span>
              <span>
                任务{" "}
                <span className="text-base font-semibold text-[var(--text)]">
                  {doneTasks}/{snap?.tasks.length ?? 0}
                </span>
              </span>
            </span>
            <button
              type="button"
              aria-label={editMode ? "改完了" : "改这个页面"}
              aria-pressed={editMode}
              onClick={() => {
                setEditMode((v) => !v);
                setMobileOpen(false);
              }}
              className={`hidden h-9 w-auto shrink-0 items-center gap-1 rounded-full px-3.5 text-sm font-medium md:flex ${
                editMode
                  ? "bg-[var(--accent)] text-[var(--on-accent)]"
                  : "text-[var(--dim)] hover:bg-[var(--surface-alt)]"
              }`}
            >
              <Icon d={editMode ? ICON.check : ICON.pencil} size={16} />
              <span>{editMode ? "改完了" : "改页面"}</span>
            </button>
            <button
              type="button"
              aria-label="刷新看看最新情况"
              onClick={() => {
                live.refetch();
                routesQ.refetch();
                queryClient.invalidateQueries({ queryKey: ["messages"] });
                queryClient.invalidateQueries({ queryKey: ["agent-route"] });
              }}
              className="hidden h-9 w-auto shrink-0 items-center gap-1 rounded-full px-3.5 text-sm font-medium text-[var(--dim)] hover:bg-[var(--surface-alt)] md:flex"
            >
              <Icon d={ICON.refresh} size={16} />
              <span>刷新</span>
            </button>
          </div>
          {view.kind === "group" && groupMeta.kinds.length > 0 && (
            <div className="record-filter mx-auto w-full max-w-[768px] px-3 sm:px-4" role="group" aria-label="记录分类">
              <button
                type="button"
                aria-pressed={kindFilter === ""}
                onClick={() => setKindFilter("")}
                className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
                  kindFilter === ""
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--dim)]"
                }`}
              >
                全部<span className="n">{groupMeta.total}</span>
              </button>
              {groupMeta.kinds.map((k) => (
                <button
                  key={k.name}
                  type="button"
                  aria-pressed={kindFilter === k.name}
                  onClick={() => setKindFilter(kindFilter === k.name ? "" : k.name)}
                  className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
                    kindFilter === k.name
                      ? "bg-[var(--accent)] text-[var(--on-accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--dim)]"
                  }`}
                >
                  {kindLabel(k.name)}<span className="n">{k.count}</span>
                </button>
              ))}
            </div>
          )}
        </header>
        {dataStale && (
          <div
            role="status"
            className="shrink-0 border-b border-[var(--border)] bg-[var(--accent-soft)] px-4 py-2 text-center text-[13px] font-medium leading-5 tabular-nums text-[var(--amber)]"
          >
            数据已过期，正在重新拉取
            {dataMs !== null
              ? ` · 最后更新 ${clockText(new Date(dataMs).toISOString())}（${ageText(dataAge ?? 0)}）`
              : " · 更新时间未知"}
          </div>
        )}

        <div
          ref={scrollRef}
          onScroll={onMainScroll}
          onTouchStart={(e) => {
            const t = e.touches[0];
            const target=e.target as HTMLElement;
            const innerScroll=target.closest(".thin-scroll");
            if(e.touches.length!==1||target.closest("input,textarea,button,a,[role=dialog],.wx-picker,.compact-room-tabs,svg")||(innerScroll&&innerScroll!==e.currentTarget)){touchRef.current=null;return;}
            touchRef.current = { x: t.clientX, y: t.clientY };
          }}
          onTouchCancel={()=>{touchRef.current=null;}}
          onTouchEnd={(e) => {
            const start = touchRef.current;
            touchRef.current = null;
            if (!start || window.innerWidth >= 768) return;
            const t = e.changedTouches[0];
            const dx = t.clientX - start.x;
            const dy = t.clientY - start.y;
            if (Math.abs(dx) < 90 || Math.abs(dy) > 60) return;
            const order = ["chat", "decision", "tasks", "agents", "more"] as const;
            const i = order.indexOf(view.kind as (typeof order)[number]);
            if (i < 0) return;
            const next = order[i + (dx < 0 ? 1 : -1)];
            if (next) openView({ kind: next });
          }}
          className="thin-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain"
        >
          <div
            className={`mx-auto w-full max-w-[768px] px-4 pt-1 sm:px-4 md:pt-4 ${
              view.kind === "room" ? "pb-4" : "pb-8"
            } `}
          >
            {!snap ? (
              <p className="py-16 text-center text-sm text-[var(--dim)]">
                {live.isPending ? "读取中…" : "读不到数据，点左下角刷新再试。"}
              </p>
            ) : view.kind === "chat" ? (
              <div key="chat" className="obs-panel">
                <ChatHome
                  snap={snap}
                  bots={bots.filter((b) => !isHidden(b))}
                  chief={chief}
                  fnOrder={fnOrder}
                  rooms={roomsQ.data?.rooms ?? []}
                  chiefUnreplied={unreplied}
                  onOpenRoom={openRoom}
                  chiefName={chief?.name ?? "总指挥"}
                  runningPeople={runningBots}
                  source={source}
                  heartbeatAge={heartbeatAge}
                  inboxMessages={inboxQ.data?.messages ?? []}
                  onChooseDecision={chooseDecision}
                  onUndoDecision={undoDecision}
                  onWriteOwn={decideTask}
                  onOpenTask={openTask}
                  onTalkTask={talkTask}
                  onBot={openBot}
                  onGoDecision={() => openView({ kind: "decision" })}
                  onGoTasks={() => openView({ kind: "tasks" })}
                  onGoGroup={() => openView({ kind: "group" })}
                  onGoAgents={() => openView({ kind: "agents" })}
                  onQuickAsk={quickAsk}
                  onCompose={composeToChief}
                  onChiefChat={openChiefInbox}
                  onGoPanel={(panel) => {
                    if (panel === "templates") setTemplateRoom(null);
                    openView({ kind: "panel", panel });
                  }}
                  onRefresh={() => {
                    live.refetch();
                    routesQ.refetch();
                    refresh.mutate();
                  }}
                />
              </div>
            ) : view.kind === "agents" ? (
              <div key="agents" className="obs-panel">
                <MobileAgents
                  snap={snap}
                  bots={bots.filter((b) => !isHidden(b))}
                  chief={chief}
                  fnOrder={fnOrder}
                  honors={honorByName}
                  tasks={snap.tasks}
                  rooms={roomsQ.data?.rooms ?? []}
                  dataMs={dataMs}
                  now={now}
                  pushMode={pushMode}
                  realtime={realtime}
                  onOpenRealtime={() => openView({ kind: "panel", panel: "realtime" })}
                  onSingle={openSingle}
                  onProfile={openProfile}
                  onOpenRoom={openRoom}
                  onOpenHonors={() => openView({ kind: "panel", panel: "honors" })}
                />
              </div>
            ) : view.kind === "tasks" ? (
              <div key="tasks" className="obs-panel">
                <GoalEntry snapshot={sansheng}/>
                <div className="md:hidden">
                  <MobileTasks
                    snap={snap}
                    bots={bots.filter((b) => !isHidden(b))}
                    chiefName={chief?.name ?? "总指挥"}
                    onOpenTask={openTask}
                    onTalkTask={talkTask}
                    onGoDecision={() => openView({ kind: "decision" })}
                    onComposeTask={composeTask}
                    onChooseDecision={chooseDecision}
                    onUndoDecision={undoDecision}
                    onWriteOwn={decideTask}
                    onQuickAsk={quickAsk}
                  />
                </div>
                <div className="hidden md:block">
                  <TasksPage
                    snap={snap}
                    bots={bots.filter((b) => !isHidden(b))}
                    chiefName={chief?.name ?? "总指挥"}
                    onOpenTask={openTask}
                    onDecision={() => openView({ kind: "decision" })}
                  />
                </div>
              </div>
            ) : view.kind === "task" ? (
              currentTask ? (
                <div key={view.id} className="obs-panel">
                  <TaskDetail
                    snap={snap}
                    task={currentTask}
                    onBot={openBot}
                    onOpenTask={openTask}
                    onBack={() => openView({ kind: "tasks" })}
                    onDecide={decideTask}
                    onAnnotate={annotateTask}
                    onTalk={talkTask}
                  />
                </div>
              ) : (
                <p className="py-16 text-center text-sm text-[var(--dim)]">
                  任务池里没有这个任务了。
                </p>
              )
            ) : view.kind === "orchestration" ? (
              <div key="orchestration" className="obs-panel">
                <OrchestrationPage
                  snap={snap}
                  onBot={openBot}
                  onOpenTask={openTask}
                  onDecision={() => openView({ kind: "decision" })}
                  onFleet={() => openView({ kind: "fleet" })}
                />
              </div>
            ) : view.kind === "decision" ? (
              <div key="decision" className="obs-panel">
                <div className="md:hidden">
                  <MobileDecision
                    snap={snap}
                    chiefName={chief?.name ?? "总指挥"}
                    unreplied={unreplied}
                    onChooseDecision={chooseDecision}
                    onUndoDecision={undoDecision}
                    onWriteOwn={decideTask}
                    onOpenTask={openTask}
                    onTalkTask={talkTask}
                    onChiefInbox={openChiefInbox}
                  />
                </div>
                <div className="hidden md:block">
                  <DecisionPage
                    snap={snap}
                    chiefName={chief?.name ?? "总指挥"}
                    unreplied={unreplied}
                    onBot={openBot}
                    onOpenTask={openTask}
                    onDecide={decideTask}
                    onChiefInbox={openChiefInbox}
                  />
                </div>
              </div>
            ) : view.kind === "group" ? (
              <div key="group" className="obs-panel">
                <GroupChat
                  queryText={filterText}
                  kind={kindFilter}
                  onResetFilters={()=>{setSearchText("");setKindFilter("");}}
                  auto={auto}
                  chiefName={chief?.name ?? "总指挥"}
                  onBot={openBot}
                  onKinds={(kinds, total, src) => setGroupMeta({ kinds, total, source: src })}
                  onResend={(id) => resendMessage.mutate(id)}
                  resendingId={resendingId}
                  scrollRef={scrollRef}
                />
              </div>
            ) : view.kind === "fleet" ? (
              <div key="fleet" className="obs-panel">
                <FleetPanel
                  snap={snap}
                  bots={bots}
                  chief={chief}
                  fnOrder={fnOrder}
                  sameModel={sameModel}
                  auto={auto}
                  onBot={openProfileByName}
                />
              </div>
            ) : view.kind === "room" ? (
              <div key={view.room.id}>
                <RoomView
                  roomRef={view.room}
                  bots={bots}
                  chief={chief}
                  snap={snap}
                  auto={auto}
                  scrollRef={scrollRef}
                  onOpenRoom={openRoom}
                  onBotDetail={openBot}
                  onProfile={openProfileByName}
                  onChiefChat={openChiefInbox}
                  onRename={(key, name) => setBotPref(key, { displayName: name })}
                  onBack={() => openView(roomOrigins.current.get(view.room.id) ?? {kind:"chat"},true)}
                  highlightId={highlight?.roomId === view.room.id ? highlight.messageId : undefined}
                  pendingDraft={
                    pendingDraft?.roomId === view.room.id
                      ? { text: pendingDraft.text, nonce: pendingDraft.nonce }
                      : null
                  }
                  onOpenTemplates={() => {
                    setTemplateRoom(view.room);
                    openView({ kind: "panel", panel: "templates" });
                  }}
                />
              </div>
            ) : view.kind === "bot" ? (
              currentBot ? (
                <div key={view.name} className="obs-panel">
                  <BotChat
                    bot={currentBot}
                    sameModel={sameModel.get(currentBot.name) ?? null}
                    queryText={filterText}
                    auto={auto}
                    chiefBot={currentBot.name === chief?.name}
                    tabRequest={botTabRequest}
                    onBot={openBot}
                    onSingle={openSingle}
                    onProfile={openProfile}
                    onResend={(id) => resendMessage.mutate(id)}
                    resendingId={resendingId}
                    scrollRef={scrollRef}
                  />
                </div>
              ) : (
                <p className="py-16 text-center text-sm text-[var(--dim)]">
                  名单里没有这个人了。
                </p>
              )
            ) : view.kind === "profile" ? (
              currentBot ? (
                <div key={`profile-${view.name}`} className="obs-panel">
                  <ProfilePage
                    bot={currentBot}
                    snap={snap}
                    chief={chief}
                    honor={honorByName.get(currentBot.name)}
                    awards={awards}
                    onSingle={openSingle}
                    onOpenTask={openTask}
                    onGoTasks={() => openView({ kind: "tasks" })}
                    onGoFiles={() => openView({ kind: "panel", panel: "files" })}
                    onRecords={() => openBot(currentBot.name)}
                  />
                </div>
              ) : (
                <p className="py-16 text-center text-sm text-[var(--dim)]">
                  名单里没有这个人了。
                </p>
              )
            ) : view.kind === "more" ? (
              <div key="more" className="obs-panel">
                <MorePage
                  items={[
                    {
                      label: "站点",
                      meta: "项目和工作区",
                      icon: ICON.site,
                      color: "#9a4b27",
                      run: () => openView({ kind: "sites" }),
                    },
                    {
                      label: "大家的记录",
                      meta: groupMeta.total ? `${groupMeta.total} 条` : "全部往来",
                      icon: ICON.records,
                      color: "#0e9f6e",
                      run: () => openView({ kind: "group" }),
                    },
                    {
                      label: "所有人全景",
                      meta: `${bots.length} 个人 · ${runningBots} 个在干活`,
                      icon: ICON.panorama,
                      color: "#7c5cd6",
                      run: () => openView({ kind: "fleet" }),
                    },
                    {
                      label: "谁等谁",
                      meta: "依赖和并排对照",
                      icon: ICON.waits,
                      color: "#e07b39",
                      run: () => openView({ kind: "orchestration" }),
                    },
                    {
                      label: "实时搜查",
                      meta: realtimeMeta,
                      icon: ICON.search,
                      color: "#9a4b27",
                      run: () => openView({ kind: "panel", panel: "realtime" }),
                    },
                    {
                      label: "三省六部",
                      meta: sansheng ? `流转 ${sansheng.tasks.length} 件 · 封驳 ${sansheng.rejections.length}` : "调度管家制度",
                      icon: ICON.chart,
                      color: "#9a4b27",
                      run: () => openView({ kind: "panel", panel: "sansheng" }),
                    },
                    {
                      label: "数据仪表盘",
                      meta: dashboard ? `工作空间 ${(dashboard.workspaceTotalBytes / 1e9).toFixed(1)} GB · 可清理 ${(dashboard.weights.cleanable.bytes / 1e6).toFixed(0)} MB` : "服务器与各空间占比",
                      icon: ICON.chart,
                      color: "#9a4b27",
                      run: () => openView({ kind: "panel", panel: "dashboard" }),
                    },
                    ...MORE_GROUPS.map(g => ({
                      label: g.label, meta: g.meta, icon: ICON[g.icon], color: "#9a4b27", isGroup: true,
                      run: () => openView({ kind: "more-group", group: g.label }),
                    })),
                    {
                      label: "设置",
                      meta: "账户和常规",
                      icon: ICON.gear,
                      color: "#111111",
                      run: () => openView({ kind: "settings" }),
                    },
                  ]}
                />
              </div>
            ) : view.kind === "more-group" ? (
              <div key={`more-group-${view.group}`} className="obs-panel">
                <MorePage items={(MORE_GROUPS.find(g => g.label === view.group)?.ids ?? []).flatMap(id => {
                  const item = panelNav.find(p => p.id === id);
                  return item ? [{ label: item.label, meta: item.meta, icon: item.icon, color: "#9a4b27", run: () => {
                    if (item.id === "templates") setTemplateRoom(null);
                    openView({ kind: "panel", panel: item.id });
                  } }] : [];
                })} />
              </div>
            ) : view.kind === "settings" ? (
              <div key="settings" className="obs-panel">
                <SettingsPage
                  chiefKey={chief?.name ?? "总指挥"}
                  chiefCn={chiefDisplay}
                  query={settingsQuery}
                  setQuery={setSettingsQuery}
                  footer={`${heartbeatAge !== null ? `最后更新 ${ageText(heartbeatAge)} · ` : ""}${bots.length} 个人 · ${runningBots} 个正在干活${staleBots ? ` · ${staleBots} 个人可能卡住` : ""}`}
                  groups={[
                    [
                      {
                        label: "自定义控制台",
                        icon: ICON.sliders,
                        sub: "标题、字号、密度、每个人的名字和置顶",
                        run: () => {
                          setEditMode(true);
                          setMobileOpen(false);
                        },
                      },
                    ],
                    [
                      {
                        label: "常规",
                        icon: ICON.gear,
                        meta: `字号${prefs.fontScale === "s" ? "小" : prefs.fontScale === "l" ? "大" : "中"}`,
                        run: () => {
                          setEditMode(true);
                          setMobileOpen(false);
                        },
                      },
                      {
                        label: "用量与限额",
                        icon: ICON.chart,
                        meta:
                          snap.costs.balanceUsd != null
                            ? `$${snap.costs.balanceUsd.toFixed(2)}`
                            : "额度",
                        run: () => openView({ kind: "panel", panel: "budget" }),
                      },
                      {
                        label: "平台",
                        icon: ICON.platform,
                        meta: `${PLATFORMS.length} 个`,
                        run: () =>
                          openView({ kind: "panel", panel: "platforms" }),
                      },
                      {
                        label: "奖惩榜",
                        icon: ICON.rank,
                        meta: honorRows[0]
                          ? `第一 ${displayName(honorRows[0].bot.name)}`
                          : "",
                        run: () => openView({ kind: "panel", panel: "honors" }),
                      },
                      {
                        label: "通知",
                        icon: ICON.bell,
                        meta: "未连接",
                        run: () => {
                          setNotice("通知未开启。等你拍板的事在「待我定」里。");
                          setNoticeAction({
                            label: "看待我定",
                            run: () => openView({ kind: "decision" }),
                          });
                        },
                      },
                      {
                        label: "语音",
                        icon: ICON.wave,
                        meta: "未连接",
                        run: () => {
                          setNotice("语音暂不可用，先打字发。");
                          setNoticeAction(null);
                        },
                      },
                      {
                        label: "安全防护",
                        icon: ICON.shield,
                        meta: "队列状态",
                        run: () => openView({ kind: "chat" }),
                      },
                      {
                        label: "存储",
                        icon: ICON.database,
                        meta: `${live.data?.history.length ?? 0} 个时间点`,
                        run: () => openView({ kind: "panel", panel: "replay" }),
                      },
                      {
                        label: "日志与索引",
                        icon: ICON.list,
                        meta: "528 条",
                        run: () => openView({ kind: "panel", panel: "archlog" }),
                      },
                    ],
                    [
                      {
                        label: "任务模板",
                        icon: ICON.tmpl,
                        meta: "填参填草稿",
                        run: () => {
                          setTemplateRoom(null);
                          openView({ kind: "panel", panel: "templates" });
                        },
                      },
                      {
                        label: "日报",
                        icon: ICON.daily2,
                        meta: "",
                        run: () => openView({ kind: "panel", panel: "daily" }),
                      },
                      {
                        label: "历史搜索",
                        icon: ICON.hsearch,
                        meta: "跳回原处",
                        run: () => openView({ kind: "panel", panel: "search" }),
                      },
                      {
                        label: "飞书提问",
                        icon: ICON.feishu2,
                        meta: "未绑定",
                        run: () => openView({ kind: "panel", panel: "feishu" }),
                      },
                      {
                        label: "愿景导图",
                        icon: ICON.vision,
                        meta: "六条线",
                        run: () => openView({ kind: "panel", panel: "vision" }),
                      },
                      {
                        label: "验收与争议",
                        icon: ICON.disputes,
                        meta: verifying ? `等验收 ${verifying}` : "",
                        run: () =>
                          openView({ kind: "panel", panel: "disputes" }),
                      },
                    ],
                    [
                      {
                        label: "自动更新",
                        icon: ICON.refresh,
                        meta: auto ? "开" : "关",
                        run: () => setAuto((v) => !v),
                      },
                      {
                        label: refresh.isPending ? "正在刷新…" : "刷新看看",
                        icon: ICON.refresh,
                        run: () => {
                          live.refetch();
                          routesQ.refetch();
                          refresh.mutate();
                        },
                      },
                      {
                        label: editMode ? "改完了" : "改这个页面",
                        icon: ICON.pencil,
                        run: () => {
                          if (!editMode) setMobileOpen(false);
                          setEditMode(!editMode);
                        },
                      },
                    ],
                  ]}
                />
              </div>
            ) : view.kind === "sites" ? (
              <div key="sites" className="obs-panel">
                <SitesPage
                  snap={snap}
                  bots={bots.filter((b) => !isHidden(b))}
                  fnOrder={fnOrder}
                  tab={sitesTab}
                  setTab={setSitesTab}
                  query={sitesQuery}
                  setQuery={setSitesQuery}
                  open={sitesOpen}
                  setOpen={setSitesOpen}
                  onTasks={() => openView({ kind: "tasks" })}
                  onComposeLine={(name) =>
                    composeToChief(`【站点「${name}」】`)
                  }
                  onOpenRoom={openRoom}
                />
              </div>
            ) : view.kind === "panel" ? (
              <div key={view.panel} className="obs-panel">
                {view.panel === "honors" && (
                  <HonorsPanel
                    snap={snap}
                    bots={bots}
                    chief={chief}
                    awards={awards}
                    score={scoreMeta}
                    onBot={openBot}
                  />
                )}
                {view.panel === "disputes" && <DisputesPanel snap={snap} onBot={openBot} />}
                {(view.panel === "replay"||view.panel==="events")&&<SharedApprovedView label="工作回放中心" initial={view.panel} items={[{id:"replay",label:"历史回放",content:<ReplayPanel snap={snap} history={live.data?.history??[]} onBot={openBot}/>},{id:"events",label:"同步事件",content:<EventsPanel/>}]}/>}
                {view.panel === "vision" && <VisionPanel snap={snap} bots={bots} />}
                {(view.panel === "platforms"||view.panel==="eval"||view.panel==="budget")&&<SharedApprovedView label="模型资源中心" initial={view.panel} items={[{id:"platforms",label:"平台",content:<PlatformsPanel bots={bots} snap={snap}/>},{id:"eval",label:"活动分析",content:<EvalPanel snap={snap} bots={bots}/>},{id:"budget",label:"费用与额度",content:<BudgetPanel
                    snap={snap}
                    history={live.data?.history ?? []}
                    refreshing={refresh.isPending}
                    onRefreshCosts={() => {
                      refresh.mutate();
                      quickAsk(
                        "刷新费用和额度数据。",
                      );
                    }}
                  />}]}/>}
                {view.panel === "templates" && (
                  <TemplatesPanel
                    onUse={useTemplate}
                    targetLabel={templateRoom ? `「${templateRoom.title}」` : `跟${chiefDisplay}的聊天`}
                  />
                )}
                {view.panel === "daily" && <DailyPanel />}
                {view.panel === "archlog" && <ArchLogPanel />}
                {(view.panel === "memory"||view.panel==="memaudit")&&<SharedApprovedView label="记忆中心" initial={view.panel} items={[{id:"memory",label:"记忆与版本",content:<MemoryPanel/>},{id:"memaudit",label:"变更审计",content:<MemoryAuditPanel/>}]}/>}
                {view.panel === "skills" && <SkillsPanel onAsk={quickAsk} />}
                
                {view.panel === "browser" && <BrowserPanel snap={snap} bots={bots.filter((b) => !isHidden(b))} />}
                {view.panel === "acp" && <AcpPanel snap={snap} />}
                {view.panel === "files" && <FilesPanel bots={bots.filter((b) => !isHidden(b))} />}
                
                
                {view.panel === "remote" && <RemotePanel />}
                {view.panel === "realtime" && (
                  <RealtimeSearchPanel
                    data={realtime}
                    onRefresh={() => realtimeQ.refetch()}
                    refreshing={realtimeQ.isFetching}
                  />
                )}
                {view.panel === "sansheng" && (
                  <><GoalEntry resources snapshot={sansheng}/><SanshengPanel data={sansheng}
                    onRefresh={() => sanshengQ.refetch()}
                    refreshing={sanshengQ.isFetching} /></>
                )}
                {view.panel === "dashboard" && (
                  <Suspense fallback={<p className="grp px-5 py-4 text-[14px] text-[var(--dim)]">正在打开数据仪表盘…</p>}>
                    <DashboardPanel data={dashboard}
                      onRefresh={() => dashboardQ.refetch()}
                      refreshing={dashboardQ.isFetching}
                      onOrder={quickAsk} />
                  </Suspense>
                )}
                {view.panel === "search" && <SearchPanel onJump={jumpToHit} />}
                {view.panel === "feishu" && (
                  <FeishuPanel bots={bots} chiefName={chiefDisplay} />
                )}
                
              </div>
            ) : null}
            {routesQ.data?.modelNote && view.kind === "bot" && !chiefChat && (
              <p className="mt-8 text-xs leading-5 text-[var(--faint)]">{cleanRecordText(routesQ.data.modelNote)}</p>
            )}
          </div>
        </div>

        {awayFromBottom && snap && (chiefChat || view.kind === "room" || view.kind === "bot" || view.kind === "group") && (
          <button
            type="button"
            aria-label={newBelow ? "有新消息，回到底部看" : "回到底部"}
            onClick={scrollToBottom}
            className={`mist-strong obs-item absolute right-4 z-20 grid h-12 w-12 place-items-center rounded-full text-[var(--text)] ${
              view.kind === "room" ? "bottom-28" : chiefChat ? "bottom-24" : "bottom-24 md:bottom-32"
            }`}
          >
            <Icon d={ICON.chevDown} size={20} />
            {newBelow && (
              <span aria-hidden="true" className="live-dot absolute right-1 top-1 h-2.5 w-2.5 rounded-full border-2 border-[var(--surface)] bg-[var(--green)]" />
            )}
          </button>
        )}

        {view.kind !== "panel" && view.kind !== "fleet" && view.kind !== "room" && view.kind !== "profile" && snap && (
          <div
            className={`shrink-0 px-3 sm:px-4 ${chatSurface ? "bg-[var(--chat-bg)]" : ""} ${
              view.kind === "chat" || view.kind === "bot" || view.kind === "group"
                ? fullChat
                  ? "pb-safe"
                  : ""
                : "hidden"
            }`}
          >
            <div className="relative mx-auto w-full max-w-[768px] pb-3 pt-1">
              {quickOpen && (
                <div className="obs-item absolute bottom-full left-0 right-0 mb-2 grid grid-cols-5 gap-1.5 rounded-[24px] border border-[var(--chat-line)] bg-[var(--chat-bg)] p-2 shadow-lg">
                  {(
                    [
                      {
                        label: "刷新",
                        icon: ICON.refresh,
                        run: () => {
                          live.refetch();
                          routesQ.refetch();
                          refresh.mutate();
                        },
                      },
                      {
                        label: "派活",
                        icon: ICON.branch,
                        run: () => {
                          setComposerMode("send");
                          setComposer("派个活：");
                          requestAnimationFrame(() =>
                            composerRef.current?.focus(),
                          );
                        },
                      },
                      {
                        label: "查预算",
                        icon: ICON.wallet,
                        run: () => openView({ kind: "panel", panel: "budget" }),
                      },
                      {
                        label: composerMode === "search" ? "说话" : "找话",
                        icon: ICON.search,
                        run: () => {
                          setComposerMode((m) => (m === "send" ? "search" : "send"));
                          setComposerError("");
                        },
                      },
                      {
                        label: "看制度",
                        icon: ICON.list,
                        run: () => {
                          openView({ kind: "chat" });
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
                        setQuickOpen(false);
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
              {atQuery !== null && atMatches.length > 0 && (
                <div className="obs-item absolute bottom-full left-0 right-0 mb-2 overflow-hidden rounded-[24px] bg-[var(--surface)] shadow-lg">
                  {atMatches.map((b) => (
                    <button
                      key={b.name}
                      type="button"
                      aria-label={`打开 ${displayName(b.name)} 的对话`}
                      onClick={() => {
                        setComposer("");
                        setSearchText("");
                        openSingle(b);
                      }}
                      className="flex min-h-[52px] w-full items-center gap-2.5 px-3 py-2 text-left hover:bg-[var(--surface-alt)]"
                    >
                      <Avatar name={b.name} running={b.running} chief={b.name === chief?.name} size={40} />
                      <span className="min-w-0 flex-1 truncate text-sm font-medium">{displayName(b.name)}</span>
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
                  const first = atMatches[0];
                  if (atQuery !== null && first) {
                    setComposer("");
                    setSearchText("");
                    openSingle(first);
                  } else if (composerMode === "send") {
                    doSend();
                  }
                }}
                className="wx-composer flex min-h-[56px] items-end gap-1 border border-[var(--chat-line)] py-1.5 pl-1.5 pr-1.5"
              >
                <button
                  type="button"
                  aria-label={quickOpen ? "收起快捷功能" : "快捷功能：刷新、派活、找话、查预算、看制度"}
                  aria-expanded={quickOpen}
                  onClick={() => setQuickOpen((v) => !v)}
                  className={`grid h-11 w-11 shrink-0 place-items-center rounded-full ${
                    quickOpen
                      ? "bg-[var(--bubble-me)] text-white"
                      : "text-[var(--dim)] hover:bg-[var(--bubble-other)]"
                  }`}
                >
                  <Icon d={ICON.plus} size={22} />
                </button>
                {composerMode === "search" && (
                  <button
                    type="button"
                    aria-label="回到说话"
                    onClick={() => {
                      setComposerMode("send");
                      setComposerError("");
                    }}
                    className="flex min-h-[44px] shrink-0 items-center rounded-full bg-[var(--bubble-me)] px-3.5 text-sm font-medium text-white"
                  >
                    说话
                  </button>
                )}
                {composerMode === "search" ? (
                  <input
                    {...FIELDS.getMessages.query}
                    type="search"
                    aria-label="找这条对话里的话，或输入 @ 找人"
                    placeholder={composerPlaceholder}
                    value={searchText}
                    onChange={(e) => setSearchText(e.target.value)}
                    className="min-w-0 flex-1 bg-transparent py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--chat-meta)]"
                  />
                ) : (
                  <textarea
                    {...FIELDS.sendMessage.text}
                    ref={composerRef}
                    rows={1}
                    aria-label={`跟${chiefDisplay}说话`}
                    placeholder={composerPlaceholder}
                    value={composer}
                    onChange={(e) => {
                      setComposer(e.target.value);
                      setComposerError("");
                      const el = e.target;
                      el.style.height = "auto";
                      el.style.height = `${Math.min(132, el.scrollHeight)}px`;
                    }}
                    onKeyDown={(e) => {
                      if (
                        e.key === "Enter" &&
                        !e.shiftKey &&
                        !e.nativeEvent.isComposing
                      ) {
                        e.preventDefault();
                        const first = atMatches[0];
                        if (atQuery !== null && first) {
                          setComposer("");
                          setSearchText("");
                          openSingle(first);
                        } else {
                          doSend();
                        }
                      }
                    }}
                    className="thin-scroll ph-center max-h-[132px] min-w-0 flex-1 resize-none bg-transparent py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--chat-meta)]"
                  />
                )}
                {searchText && composerMode === "search" && (
                  <button
                    type="button"
                    aria-label="清空过滤"
                    onClick={() => setSearchText("")}
                    className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--bubble-other)]"
                  >
                    <Icon d={ICON.x} size={15} />
                  </button>
                )}
                {composerMode === "send" && !composer.trim() && atQuery === null ? (
                  <button
                    type="button"
                    aria-label="语音输入"
                    onClick={() => {
                      setNotice("语音暂不可用，先打字发。");
                      setNoticeAction(null);
                    }}
                    className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--bubble-other)]"
                  >
                    <Icon d={ICON.mic} size={22} />
                  </button>
                ) : (
                  <button
                    type="submit"
                    aria-label={
                      atQuery !== null
                        ? "打开这个人"
                        : composerMode === "send"
                          ? `发给${chiefDisplay}`
                          : "找"
                    }
                    disabled={composerMode === "send" && sendMessage.isPending}
                    className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] text-white disabled:opacity-50"
                  >
                    <Icon d={ICON.up} size={19} />
                  </button>
                )}
              </form>
              {composerError && (
                <p role="alert" className="pt-1.5 text-center text-xs text-[var(--red)]">
                  {composerError}
                </p>
              )}
            </div>
          </div>
        )}
              </main>
        </div>
      </OneScreen.Fill>

      {notice && (
        <div className="shrink-0 border-t border-[var(--border)] bg-[var(--bg)] px-4">
          <div className="flex items-center gap-2 py-1.5">
            <p role="status" className="obs-item min-w-0 flex-1 text-sm leading-6 text-[var(--dim)]">
              {notice}
            </p>
            {noticeAction && (
              <button
                type="button"
                onClick={() => {
                  noticeAction.run();
                  setNotice("");
                  setNoticeAction(null);
                }}
                className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
              >
                {noticeAction.label}
              </button>
            )}
            <button
              type="button"
              aria-label="关闭提示"
              onClick={() => {
                setNotice("");
                setNoticeAction(null);
              }}
              className="grid h-12 w-12 shrink-0 place-items-center rounded-full text-[var(--dim)] hover:bg-[var(--surface-alt)] md:h-7 md:w-7"
            >
              <Icon d={ICON.x} size={13} />
            </button>
          </div>
        </div>
      )}

      {/* ---------- side big-type menu （照截图） ---------- */}
      {menuOpen && (
        <div
          className="mist-strong absolute inset-0 z-40 flex flex-col md:hidden"
          role="dialog"
          aria-label="菜单"
        >
          <div className="thin-scroll min-h-0 flex-1 overflow-y-auto px-7 pb-4 pt-14">
            <nav aria-label="大菜单" className="space-y-1">
              {(
                [
                  { label: "主页", icon: ICON.home, run: () => openView({ kind: "chat" }) },
                  { label: "总览", icon: ICON.chat, run: () => openView({ kind: "chat" }) },
                  { label: "站点", icon: ICON.site, run: () => openView({ kind: "sites" }) },
                  { label: "任务", icon: ICON.tasks, run: () => openView({ kind: "tasks" }) },
                  {
                    label: "沟通 · 待我定",
                    icon: ICON.gate,
                    badge: decisionGates,
                    run: () => openView({ kind: "decision" }),
                  },
                  { label: "动态 · 谁在干", icon: ICON.users, run: () => openView({ kind: "agents" }) },
                  { label: "更多", icon: ICON.gridDots, run: () => openView({ kind: "more" }) },
                ] as const
              ).map((item) => (
                <button
                  key={item.label}
                  type="button"
                  aria-label={item.label}
                  onClick={() => {
                    setMenuOpen(false);
                    item.run();
                  }}
                  className="flex min-h-[60px] w-full items-center gap-5 py-2 text-left text-[28px] font-semibold leading-9 text-[var(--text)]"
                >
                  <Icon d={item.icon} size={30} />
                  <span className="flex-1">{item.label}</span>
                  {"badge" in item && item.badge > 0 && (
                    <span className="rounded-full bg-[var(--primary)] px-2.5 py-0.5 text-[14px] font-semibold tabular-nums text-white">
                      {item.badge}
                    </span>
                  )}
                </button>
              ))}
            </nav>

            <p className="mt-9 text-[15px] font-medium text-[var(--dim)]">置顶</p>
            <div className="mt-1">
              {chief && (
                <button
                  type="button"
                  aria-label={`跟${chiefDisplay}聊天`}
                  onClick={() => {
                    setMenuOpen(false);
                    openChiefInbox();
                  }}
                  className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--text)]"
                >
                  <Avatar name={chief.name} running={chief.running} chief size={30} />
                  <span className="one-line min-w-0 flex-1">
                    {chiefDisplay}
                    <span className="ml-1.5 text-[13px] text-[var(--faint)]">总指挥</span>
                  </span>
                  {unreplied > 0 && (
                    <span className="rounded-full bg-[var(--primary)] px-2 py-0.5 text-[12px] font-semibold tabular-nums text-white">
                      {unreplied}
                    </span>
                  )}
                </button>
              )}
              {pinnedBots.map((b) => (
                <button
                  key={b.name}
                  type="button"
                  aria-label={`跟${displayName(b.name)}单聊`}
                  onClick={() => {
                    setMenuOpen(false);
                    openSingle(b);
                  }}
                  className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--text)]"
                >
                  <Avatar name={b.name} running={b.running} size={30} />
                  <span className="one-line min-w-0 flex-1">{displayName(b.name)}</span>
                </button>
              ))}
            </div>

            <p className="mt-8 text-[15px] font-medium text-[var(--dim)]">聊天</p>
            <div className="mt-1">
              {(roomsQ.data?.rooms ?? [])
                .filter((r) => r.lastAt)
                .sort((a, b) => (parseTime(b.lastAt) ?? 0) - (parseTime(a.lastAt) ?? 0))
                .slice(0, 6)
                .map((r) => (
                  <button
                    key={r.id}
                    type="button"
                    aria-label={`打开聊天 ${r.title}`}
                    onClick={() => {
                      setMenuOpen(false);
                      if (r.kind === "single" && chief && r.id === `single:${chief.name}`)
                        openChiefInbox();
                      else
                        openRoom({
                          id: r.id,
                          kind: r.kind,
                          title: r.title,
                          members: r.members,
                        });
                    }}
                    className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--text)]"
                  >
                    <span className="shrink-0 text-[var(--dim)]">
                      <Icon d={r.kind === "single" ? ICON.chat : ICON.users} size={22} />
                    </span>
                    <span className="one-line min-w-0 flex-1">{r.title}</span>
                    <span className="shrink-0 text-[13px] tabular-nums text-[var(--faint)]">
                      {listTimeLabel(r.lastAt)}
                    </span>
                  </button>
                ))}
              {(roomsQ.data?.rooms ?? []).filter((r) => r.lastAt).length === 0 && (
                <p className="py-2 text-[15px] text-[var(--dim)]">
                  还没有聊过，点下面新建跟总指挥说话。
                </p>
              )}
              <button
                type="button"
                aria-label="查看全部聊天"
                onClick={() => {
                  setMenuOpen(false);
                  openView({ kind: "chat" });
                }}
                className="flex min-h-[52px] w-full items-center gap-3.5 py-1.5 text-left text-[17px] text-[var(--dim)]"
              >
                <span aria-hidden="true" className="grid w-[22px] place-items-center">
                  ▾
                </span>
                查看全部
              </button>
            </div>
          </div>
          <div className="flex shrink-0 items-center justify-between gap-3 px-5 pb-safe pt-2">
            <button
              type="button"
              aria-label="新建：跟总指挥派活"
              onClick={() => {
                setMenuOpen(false);
                composeToChief("派个活：");
              }}
              className="flex min-h-[56px] items-center gap-2 rounded-full bg-[var(--primary)] px-7 py-3 text-[17px] font-semibold text-white shadow-[0_10px_28px_-8px_rgba(154,75,39,0.45)]"
            >
              <Icon d={ICON.compose} size={20} />
              新建
            </button>
            <div className="flex items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--surface)] p-1.5 shadow-[0_6px_24px_-8px_rgba(0,0,0,0.18)]">
              <button
                type="button"
                aria-label="历史搜索"
                onClick={() => {
                  setMenuOpen(false);
                  openView({ kind: "panel", panel: "search" });
                }}
                className="grid h-12 w-12 place-items-center rounded-full text-[var(--text)] hover:bg-[var(--surface-alt)]"
              >
                <Icon d={ICON.search} size={22} />
              </button>
              <button
                type="button"
                aria-label="打开设置"
                onClick={() => {
                  setMenuOpen(false);
                  openView({ kind: "settings" });
                }}
                className="grid h-12 w-12 place-items-center rounded-full text-[var(--text)] hover:bg-[var(--surface-alt)]"
              >
                <Icon d={ICON.gear} size={22} />
              </button>
            </div>
          </div>
          <button
            type="button"
            aria-label="关闭菜单"
            onClick={() => setMenuOpen(false)}
            className="float-btn absolute right-4 top-4"
          >
            <Icon d={ICON.x} size={20} />
          </button>
        </div>
      )}

      {/* ---------- phone: fixed bottom navigation, exactly 5 ---------- */}
      <div className={`relative z-30 shrink-0 pb-safe md:hidden ${fullChat ? "hidden" : ""}`}>
        <nav aria-label="主导航" className="tabbar mist">
          <div className="tabbar-grid">
            {(
              [
                {
                  id: "chat",
                  label: "总览",
                  icon: ICON.tabChat,
                  active: mobileOpen && (view.kind === "chat" || view.kind === "room" || chiefChat),
                  badge: unreplied,
                  run: () => openView({ kind: "chat" }),
                },
                {
                  id: "decision",
                  label: "沟通",
                  icon: ICON.tabGate,
                  active: mobileOpen && view.kind === "decision",
                  badge: decisionGates,
                  run: () => openView({ kind: "decision" }),
                },
                {
                  id: "tasks",
                  label: "任务",
                  icon: ICON.tabTasks,
                  active: mobileOpen && (view.kind === "tasks" || view.kind === "task"),
                  badge: openTasks,
                  run: () => openView({ kind: "tasks" }),
                },
                {
                  id: "agents",
                  label: "动态",
                  icon: ICON.tabAgents,
                  active: mobileOpen && (view.kind === "agents" || view.kind === "bot" || view.kind === "profile"),
                  badge: 0,
                  run: () => openView({ kind: "agents" }),
                },
                {
                  id: "more",
                  label: "更多",
                  icon: ICON.tabMore,
                  active:
                    mobileOpen &&
                    (view.kind === "more" ||
                      view.kind === "more-group" ||
                      view.kind === "settings" ||
                      view.kind === "sites" ||
                      view.kind === "panel" ||
                      view.kind === "group" ||
                      view.kind === "fleet" ||
                      view.kind === "orchestration"),
                  badge: verifying,
                  run: () => openView({ kind: "more" }),
                },
              ] as const
            ).map((tab, ti, all) => (
              <button
                key={tab.id}
                type="button"
                aria-label={tab.label}
                aria-current={tab.active || undefined}
                onClick={tab.run}
                data-on={tab.active || undefined}
                className="tab-btn"
              >
                {ti === 0 && (
                  <span
                    aria-hidden="true"
                    className="tab-slider"
                    style={{
                      "--ti": all.findIndex((t) => t.active),
                      opacity: all.some((t) => t.active) ? 1 : 0,
                    } as React.CSSProperties}
                  />
                )}
                <span className="tab-inner">
                  <span
                    className="tab-ico"
                  >
                    <TabIcon name={tab.icon} size={24} />
                    {tab.badge > 0 && (
                      <span key={tab.badge} className="tab-badge">
                        {tab.badge}
                      </span>
                    )}
                  </span>
                  <span
                    className="tab-label"
                  >
                    {tab.label}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </nav>
      </div>
    </OneScreen>
    </MsgActionsContext.Provider>
    </DecisionsContext.Provider>
    </PrefsContext.Provider>
  );
}
