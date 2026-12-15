import {
createContext,
useContext,
useDeferredValue,
useEffect,
useId,
useMemo,
useRef,
useState,
type ReactNode,
} from "react";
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

type Panel = "events" | "memaudit" | "remote" | "honors" | "vision" | "platforms" | "disputes" | "replay" | "budget" | "templates" | "daily" | "search" | "feishu" | "archlog" | "memory" | "skills" | "eval" | "browser" | "acp" | "files" | "realtime" | "sansheng";
type View =
  | { kind: "chat" }
  | { kind: "more" }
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
        className="mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-60"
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
  // Placeholders (示例甲) still get a friendly name.
  const isDisplayName = (s: string) =>
    /^[\u4e00-\u9fa5]{2,6}$/.test(s) && !s.startsWith("示例");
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
      className="relative grid shrink-0 select-none place-items-center self-start bg-[var(--surface-alt)]"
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
  const streamed = useStreamedText(text, open && long);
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
          onClick={() => setOpen(true)}
          className={`mt-0.5 flex min-h-[40px] items-center gap-1.5 py-1 text-left text-sm font-medium ${tone === "me" ? "text-white/90 underline underline-offset-2" : tone === "other" ? "text-[var(--bubble-me)]" : "text-[var(--accent)]"}`}
        >
          <span>展开全文</span>
          <span className={`shrink-0 tabular-nums text-[13px] font-normal ${tone === "me" ? "text-white/70" : "text-[var(--faint)]"}`}>
            共 {text.length} 字 ▾
          </span>
        </button>
      </div>
    );
  }
  return (
    <div className="min-w-0">
      <div onClick={streamed.done ? undefined : streamed.finish}>
        <MarkdownText text={streamed.shown} dim={dim} />
        {!streamed.done && (
          <span aria-hidden="true" className="think-cursor text-[var(--faint)]">▍</span>
        )}
      </div>
      <button
        type="button"
        aria-expanded={true}
        aria-label="收起这条长消息"
        onClick={() => setOpen(false)}
        className="mt-0.5 flex min-h-[44px] items-center gap-1.5 py-1 text-left text-sm font-medium text-[var(--accent)]"
      >
        <span>收起</span>
        <span className="shrink-0 tabular-nums text-[13px] font-normal text-[var(--faint)]">
          共 {text.length} 字 ▴
        </span>
      </button>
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
  ppt: "演示文件", pptx: "演示文件", txt: "文本文件", csv: "表格文件",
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
        <span className="one-line block text-[16px] font-medium leading-6 text-[var(--text)]">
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
  return file.url ? (
    <a href={file.url} target="_blank" rel="noreferrer" className={cls} aria-label={`打开文件 ${file.name}`}>
      {inner}
    </a>
  ) : (
    <div className={cls} role="img" aria-label={`文件 ${file.name}${file.size ? `，${file.size}` : ""}，没有附件，点不开`}>
      {inner}
    </div>
  );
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
}: {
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
  const [selecting, setSelecting] = useState(false);
  const current = reactions[msgKey] ?? "";
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      ta.remove();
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
      className={`grid h-12 w-12 place-items-center rounded-full text-[26px] leading-none ${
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
      className="flex min-h-[56px] w-full items-center gap-4 px-5 py-3 text-left text-[17px] text-[var(--text)] hover:bg-[var(--surface-alt)]"
    >
      <Icon d={icon} size={22} />
      <span className="flex-1">{label}</span>
    </button>
  );
  return (
    <div
      className="fixed inset-0 z-50 flex flex-col items-center justify-center gap-3 bg-black/35 px-5 backdrop-blur-[2px]"
      role="dialog"
      aria-label={`消息菜单：${who}的话`}
      onClick={onClose}
    >
      <div
        className="flex max-w-full flex-col items-center gap-3"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="obs-item flex items-center gap-0.5 rounded-full bg-[var(--surface)] px-2 py-1.5 shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
          {REACTION_BAR.map(reactBtn)}
          <button
            type="button"
            aria-label={more ? "收起更多表情" : "更多表情"}
            aria-expanded={more}
            onClick={() => setMore((v) => !v)}
            className={`grid h-12 w-12 place-items-center rounded-full ${
              more ? "bg-[var(--hover)] text-[var(--text)]" : "text-[var(--dim)]"
            }`}
          >
            <Icon d={ICON.smile} size={26} />
          </button>
        </div>
        {more && (
          <div className="obs-item flex items-center gap-0.5 rounded-full bg-[var(--surface)] px-2 py-1.5 shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
            {REACTION_MORE.map(reactBtn)}
          </div>
        )}
        <div
          className={`max-h-[34dvh] w-[min(340px,86vw)] overflow-y-auto rounded-[24px] px-4 py-3 text-[16px] leading-[1.55] shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)] ${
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
        </div>
        {selecting ? (
          <div className="obs-item w-[min(300px,86vw)] overflow-hidden rounded-[24px] bg-[var(--surface)] shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
            <p className="px-5 pb-1 pt-4 text-[14px] leading-5 text-[var(--dim)]">
              在上面的文字上长按，选好要复制的那段。
            </p>
            {menuRow("复制全部", ICON.copy, copy)}
            {menuRow("完成", ICON.check, onClose)}
          </div>
        ) : (
          <div className="obs-item w-[min(300px,86vw)] overflow-hidden rounded-[24px] bg-[var(--surface)] py-1.5 shadow-[0_12px_40px_-8px_rgba(0,0,0,0.35)]">
            {onReply &&
              menuRow("回复", ICON.reply, () => {
                onReply(who, text);
                onClose();
              })}
            {menuRow(copied ? "已复制" : "复制", ICON.copy, copy)}
            {menuRow("选择文本", ICON.list, () => setSelecting(true))}
            {onFavorite &&
              menuRow("收藏为模板", ICON.template, () => {
                onFavorite();
                onClose();
              })}
          </div>
        )}
      </div>
    </div>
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
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const startXY = useRef<{ x: number; y: number } | null>(null);
  const openedAt = useRef(0);
  const key = msgKey ?? msgHashKey(who, text);
  const reaction = reactions[key] ?? "";
  const clearTimer = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };
  const openMenu = () => {
    openedAt.current = Date.now();
    setMenuOpen(true);
  };
  return (
    <div className={`flex w-full min-w-0 flex-col gap-1.5 ${mine ? "items-end" : "items-start"}`}>
      {rest && (
        <div className="relative max-w-full">
          <div
            className={`chat-bubble ${mine ? "chat-bubble-me" : "chat-bubble-other"} max-w-full select-none rounded-[20px] px-4 py-3 text-left [-webkit-touch-callout:none] ${
              mine
                ? "bg-[var(--bubble-me)] text-[var(--on-bubble-me)]"
                : "bg-[var(--bubble-other)] text-[var(--text)]"
            } ${reaction ? "mb-3" : ""}`}
            onPointerDown={(e) => {
              startXY.current = { x: e.clientX, y: e.clientY };
              clearTimer();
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
              limit={360}
              tone={mine ? "me" : "other"}
              streamOnMount={streamOnMount}
            />
          </div>
          {reaction && (
            <button
              type="button"
              aria-label={`取消反应 ${reaction}`}
              onClick={() => toggleReaction(key, reaction)}
              className={`absolute -bottom-3 grid h-8 min-w-8 place-items-center rounded-full border border-[var(--border)] bg-[var(--surface)] px-1.5 text-[15px] leading-none shadow-[0_4px_14px_rgba(0,0,0,0.14)] ${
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
        className="h-1.5 w-24 overflow-hidden rounded-full bg-[var(--surface-alt)]"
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
    <div className="rounded-2xl bg-[var(--surface-alt)] px-3.5 py-3">
      <p
        className="text-[24px] font-semibold leading-none tabular-nums"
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
}: {
  m: Message;
  onBot: (name: string) => void;
  // Same sender as the message above: no repeated avatar/name, tight
  // 6px spacing; a new sender gets 18px of air. runEnd carries the
  // quiet meta line (kind / who it was for / time) under the bubble.
  continued?: boolean;
  runEnd?: boolean;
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
  if (!mine && m.to && m.to !== "我") {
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
          className="grid min-h-[44px] min-w-[44px] shrink-0 place-items-start justify-items-start"
        >
          <Avatar name={m.from} chief={isChief(m.from, m.fn)} size={36} />
        </button>
      )}
      <div className="min-w-0 max-w-[78%] sm:max-w-[68%]">
        {!continued && (
          <p className="mb-1 px-1 text-[13px] font-medium leading-4 text-[var(--dim)]">
            <button type="button" onClick={() => onBot(m.from)} className="min-h-0 hover:underline">
              {displayName(m.from)}
            </button>
          </p>
        )}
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

function LoadEarlier({
  shown,
  total,
  label,
  onMore,
}: {
  shown: number;
  total: number;
  label: string;
  onMore: () => void;
}) {
  if (total <= shown) return null;
  return (
    <div className="flex justify-center py-3">
      <button
        type="button"
        onClick={onMore}
        className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-5 py-2.5 text-[15px] font-medium text-[var(--text)] hover:bg-[var(--hover)]"
      >
        看更早的
        <span className="ml-2 tabular-nums text-[var(--dim)]">
          {shown} / {total} {label}
        </span>
      </button>
    </div>
  );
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
  auto: boolean;
  chiefName: string;
  onBot: (name: string) => void;
  onKinds: (kinds: { name: string; count: number }[], total: number, source: string) => void;
  onResend: (id: string) => void;
  resendingId: string;
  scrollRef: React.RefObject<HTMLDivElement | null>;
}) {
  const [limit, setLimit] = useState(60);
  const deferred = useDeferredValue(queryText);
  const q = useQuery({
    queryKey: ["messages", "group", deferred, kind, limit],
    queryFn: () =>
      api.getMessages({ offset: 0, limit, query: deferred, kind, agent: "" }),
    refetchInterval: auto ? 8000 : false,
    refetchIntervalInBackground: false,
  });
  const data = q.data;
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

  if (q.isPending) return <p className="py-16 text-center text-sm text-[var(--dim)]">读取群聊…</p>;
  if ((!data || messages.length === 0) && !showInbox) {
    return (
      <p className="py-16 text-center text-sm text-[var(--dim)]">
        {deferred || kind ? "没有符合的消息，换个词试试。" : "还没有通信记录。"}
      </p>
    );
  }
  return (
    <div>
      {data && messages.length > 0 && (
        <>
          <LoadEarlier
            shown={messages.length}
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
              <div key={m.id}>
                {showTimeDivider(prev?.time ?? "", m.time) && <ChatTimeDivider value={m.time} />}
                <MessageRow m={m} onBot={onBot} continued={continued} runEnd={runEnd} />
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
    queryFn: () => api.getAgentRoute({ name: bot.name, query: deferred, limit }),
    refetchInterval: auto ? 10000 : false,
    refetchIntervalInBackground: false,
    enabled: tab === "route",
  });
  const traffic = useQuery({
    queryKey: ["messages", "bot", bot.name, deferred, limit],
    queryFn: () =>
      api.getMessages({ offset: 0, limit, query: deferred, kind: "", agent: bot.name }),
    refetchInterval: auto ? 10000 : false,
    refetchIntervalInBackground: false,
    enabled: tab === "traffic",
  });
  const nodes = route.data?.nodes ?? [];
  const trafficMsgs = useMemo(
    () => [...(traffic.data?.messages ?? [])].reverse(),
    [traffic.data?.messages],
  );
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
          <div className="mb-3 flex gap-2">
            <button
              type="button"
              aria-label={`跟${displayName(bot.name)}单聊派活`}
              onClick={() => onSingle(bot)}
              className="flex min-h-[52px] flex-1 items-center justify-center gap-2 rounded-full bg-[var(--bubble-me)] px-4 py-3 text-base font-semibold text-white"
            >
              <Icon d={ICON.chat} size={18} />
              跟{displayName(bot.name)}单聊派活
            </button>
            <button
              type="button"
              aria-label={`看${displayName(bot.name)}的档案`}
              onClick={() => onProfile(bot)}
              className="flex min-h-[52px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-5 py-3 text-base font-semibold text-[var(--text)]"
            >
              档案
            </button>
          </div>
        </>
      )}
      <div className="sticky top-0 z-10 -mt-1 bg-[var(--chat-bg)] py-2">
        <div className="flex w-full rounded-full bg-[var(--bubble-other)] p-0.5 sm:w-auto" role="tablist" aria-label="看他的哪部分">
          {(
            [
              ["route", "他说过的话"],
              ["traffic", "跟别人的往来"],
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
        route.isPending ? (
          <p className="py-16 text-center text-sm text-[var(--dim)]">读取对话…</p>
        ) : nodes.length === 0 ? (
          <p className="py-16 text-center text-sm text-[var(--dim)]">
            {deferred ? "没有找到这样的话。" : "他还没有留下记录。"}
          </p>
        ) : (
          <div>
            <LoadEarlier
              shown={nodes.length}
              total={route.data?.matched ?? nodes.length}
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
      ) : traffic.isPending ? (
        <p className="py-16 text-center text-[15px] text-[var(--dim)]">正在打开…</p>
      ) : trafficMsgs.length === 0 ? (
        <p className="py-16 text-center text-sm text-[var(--dim)]">没有他跟别人的往来记录。</p>
      ) : (
        <div>
          <LoadEarlier
            shown={trafficMsgs.length}
            total={traffic.data?.matched ?? trafficMsgs.length}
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
  const rows: { label: string; value: string; mono?: boolean }[] = [
    { label: "现在怎样", value: plainTaskSentence(t, now) },
    {
      label: "最后动静",
      value: t.lastActivityAt
        ? `${clockText(t.lastActivityAt)} · ${activityText(t, now)}`
        : "无活动记录",
    },
    { label: "分支", value: t.branch || "还没接上，看不到", mono: !!t.branch },
    { label: "单独的工作间", value: t.worktree || "还没接上，看不到", mono: !!t.worktree },
    {
      label: "改过的文件",
      value:
        t.filesModified.length > 0
          ? `${t.filesModified.length} 个文件`
          : "还没接上，看不到",
    },
    { label: "改动大概", value: t.diffSummary || "还没接上，看不到" },
    { label: "预览", value: t.previewUrl || "还没接上，看不到", mono: !!t.previewUrl },
  ];
  return (
    <div className="space-y-1.5">
      {rows.map((r) => (
        <p key={r.label} className="flex flex-wrap gap-x-2 text-sm leading-6">
          <span className="w-24 shrink-0 text-[var(--faint)]">{r.label}</span>
          <span
            className={`min-w-0 flex-1 break-all ${
              r.value === "还没接上，看不到" || r.value === "无活动记录"
                ? "text-[var(--faint)]"
                : "text-[var(--text)]"
            } ${r.mono ? "font-mono text-[13px]" : ""}`}
          >
            {r.value}
          </span>
        </p>
      ))}
      {t.filesModified.length > 0 && (
        <p className="break-all pl-24 font-mono text-[13px] leading-5 text-[var(--dim)]">
          {t.filesModified.join("  ")}
        </p>
      )}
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
        看的是真实记录
        {!snap.orca.connected
          ? " · Orca 还没接上：分支、工作间、改动、预览暂时看不到"
          : expired
            ? ` · Orca 快照已过期（停在 ${clockText(snap.orca.readAt)}，${ageText(age ?? 0)}），服务未启动（按需启停，闲时不开是正常），里面的活不算在跑`
            : ` · Orca 已接上，里面有 ${snap.orca.tasks.length} 件活（聊天页能看）${age !== null ? ` · 数据 ${ageText(age)}` : ""}`}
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
          <p className="py-12 text-center text-sm text-[var(--dim)]">没有符合的任务。</p>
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
  const compared = compare
    .map((id) => byId.get(id))
    .filter((t): t is Task => !!t);
  const toggleCompare = (id: string) =>
    setCompare((cur) => (cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id].slice(-4)));

  return (
    <div>
      <OrcaSourceLine snap={snap} />
      <div className="mt-3 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
        <Plaque value={String(snap.tasks.length)} label="一共多少件事" />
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
          <span className="font-normal tabular-nums text-[var(--faint)]">{withDeps.length} 件要先等别人</span>
        </h3>
        {withDeps.length === 0 ? (
          <p className="py-3 text-sm text-[var(--dim)]">现在没有谁在等谁。</p>
        ) : (
          <div className="mt-1 divide-y divide-[var(--border)]">
            {withDeps.map((t) => {
              const blockers = t.dependsOn
                .map((d) => byId.get(d))
                .filter((d): d is Task => !!d && d.status !== "DONE");
              return (
                <div key={t.id} className="py-3">
                  <p className="flex flex-wrap items-center gap-2">
                    <StatusDot status={t.status} stale={taskStale(t, now)} />
                    <button
                      type="button"
                      onClick={() => onOpenTask(t)}
                      className="min-w-0 text-left text-base font-medium text-[var(--text)] hover:underline"
                    >
                      {plainTaskTitle(t)}
                    </button>
                    <span className="text-[13px] text-[var(--dim)]">{waitingLabel(t, now)}</span>
                    {blockers.length > 0 && t.status !== "DONE" && (
                      <span className="text-[13px] font-medium text-[var(--amber)]">
                        等{blockers.map((b) => `「${plainTaskTitle(b)}」`).join("、")}先做完
                      </span>
                    )}
                  </p>
                  <p className="mt-1.5 flex flex-wrap items-center gap-1.5 pl-4 text-sm text-[var(--dim)]">
                    等谁先做完：
                    {t.dependsOn.map((d) => {
                      const dep = byId.get(d);
                      return (
                        <button
                          key={d}
                          type="button"
                          disabled={!dep}
                          onClick={() => dep && onOpenTask(dep)}
                          className="flex items-center gap-1.5 rounded-full bg-[var(--surface-alt)] px-2.5 py-1 font-mono text-[13px] font-medium text-[var(--text)] disabled:opacity-50"
                        >
                          {dep && <StatusDot status={dep.status} stale={taskStale(dep, now)} />}
                          {dep ? `${plainTaskTitle(dep)} · ${STATUS_LABEL[dep.status]}` : "还没登记的事"}
                        </button>
                      );
                    })}
                  </p>
                </div>
              );
            })}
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
            记着在做、但超过 10 分钟没动静的，按可能卡住算；超 30 分钟是旧记录，不冒充正在做。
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
  if (/[\u4e00-\u9fff]/.test(t.title))
    return (
      cleanRecordText(t.title)
        .replace(/^[A-Za-z]{1,4}-?\d+[A-Za-z]?\s*[·:：-]\s*/, "")
        .replace(/\b[A-Z]\d{2}[A-Z]\b/g, "")
        .replace(/\bV\d+\b/g, "新版")
        .replace(/^这件事\s+/, "")
        .replace(/\bcomms\b/gi, "通信记录")
        .replace(/\bmodel\b/gi, "模型")
        .trim() || "一件事"
    );
  const fromAcceptance = cleanRecordText(t.acceptance)
    .split(/[；。]/)[0]
    ?.trim();
  if (fromAcceptance && /[\u4e00-\u9fff]/.test(fromAcceptance))
    return fromAcceptance.length > 42
      ? `${fromAcceptance.slice(0, 42)}…`
      : fromAcceptance;
  return "一件事";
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
  const [sent, setSent] = useState(justDecided[t.id] ?? "");
  const [undoing, setUndoing] = useState(false);
  const [error, setError] = useState("");
  const [showDetail, setShowDetail] = useState(false);
  // One tap decides and saves; no second 发送 button to miss.
  const choose = async (option: string) => {
    if (sending || sent) return;
    setSending(option);
    setError("");
    try {
      await onChoose(t, option);
      setSent(option);
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。再点一次。`,
      );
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
  const quick = options.slice(0, 2);
  const rest = options.slice(2);
  return (
    <div className="obs-item rounded-[24px] bg-[var(--surface)] px-5 py-5 ring-1 ring-[var(--accent)]">
      <div className="flex items-center gap-2.5">
        <Avatar name={chiefName} chief size={36} />
        <p className="min-w-0 flex-1 text-[15px] font-semibold text-[var(--text)]">
          {t.owner ? `${displayName(t.owner)}在等你定` : "有件事等你定"}
        </p>
        <span className="shrink-0 text-[13px] tabular-nums text-[var(--faint)]">
          {activityText(t, now)}
        </span>
      </div>
      <p className="mt-2 text-[17px] font-semibold leading-snug text-[var(--text)]">
        {plainTaskTitle(t)}
      </p>
      {t.acceptance && plainTaskTitle(t) !== cleanRecordText(t.acceptance).split(/[；。]/)[0]?.trim() && (
        <div className="mt-1.5">
          <ExpandableText text={cleanRecordText(t.acceptance)} />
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
            className="mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-60"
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
                onClick={() => void choose(option.value)}
                className={`flex min-h-[52px] flex-1 items-center justify-center rounded-full px-5 py-3 text-center text-[16px] font-medium disabled:opacity-60 ${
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
          <button
            type="button"
            aria-expanded={more}
            onClick={() => setMore((v) => !v)}
            className="mt-1 flex min-h-[44px] w-full items-center justify-center gap-1 text-[14px] text-[var(--dim)]"
          >
            {more ? "收起" : "其他回答"}
            <span aria-hidden="true" className={`chevron ${more ? "open" : ""}`}>▾</span>
          </button>
          {more && (
          <div className="obs-item space-y-2">
            {rest.map((option) => (
              <button
                key={option.value}
                type="button"
                aria-label={`决定：${option.label}（${plainTaskTitle(t)}）`}
                disabled={!!sending}
                onClick={() => void choose(option.value)}
                className={`flex min-h-[56px] w-full items-center justify-center rounded-full px-5 py-3 text-center text-[16px] font-medium disabled:opacity-60 ${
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
                void choose(`我的回答：${v}`);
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
                className="flex min-h-[52px] shrink-0 items-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
              >
                回答
              </button>
            </form>
            <button
              type="button"
              aria-label={`回会话里聊这件事（${plainTaskTitle(t)}）`}
              disabled={!!sending}
              onClick={() => onWriteOwn(t)}
              className="flex min-h-[56px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-5 py-3 text-center text-[16px] font-medium text-[var(--dim)] ring-1 ring-[var(--border)] disabled:opacity-60"
            >
              回会话里聊这件事…
            </button>
          </div>
          )}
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
      {showDetail && (
          <div className="obs-item space-y-2 border-t border-[var(--border)] pt-3 text-[15px] leading-6 text-[var(--dim)]">
            {t.acceptance && <p>要定的是：{cleanRecordText(t.acceptance)}</p>}
            {t.evidence && <p>已经做到哪了：{cleanRecordText(t.evidence)}</p>}
            <button
              type="button"
              aria-label={`打开完整页：${plainTaskTitle(t)}`}
              onClick={() => onOpen(t)}
              className="flex min-h-[48px] w-full items-center justify-center rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
            >
              打开完整页
            </button>
          </div>
      )}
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
  const notConnected = "还没接上，看不到";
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
              Orca 还没接上，所以分支、工作间、改动这些暂时看不到，不瞎编。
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
  const [open, setOpen] = useState(false);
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
            <div className="obs-item mt-3 space-y-3 border-t border-[var(--border)] pt-3">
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
      {t.filesModified.length > 0 && (
        <div className="mt-2.5">
          <p className="text-sm font-medium text-[var(--dim)]">
            改过的文件（{t.filesModified.length}）
          </p>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {t.filesModified.slice(0, open ? 200 : 6).map((f) => (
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
              {t.spec && (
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
              <div>
                <p className="text-sm font-medium text-[var(--faint)]">
                  改动（diff）
                </p>
                {t.diffText ? (
                  <pre className="thin-scroll mt-1.5 max-h-72 overflow-auto rounded-xl bg-[var(--surface-alt)] p-3 text-[13px] leading-5 text-[var(--text)]">
                    {t.diffText}
                  </pre>
                ) : (
                  <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
                    工作间里现在没有没提交的改动，或者改动读不到。
                  </p>
                )}
              </div>
            </div>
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
// 直读 orca-trial/sessions-live.json 与 cost-live.json（服务端合并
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
// sessions-live 时明标水位还没接上，只显示累计用量不冒充上下文。
function SessionsLiveCard({ snap }: { snap: Snapshot }) {
  const live = snap.sessionsLive;
  const ctx = snap.contextLive;
  const [showIdle, setShowIdle] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  if (!live.generatedAt && !ctx.generatedAt) {
    return (
      <section aria-label="会话实时态" className="grp px-5 py-4">
        <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
          会话实时态和上下文水位都还没读到
        </p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          sessions-live.json / context-live.json 还没接上或读不到，下面的人数是按活动记录算的，水位数字不编造。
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
        className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 py-1.5 text-[14px] leading-5"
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
          <ContextWaterLine s={s} autoCompact={ctx.policy.autoCompact} />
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
        {primary.length > 0 && (
          <ul className="grp-divide mt-2 border-t border-[var(--border)]">
            {primary.map(row)}
          </ul>
        )}
        {idle.length > 0 && (
          <>
            <button
              type="button"
              aria-expanded={showIdle}
              aria-label={
                showIdle
                  ? "收起闲着的会话"
                  : `展开闲着的 ${idle.length} 个会话`
              }
              onClick={() => setShowIdle((v) => !v)}
              className="flex min-h-[48px] w-full items-center justify-center text-[15px] font-medium text-[var(--accent)]"
            >
              {showIdle ? "收起闲着的" : `闲着的 ${idle.length} 个，展开看`}
            </button>
            {showIdle && (
              <ul className="grp-divide border-t border-[var(--border)]">
                {idle.map(row)}
              </ul>
            )}
          </>
        )}
        {archived.length > 0 && (
          <>
            <button
              type="button"
              aria-expanded={showArchived}
              aria-label={
                showArchived
                  ? "收起已归档的会话"
                  : `展开已归档的 ${archived.length} 个会话`
              }
              onClick={() => setShowArchived((v) => !v)}
              className="flex min-h-[48px] w-full items-center justify-center text-[15px] font-medium text-[var(--accent)]"
            >
              {showArchived
                ? "收起已归档的"
                : `已归档 ${archived.length} 个，展开看`}
            </button>
            {showArchived && (
              <ul className="grp-divide border-t border-[var(--border)]">
                {archived.map(row)}
              </ul>
            )}
          </>
        )}
      </section>
    );
  }
  const active = live.sessions.filter((s) => s.state !== "idle");
  const idle = live.sessions.filter((s) => s.state === "idle");
  const row = (s: Snapshot["sessionsLive"]["sessions"][number], i: number) => (
    <li
      key={`${s.agent}-${s.title}-${i}`}
      className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 py-1.5 text-[14px] leading-5"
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
        <WaterLine total={s.tokens.total} />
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
        上下文水位还没接上（context-live.json
        读不到），下面是会话累计用量，不是当前上下文，也算不出占比。自动压缩策略在上面定好，后端接上就按策略处置，不再只提醒不处置。
      </p>
      {active.length > 0 && (
        <ul className="grp-divide mt-2 border-t border-[var(--border)]">
          {active.map(row)}
        </ul>
      )}
      {idle.length > 0 && (
        <>
          <button
            type="button"
            aria-expanded={showIdle}
            aria-label={
              showIdle
                ? "收起闲着的会话"
                : `展开闲着的 ${idle.length} 个会话`
            }
            onClick={() => setShowIdle((v) => !v)}
            className="flex min-h-[48px] w-full items-center justify-center text-[15px] font-medium text-[var(--accent)]"
          >
            {showIdle ? "收起闲着的" : `闲着的 ${idle.length} 个，展开看`}
          </button>
          {showIdle && (
            <ul className="grp-divide border-t border-[var(--border)]">
              {idle.map(row)}
            </ul>
          )}
        </>
      )}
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
          按人费用还没读到
        </h3>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          cost-live.json 还没接上或读不到，下面是按模型算的账。
        </p>
      </section>
    );
  }
  const topActivity = live.activity.byPerson.slice(0, 8);
  return (
    <section aria-label="按人费用" className="grp px-5 py-4">
      <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">
        {live.byPerson.length > 0 ? "按人费用（真账）" : "按人费用还没账"}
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
            真账 {live.ledgerRows} 行 · 活动量共 {live.activity.totalMessages}{" "}
            条消息（活动量不等于费用，不拿它算钱）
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
      <CostLedgerSection snap={snap} />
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
      ? `Orca 六线真派活全通 · ${serverText}`
      : `Orca 六线真派活 ${doneCount}/${rows.length} 已完成 · ${serverText}`;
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
          ? `Orca 数据读于 ${clockText(cardReadAt)} · ${ageText(now - readMs)}${stale ? " · 已过期，下面的状态可能不准" : ""}`
          : "Orca 数据读取时刻未记录"}
        {orca.runCount >= 0 ? ` · ${orca.runCount} 个 Run` : ""}
        {orca.messageCount >= 0 ? ` · ${orca.messageCount} 条往来` : ""}
      </p>
    </section>
  );
}

// ---------- 多集群线路 / Orca 功能 / Git 标准 / 工程制度 ----------
// Institution (工程制度.md, 2026-12-14): six fixed lines, Orca as the
// execution layer, git standards visible, everything inside the chat
// feed as folded cards. Every number here is a real reading (task pool,
// Orca's own db, git itself); anything not connected says 还没接上.
type GitRepo = Snapshot["git"]["repos"][number];

const LINES: {
  id: string;
  name: string;
  desc: string;
  gitKey: string;
  gitNote: string;
}[] = [
  {
    id: "demo-project",
    name: "示例主线",
    desc: "游戏本体",
    gitKey: "demo-project-copy",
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
    gitKey: "infra-demo",
    gitNote: "",
  },
];

function FoldRow({
  title,
  badge,
  summary,
  children,
}: {
  title: string;
  badge?: string;
  summary: string;
  children: ReactNode;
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
          {open ? "▴" : "▾"}
        </span>
      </button>
      {open && <div className="obs-item pb-3">{children}</div>}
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
  if (!repo) return "Git 状态还没读到";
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
            <FoldRow
              key={line.id}
              title={line.name}
              summary={`${line.desc}。${summary}`}
            >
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
                          : "还没读到，刷新后会从 git 本身读"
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
                    value="这条线还没登记 git 仓，分支和工作间暂时看不到，不瞎编"
                  />
                )}
              </div>
              {tasks.length > 0 ? (
                <div className="mt-3 space-y-2">
                  {tasks.slice(0, 8).map((t) => (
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
                  {tasks.length > 8 && (
                    <p className="text-sm text-[var(--dim)]">
                      这条线一共 {tasks.length} 件，这里先看 8 件。
                    </p>
                  )}
                </div>
              ) : (
                <p className="mt-2 text-[15px] leading-6 text-[var(--dim)]">
                  这条线还没登记任务进来。新活派出去时按制度登记到这条线，就会出现在这一行下面。
                </p>
              )}
            </FoldRow>
          );
        })}
        {unassigned.length > 0 && (
          <FoldRow
            title="还没分线的旧任务"
            badge={`${unassigned.length} 件`}
            summary={`以前的 ${unassigned.length} 件任务还没按线路登记，我不按标题猜它们属于哪条线。`}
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

function OrcaFeaturesSection({
  snap,
  onCompose,
}: {
  snap: Snapshot;
  onCompose: (text: string) => void;
}) {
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
        : "Orca 服务开没开还没探到";
  return (
    <section
      aria-label="Orca 功能"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">Orca 功能</h2>
      <p className="mt-1 text-sm leading-5 text-[var(--dim)]">
        {orca.connected
          ? `已接上${orca.readAt ? `，数据读于 ${clockText(orca.readAt)}` : ""}。${serverText}。`
          : "Orca 是干活的执行层，控制台是给你看的这一层。"}
      </p>
      <div className="mt-2">
        <FoldRow
          title="编排派活"
          badge={orca.connected ? "已接上" : "还没接上"}
          summary={
            orca.connected
              ? `${orca.runCount >= 0 ? `${orca.runCount} 个 Run，` : ""}${orca.tasks.length} 件活${openGates > 0 ? `，${openGates} 件等你定` : "，没有等你定的"}。`
              : "Orca 的编排记录还读不到，派活状态暂时看不到。"
          }
        >
          <div className="space-y-1.5">
            <DetailLine
              label="怎么派"
              value="一条线一个 Run，任务带先后依赖；干活的人做完用 worker_done 回报：结论、改了哪些文件、验证证据、没做完的"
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
        </FoldRow>
        <FoldRow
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
        </FoldRow>
        <FoldRow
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
              .slice(0, 3)
              .map((t) => (
                <DetailLine
                  key={t.id}
                  label={t.title || "Orca 里的活"}
                  value={`改过 ${t.filesModified.join("、")}`}
                />
              ))}
          </div>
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
        </FoldRow>
        <FoldRow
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
        </FoldRow>
        <FoldRow
          title="预览"
          badge={previews.length > 0 ? `${previews.length} 个能看` : "暂无预览"}
          summary={
            previews.length > 0
              ? `${previews.length} 件任务带预览地址，点开任务就能看。`
              : "现在没有任务带预览地址；Orca 服务版没有浏览器窗格，有真实地址时会出现在这里。"
          }
        >
          {previews.length > 0 ? (
            <div className="space-y-2">
              {previews.slice(0, 5).map((t) => (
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
              value="有真实预览地址的任务会自动出现在这里"
            />
          )}
        </FoldRow>
        <FoldRow
          title="状态出口"
          badge={orca.connected ? "已接上" : "还没接上"}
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
        </FoldRow>
      </div>
    </section>
  );
}

function GitSection({ snap }: { snap: Snapshot }) {
  const repos = snap.git.repos;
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
      <div className="mt-2">
        <FoldRow
          title="分支"
          badge={
            gitRepos.length > 0
              ? `${gitRepos.reduce((n, r) => n + r.branches.length, 0)} 条`
              : "还没接上"
          }
          summary={
            gitRepos.length > 0
              ? gitRepos
                  .map((r) => `${r.name} 在 ${r.branch || "未记录"} 分支`)
                  .join("；") + "。"
              : "还没读到 git 仓，分支状态暂时看不到。"
          }
        >
          <div className="space-y-1.5">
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
        </FoldRow>
        <FoldRow
          title="工作间（worktree）"
          badge={`${gitRepos.reduce((n, r) => n + r.worktrees.length, 0)} 个`}
          summary={
            dirtyWorktrees.length > 0
              ? `${dirtyWorktrees.length} 个工作间里有没提交的改动，先别清理。`
              : "工作间里没有没提交的改动。"
          }
        >
          <div className="space-y-1.5">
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
        </FoldRow>
        <FoldRow
          title="合并"
          badge={unmerged.length > 0 ? `${unmerged.length} 条等合并` : "没有等的"}
          summary={
            unmerged.length > 0
              ? `${unmerged.map((u) => u.branch).join("、")} 还没合回主线。`
              : "没有等着合并的分支。"
          }
        >
          <DetailLine
            label="规矩"
            value="先看 diff 审查，再合并赢的那条；冲突由总指挥裁决，保留你最新的决定；合并后跑构建再推站"
          />
        </FoldRow>
        <FoldRow
          title="回滚"
          badge="规矩已定"
          summary="合并前留备份，回滚用 revert，不改历史。备份本身的状态控制台还看不到。"
        >
          <div className="space-y-1.5">
            <DetailLine
              label="规矩"
              value="合并前留备份（打包或分支）；正式线、副本、测试站分清，副本只作参照不能直接改"
            />
            <DetailLine
              label="还没接上"
              value="备份清单还没接进控制台，这里不编造有没有备份"
            />
          </div>
        </FoldRow>
        <FoldRow
          title="清理"
          badge={cleanable.length > 0 ? `${cleanable.length} 条可清` : "没有可清的"}
          summary={
            cleanable.length > 0
              ? `${cleanable.map((c) => c.branch).join("、")} 已合并又没工作间在用，可以清。`
              : dirtyWorktrees.length > 0
                ? "没有能直接清的：有工作间里还有没提交的改动，清了会丢活。"
                : "没有能直接清的分支。"
          }
        >
          <DetailLine
            label="规矩"
            value="活完即删工作间和已合并分支；没合并的分支登记保留原因，不乱删"
          />
        </FoldRow>
      </div>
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
          ? `多集群约定工作规范全文，刚从制度文件读的${snap.institution.readAt ? `（${clockText(snap.institution.readAt)}）` : ""}。点开一节看一节。`
          : "制度文件还读不到，这里不拿摘要冒充全文。"}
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
  fn: bot.fn,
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
function clusterGroups(bots: Bot[], fnOrder: string[]): { fn: string; bots: Bot[] }[] {
  const byFn = new Map<string, Bot[]>();
  for (const b of bots) byFn.set(b.fn, [...(byFn.get(b.fn) ?? []), b]);
  const order = [...fnOrder];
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
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [createError, setCreateError] = useState("");
  const [showAllRows, setShowAllRows] = useState(false);
  const clusters = useMemo(() => clusterGroups(bots, fnOrder), [bots, fnOrder]);
  const roomById = new Map(rooms.map((r) => [r.id, r]));
  const customRooms = rooms.filter((r) => r.kind === "custom");
  const q = query.trim().toLowerCase();
  const found = q
    ? bots.filter((b) =>
        `${displayName(b.name)} ${b.fn}`.toLowerCase().includes(q),
      )
    : [];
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
  // 去重后的群行数：展开按钮的剩余数按这个算，不多算重复预览。
  const dedupedGroupCount = (() => {
    const previews = [
      ...customRooms.map((r) =>
        groupPreview(
          r.members.map((m) => bots.find((b) => b.name === m.key)).filter((b): b is Bot => !!b),
          r,
          displayName,
        ).text.trim(),
      ),
      ...clusters.map((c) => groupPreview(c.bots, roomById.get(`cluster:${c.fn}`), displayName).text.trim()),
    ];
    const seen = new Set<string>();
    return previews.filter((k) => {
      if (k && seen.has(k)) return false;
      if (k) seen.add(k);
      return true;
    }).length;
  })();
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
        className="flex min-h-[72px] w-full items-center gap-4 rounded-[24px] px-3 py-3.5 text-left hover:bg-[var(--surface-alt)]"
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
    <section aria-label="聊天列表" className="space-y-2">
      <div className="flex items-center gap-2">
        <input
          type="search"
          aria-label="按名字找人单聊"
          placeholder="搜索"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="min-h-[52px] min-w-0 flex-1 bg-[var(--surface)] px-5 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        <button
          type="button"
          aria-expanded={creating}
          onClick={() => setCreating((v) => !v)}
          aria-label="拉群"
          className="icon-pill"
        >
          <Icon d={ICON.plus} size={20} />
        </button>
      </div>
      {creating && (
        <div className="obs-panel space-y-3 rounded-[24px] bg-[var(--surface)] p-5">
          <p className="text-[17px] font-semibold text-[var(--text)]">拉个多人聊</p>
          <input
            {...FIELDS.createRoom.title}
            type="text"
            aria-label="群名"
            placeholder="群名（不写就用成员名字）"
            value={groupTitle}
            onChange={(e) => setGroupTitle(e.target.value)}
            className="min-h-[48px] w-full rounded-xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
          <div className="thin-scroll max-h-[42dvh] space-y-2 overflow-y-auto overscroll-contain pr-1">
            {clusters.map((c) => (
              <div key={c.fn}>
                <p className="px-1 py-1 text-sm font-semibold text-[var(--dim)]">
                  {fnLabel(c.fn)} · {c.bots.length} 人
                </p>
                <div className="flex flex-wrap gap-1.5">
                  {c.bots.map((b) => {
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
                        className={`flex min-h-[48px] items-center gap-1.5 rounded-full px-3.5 py-2 text-[15px] font-medium ${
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
          {createError && (
            <p role="alert" className="text-sm text-[var(--red)]">
              {createError}
            </p>
          )}
          <button
            type="button"
            disabled={createGroup.isPending}
            onClick={submitCreate}
            className="flex min-h-[52px] w-full items-center justify-center rounded-2xl bg-[var(--accent)] px-4 py-3 text-base font-semibold text-[var(--on-accent)] disabled:opacity-50"
          >
            {createGroup.isPending
              ? "建群中…"
              : `建群${picked.size > 0 ? `（已选 ${picked.size} 人）` : ""}`}
          </button>
        </div>
      )}
      {q ? (
        <div>
          {found.slice(0, 30).map(personRow)}
          {found.length === 0 && (
            <p className="py-8 text-center text-[15px] text-[var(--dim)]">
              没有这样的人。
            </p>
          )}
        </div>
      ) : (
        <div>
          {chief && (
            <button
              type="button"
              aria-label={`跟${displayName(chief.name)}聊天`}
              onClick={onChiefChat}
              className="flex min-h-[72px] w-full items-center gap-4 rounded-[24px] px-3 py-3.5 text-left hover:bg-[var(--surface-alt)]"
            >
              <Avatar name={chief.name} running={chief.running} chief size={56} />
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
            .filter((x, _i, arr) => {
              // 同一句预览只留最新一行，旧群回退到同一句时不再三行重复。
              const k = (x.preview ?? "").trim();
              return !k || arr.findIndex((y) => (y.preview ?? "").trim() === k) === arr.indexOf(x);
            })
            .filter((_x, i, arr) => showAllRows || i < 6 || arr.length <= 6)
            .map((x) => x.node)}
          {(() => {
            const total = dedupedGroupCount;
            return total > 6 ? (
              <button
                type="button"
                aria-expanded={showAllRows}
                aria-label={showAllRows ? "收起其余群" : `展开其余 ${total - 6} 个群`}
                onClick={() => setShowAllRows((v) => !v)}
                className="flex min-h-[52px] w-full items-center justify-center rounded-[24px] px-4 py-3 text-[15px] font-medium text-[var(--accent)] hover:bg-[var(--surface-alt)]"
              >
                {showAllRows ? "收起" : `展开其余 ${total - 6} 个群`}
              </button>
            ) : null;
          })()}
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
        独立会话交接：实现的人把资料卡发给审查的人，审查发现再发回。换人先看卡再接手；发送走消息队列真通道，记录留痕可撤销。
      </p>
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
  const [text, setText] = useState("");
  const [sendError, setSendError] = useState("");
  const [atOpen, setAtOpen] = useState(false);
  const [mentions, setMentions] = useState<Set<string>>(new Set());
  const [fold, setFold] = useState<string>("");
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [memoryDraft, setMemoryDraft] = useState<string | null>(null);
  const [todoDraft, setTodoDraft] = useState("");
  const [titleDraft, setTitleDraft] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [manageError, setManageError] = useState("");
  const composerRef = useRef<HTMLTextAreaElement | null>(null);
  // CrewVela reply modes, picked at the composer bottom.
  const [replyMode, setReplyMode] = useState<"admin" | "sequential" | "parallel">(
    "admin",
  );
  const [modeOpen, setModeOpen] = useState(false);
  const [replyMembers, setReplyMembers] = useState<string[]>([]);
  const [quote, setQuote] = useState<{ who: string; text: string } | null>(null);
  const [favNotice, setFavNotice] = useState("");
  const [voiceNote, setVoiceNote] = useState("");
  const [outboxTick, setOutboxTick] = useState(0);
  const outboxFlushingRef = useRef(false);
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
  const [todoWho, setTodoWho] = useState("");
  const [showEarlier, setShowEarlier] = useState(false);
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
  useStickToBottom(scrollRef, messages.length, `room-${roomRef.id}`);
  // Template filled into this room's draft (never sent directly).
  useEffect(() => {
    if (!pendingDraft) return;
    setText(pendingDraft.text);
    requestAnimationFrame(() => composerRef.current?.focus());
  }, [pendingDraft?.nonce]); // eslint-disable-line react-hooks/exhaustive-deps
  // Search jump: scroll the original message into view and ring it.
  useEffect(() => {
    if (!highlightId || messages.length === 0) return;
    if (messages.slice(-30).every((m) => m.id !== highlightId)) setShowEarlier(true);
    const el = document.getElementById(`room-msg-${highlightId}`);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [highlightId, messages.length]);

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
    if (!body) {
      setSendError("先写点什么再发。");
      return;
    }
    if (send.isPending) return;
    if (
      roomRef.kind !== "single" &&
      replyMode !== "admin" &&
      replyMembers.length < 2
    ) {
      setSendError("顺序/并行回复先选至少 2 位回复成员（在输入框上方点名字）。");
      return;
    }
    setSendError("");
    // @ picked from the list, plus @名字 typed by hand.
    const keys = new Set(
      replyMode !== "admin" && replyMembers.length > 0 ? replyMembers : mentions,
    );
    for (const m of members) {
      if (body.includes(`@${m.cn}`)) keys.add(m.key);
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
    setText((prev) => `${prev}${prev && !prev.endsWith(" ") ? " " : ""}@${m.cn} `);
    setAtOpen(false);
    requestAnimationFrame(() => composerRef.current?.focus());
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
    <div className="pb-32">
      {/* Chat header, reference-style: back circle, face + name + one
          status line, settings circle. Sticky, white, no second row. */}
      <div className="sticky top-0 z-30 -mx-4 -mt-1 flex items-center gap-2.5 bg-[var(--chat-bg)]/95 px-4 pb-1.5 pt-2 backdrop-blur sm:-mx-4 md:-mt-4">
        <button
          type="button"
          aria-label="回到聊天列表"
          onClick={onBack}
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
          <p className="one-line text-[16px] font-semibold leading-5 text-[var(--text)]">{title}</p>
          <p className="one-line text-[12px] leading-4 text-[var(--chat-meta)]">
            {statusLine}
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
            setSettingsOpen((v) => !v);
            if (!settingsOpen && !fold) setFold("members");
          }}
          className={`float-btn ${
            settingsOpen ? "!bg-[var(--bubble-me)] !text-white" : ""
          }`}
        >
          <Icon d={ICON.dots} size={20} />
        </button>
      </div>

      {settingsOpen && (
        <div className="thin-scroll -mx-1 mt-1 flex gap-1.5 overflow-x-auto px-1 pb-1">
          {foldBtn("members", roomRef.kind === "single" ? "他的档案" : "群成员")}
          {foldBtn("memory", "群记忆")}
          {foldBtn("todos", `待办${todos.filter((t) => !t.done).length > 0 ? ` ${todos.filter((t) => !t.done).length}` : ""}`)}
          {foldBtn("tasks", `任务板${roomTasks.length > 0 ? ` ${roomTasks.length}` : ""}`)}
          {foldBtn("handoff", "交接")}
          {roomRef.kind === "custom" && foldBtn("manage", "群设置")}
        </div>
      )}

      {settingsOpen && fold === "members" && (
        <div className="obs-panel mt-2 space-y-1.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
          {members.map((m) => {
            const b = botByKey.get(m.key);
            return (
              <div key={m.key} className="flex flex-wrap items-center gap-2.5">
                <Avatar name={m.key} running={b?.running} chief={m.key === chief?.name} size={32} />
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
                      className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-2 text-sm font-medium text-[var(--text)] disabled:opacity-50"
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
                      className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-2 text-sm font-medium text-[var(--text)] disabled:opacity-50"
                    >
                      设负责人
                    </button>
                  ))}
                <button
                  type="button"
                  aria-label={`看${m.cn}的档案`}
                  onClick={() => onProfile(m.key)}
                  className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-2 text-sm font-medium text-[var(--text)]"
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
                    className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-2 text-sm font-medium text-[var(--text)]"
                  >
                    单聊
                  </button>
                )}
              </div>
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
        <div className="obs-panel mt-2 space-y-2 rounded-[24px] bg-[var(--bubble-other)] p-3">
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
        <div className="obs-panel mt-2 space-y-1.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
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
        <div className="obs-panel mt-2 space-y-1.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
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
        <div className="obs-panel mt-2 space-y-2.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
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

      <div className="mt-2">
        {roomQ.isPending ? (
          <p className="py-10 text-center text-[15px] text-[var(--dim)]">正在打开…</p>
        ) : messages.length === 0 ? (
          <div className="flex flex-col items-center px-6 pb-4 pt-10 text-center">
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
            <p className="mt-3 text-[17px] font-semibold leading-6 text-[var(--text)]">
              {title}
            </p>
            <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">{emptyText}</p>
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
                              onClick={() => setEditDraft({ id: m.id, text: m.text })}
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
                      <Avatar
                        name={m.fromKind === "chief" ? chief?.name ?? "总指挥" : m.fromKey}
                        chief={m.fromKind === "chief"}
                        size={36}
                      />
                    ))}
                  <div className="min-w-0 max-w-[78%] sm:max-w-[68%]">
                    {!continued && (
                      <p className="mb-1 px-1 text-[13px] font-medium leading-4 text-[var(--dim)]">
                        {group ? m.fromCn : title}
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
        {editDraft && (
          <section aria-label="改未送达消息" className="grp mt-4 px-4 py-3">
            <p className="text-[15px] font-semibold text-[var(--text)]">改这条未送达消息</p>
            <textarea aria-label="改后的消息" value={editDraft.text} rows={3} {...FIELDS.editRoomMessage.text}
              onChange={(e) => setEditDraft({ ...editDraft, text: e.target.value })}
              className="mt-2 w-full rounded-[16px] bg-[var(--surface-alt)] px-4 py-3 text-[15px] text-[var(--text)] outline-none" />
            <div className="mt-2 flex gap-2">
              <button type="button" aria-label="保存改后的消息"
                onClick={() => void api.editRoomMessage({ id: editDraft.id, text: editDraft.text.trim() }).then(() => { setEditDraft(null); invalidate(); }).catch((e: unknown) => setSendError(e instanceof Error ? e.message : "改不下来。"))}
                className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)]">保存</button>
              <button type="button" aria-label="取消改消息" onClick={() => setEditDraft(null)}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">取消</button>
            </div>
          </section>
        )}
        {(() => {
          void outboxTick;
          const items = loadOutbox().filter((x) => x.roomId === roomRef.id);
          if (items.length === 0) return null;
          return (
            <section aria-label="手机发件箱" className="grp mt-4 px-4 py-3">
              <p className="text-[15px] font-semibold text-[var(--text)]">手机发件箱 {items.length} 条</p>
              <p className="text-[13px] leading-5 text-[var(--dim)]">离线落盘在手机里，五态流转：排队中、发送中、已送到、失败待重送、死信。恢复后自动串行重送，幂等 id 只到一次；试满 {OUTBOX_MAX_ATTEMPTS} 次进死信，你重投、改或撤。</p>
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
                  return `并行只读问答进行中：${lastUser.mentions.map((k) => members.find((m) => m.key === k)?.cn ?? k).join("、")} 各自独立作答（只读），结果对照呈现…`;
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
      <div className="absolute inset-x-3 bottom-safe-offset-3 z-20 sm:inset-x-4">
        <div className="relative mx-auto w-full max-w-[768px]">
          {atOpen && roomRef.kind !== "single" && (
            <div className="obs-item thin-scroll absolute bottom-full left-0 right-0 mb-2 max-h-[46dvh] overflow-y-auto overscroll-contain rounded-[24px] bg-[var(--surface)] p-2 shadow-lg">
              <p className="px-2 py-1 text-sm text-[var(--dim)]">
                @谁就派给谁，@好几个人并行干、各自汇报
              </p>
              {members.map((m) => (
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
                    {mentions.has(m.key) ? " ✓" : ""}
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
                    : `发送预览：${replyMembers.map((k) => members.find((m) => m.key === k)?.cn ?? "").join("、")} 并行只读问答，互不可见、只读不改文件，结果对照呈现。`}
                {replyMembers.length > 0 && replyMembers.length < 2 ? " 还差 1 位。" : ""}
              </p>
            </div>
          )}
          <form
            onSubmit={(e) => {
              e.preventDefault();
              doSend();
            }}
            className="mist-strong flex min-h-[56px] items-end gap-1 rounded-[24px] border border-[var(--chat-line)] py-1.5 pl-1.5 pr-1.5"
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
                  setSettingsOpen((v) => !v);
                  if (!settingsOpen && !fold) setFold("members");
                } else {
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
                if (roomRef.kind !== "single" && /(^|\s)@[^\s]*$/.test(e.target.value))
                  setAtOpen(true);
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
                className="grid h-11 w-11 shrink-0 place-items-center rounded-full bg-[var(--bubble-me)] text-white disabled:opacity-50"
              >
                <Icon d={ICON.up} size={19} />
              </button>
            ) : (
              <button
                type="button"
                aria-label="语音输入"
                onClick={() =>
                  setVoiceNote("语音还没接通，先打字发，我照样收到。")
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
function MobileFold({
  id,
  title,
  value,
  open,
  onToggle,
  children,
}: {
  id: string;
  title: string;
  value: string;
  open: boolean;
  onToggle: () => void;
  children: ReactNode;
}) {
  return (
    <section id={id} aria-label={title} className="scroll-mt-3">
      <button
        type="button"
        aria-expanded={open}
        aria-label={`${open ? "收起" : "点开看"}${title}板块`}
        onClick={onToggle}
        className="flex min-h-[56px] w-full items-center gap-2 rounded-[24px] bg-[var(--surface)] px-4 py-2.5 text-left md:hidden"
      >
        <span className="min-w-0 flex-1">
          <span className="one-line block text-[15px] font-semibold leading-5 text-[var(--text)]">
            {title}
          </span>
          <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">{value}</span>
        </span>
        <span aria-hidden="true" className={`chevron shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}>
          ▾
        </span>
      </button>
      <div className={`${open ? "mt-2 block" : "hidden"} md:mt-0 md:block max-md:[&_h2]:hidden`}>
        {children}
      </div>
    </section>
  );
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
  if (entries.length === 0) return null;
  const latest = entries.slice(0, 3);
  const head = latest[0];
  return (
    <section aria-label="消息队列" className="rounded-[24px] bg-[var(--surface)] px-5 py-1">
      <button
        type="button"
        aria-expanded={open}
        aria-label={open ? "收起消息队列" : "展开消息队列"}
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-[48px] w-full items-center gap-2 text-left"
      >
        <span className="shrink-0 text-[14px] font-semibold text-[var(--text)]">消息队列</span>
        <span className="one-line min-w-0 flex-1 text-[13px] tabular-nums text-[var(--dim)]">
          在跑 {queueQ.data?.running ?? 0} · 排队中 {queueQ.data?.queued ?? 0} · 已暂停 {queueQ.data?.paused ?? 0}
          {(queueQ.data?.failed ?? 0) > 0 ? ` · 失败 ${queueQ.data?.failed}` : ""}
          {head ? ` · ${head.from} → ${head.to}「${head.text}」${head.status === "delivered" ? "已投递" : head.status === "failed" ? "待核对" : head.status === "paused" ? "已暂停" : head.status === "cancelled" ? "已取消" : "排队中"}` : ""}
        </span>
        <span aria-hidden="true" className={`chevron shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}>▾</span>
      </button>
      {open && (
      <div className="space-y-1 pb-2">
        {latest.map((e) => (
          <p key={e.id} className="flex flex-wrap items-center gap-x-2 text-[13px] leading-5 text-[var(--dim)]">
            <span className="min-w-0 flex-1 truncate">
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
      </div>
      )}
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
  const [openSections, setOpenSections] = useState<Set<string>>(new Set());
  const toggleSection = (id: string) =>
    setOpenSections((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const jumpTo = (id: string) => {
    setOpenSections((prev) => new Set(prev).add(id));
    requestAnimationFrame(() =>
      document
        .getElementById(id)
        ?.scrollIntoView({ behavior: "smooth", block: "start" }),
    );
  };
  return (
    <div className="space-y-3">
      <ProactiveCard
        snap={snap}
        now={now}
        decidedHidden={decidedHidden}
        onGoDecision={onGoDecision}
        onGoTasks={onGoTasks}
        onGoPanel={onGoPanel}
        onQuickAsk={onQuickAsk}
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
            {snap.orca.connected ? "" : " · Orca 还没接上"}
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
      <QueueStrip />

      {gates.length > 0 && (
        <section id="hook-decisions" aria-label="等你拍板的事" className="scroll-mt-3 space-y-2">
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
        </section>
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
        value={snap.orca.connected ? "已接上，逐项看" : "还没接上"}
        open={openSections.has("hook-orca-features")}
        onToggle={() => toggleSection("hook-orca-features")}
      >
        <OrcaFeaturesSection snap={snap} onCompose={onCompose} />
      </MobileFold>

      <MobileFold
        id="hook-git"
        title="Git 标准"
        value={`${snap.git.repos.filter((r) => r.isRepo).length} 个仓的真实状态`}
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
        <section id="hook-latest" aria-label="最新消息" className="scroll-mt-3 space-y-3">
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
        </section>
      )}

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
    <p className="px-1 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
      数据 {ageText(age)}
      {age > 30 * 60 * 1000 ? " · 已过期，下面的数可能不准" : ""}
      {snap.infra.source ? ` · ${snap.infra.source}` : ""}
    </p>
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
                    等你定，不自动派
                  </span>
                ))}
            </p>
            <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">
              {t.owner}负责
              {t.model ? ` · 派 ${t.model}` : ""}
              {t.lastActivity ? ` · 最后活动 ${t.lastActivity}` : ""}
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
        这件等你定，不自动派。你定了才动。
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
  const evo = snap.infra.evolution;
  const rules = snap.infra.rules;
  if (evo.scores.length === 0 && evo.recent.length === 0 && rules.length === 0)
    return null;
  return (
    <section aria-label="进化账本" className="grp px-5 py-4">
      <h3 className="sec-title">进化账本</h3>
      <InfraFresh snap={snap} />
      {evo.scores.length > 0 && (
        <p className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[15px] leading-6 text-[var(--text)]">
          {evo.scores.map((sc) => (
            <span key={sc.who}>
              {sc.who} <span className="font-semibold tabular-nums">{sc.points} 分</span>
            </span>
          ))}
        </p>
      )}
      {evo.recent.length > 0 && (
        <ul className="mt-2 space-y-1.5">
          {[...evo.recent].reverse().map((r, i) => (
            <li
              key={`${r.ts}-${r.kind}-${i}`}
              className="flex flex-wrap items-baseline gap-x-2 text-[14px] leading-6 text-[var(--dim)]"
            >
              <span className="shrink-0 font-semibold text-[var(--text)]">
                {EVO_KIND[r.kind] ?? r.kind}
              </span>
              <span
                className={`shrink-0 font-semibold tabular-nums ${r.points < 0 ? "text-[var(--red)]" : "text-[var(--accent)]"}`}
              >
                {r.points > 0 ? `+${r.points}` : r.points}
              </span>
              <span className="min-w-0 flex-1">{r.text}</span>
            </li>
          ))}
        </ul>
      )}
      {rules.length > 0 && (
        <div className="mt-3 border-t border-[var(--border)] pt-3">
          <p className="text-[15px] font-semibold leading-6 text-[var(--text)]">纠错规则</p>
          <ul className="mt-1 space-y-1.5">
            {rules.map((r) => (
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
  return (
    <div className="space-y-5">
      <p className="page-lede">
        {waiting > 0
          ? `${waiting} 件等你定`
          : "没有等你定的事"}
        {unreplied > 0 ? ` · ${unreplied} 条等回复` : ""}
      </p>
      <ContextApprovalCards snap={snap} />
      <ApprovalCards snap={snap} chiefCn={chiefName} />
      <OverLimitCards />
      {stuck.length > 0 && (
        <section aria-label="卡住失败深链" className="grp px-4 py-3.5">
          <h3 className="text-[17px] font-bold text-[var(--text)]">卡住/失败的活</h3>
          <p className="mt-0.5 text-[13px] text-[var(--dim)]">点一条去任务页处置区原位，统筹或负责人也能直接控制。</p>
          <div className="grp-divide mt-1">
            {stuck.slice(0, 10).map((t) => (
              <button key={t.id} type="button" onClick={() => onOpenTask(t)}
                className="flex min-h-[48px] w-full items-center gap-2 py-2 text-left text-[14px] text-[var(--text)]">
                <span className="min-w-0 flex-1">{plainTaskTitle(t)}</span>
                <span className="shrink-0 text-[13px] text-[var(--dim)]">{STATUS_LABEL[t.status]} · 去处置</span>
              </button>
            ))}
          </div>
        </section>
      )}
      <InfraDecisionCard snap={snap} />
      <QuotaAlertCards snap={snap} />
      {orcaGates.map((g) => (
        <OrcaGateCard key={g.id} gate={g} />
      ))}
      {gates.length > 0 && (
        <section aria-label="等你拍板" className="space-y-3">
          {gates.map((t) => (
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
        </section>
      )}
      {verify.length > 0 && (
        <section aria-label="等验收" className="space-y-3">
          <h2 className="px-1 sec-title">
            做完了，等验收（{verify.length}）
          </h2>
          <div className="grp grp-divide">
          {verify.map((t) => (
            <TaskChatCard key={t.id} snap={snap} t={t} now={now} decided={decidedHidden.has(t.id)} onOpen={onOpenTask} onTalk={onTalkTask} />
          ))}
          </div>
        </section>
      )}
      {stuck.length > 0 && (
        <section aria-label="可能卡住" className="space-y-3">
          <h2 className="px-1 sec-title">
            可能卡住了（{stuck.length}）
          </h2>
          <p className="px-1 text-sm leading-6 text-[var(--dim)]">
            记着在做、但超过 10 分钟没动静的，我按可能卡住算；超 30 分钟是旧记录，不冒充正在做。
          </p>
          <div className="grp grp-divide">
          {stuck.map((t) => (
            <TaskChatCard key={t.id} snap={snap} t={t} now={now} decided={decidedHidden.has(t.id)} onOpen={onOpenTask} onTalk={onTalkTask} />
          ))}
          </div>
        </section>
      )}
      <button
        type="button"
        onClick={onChiefInbox}
        className="flex min-h-[56px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[17px] font-semibold text-[var(--on-accent)]"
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
  onOpen,
  onTalk,
  onGoDecision,
  onComposeTask,
}: {
  snap: Snapshot;
  t: Task;
  now: number;
  bucket: TaskBucket;
  decided?: boolean;
  onOpen: (t: Task) => void;
  onTalk: (t: Task) => void;
  onGoDecision: () => void;
  onComposeTask: (t: Task, verb: string) => void;
}) {
  const { displayName } = usePrefsCtx();
  const [open, setOpen] = useState(false);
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
    <article className="rounded-[20px] bg-[var(--surface)] px-4 py-1">
      <button
        type="button"
        aria-expanded={open}
        aria-label={`${open ? "收起" : "展开"}任务：${plainTaskTitle(t)}`}
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-[64px] w-full items-center gap-3 py-2.5 text-left"
      >
        <StatusDot status={t.status} stale={stale} />
        <span className="min-w-0 flex-1">
          <span className="line-clamp-2 text-[16px] font-semibold leading-6 text-[var(--text)]">
            {plainTaskTitle(t)}
          </span>
          <span className="one-line mt-0.5 block text-[13px] leading-5 text-[var(--dim)]">
            {t.owner ? displayName(t.owner) : "还没定负责人"} · {statusWord}
            {lastMs !== null ? ` · 最后动静 ${ageText(now - lastMs)}` : ""}
          </span>
        </span>
        <span
          aria-hidden="true"
          className={`chevron shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}
        >
          ▾
        </span>
      </button>
      {open && (
        <div className="obs-item space-y-2.5 border-t border-[var(--border)] pb-3.5 pt-3">
          <p className="text-[15px] leading-6 text-[var(--dim)]">
            {decided ? "你已经定了，等总指挥往下派。" : plainTaskSentence(t, now)}
          </p>
          <RouteLine snap={snap} t={t} />
          {t.acceptance && (
            <div>
              <p className="text-[13px] font-semibold text-[var(--faint)]">目标</p>
              <ExpandableText text={cleanRecordText(t.acceptance)} />
            </div>
          )}
          {t.evidence && (
            <div>
              <p className="text-[13px] font-semibold text-[var(--faint)]">证据</p>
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
          <div className="flex flex-wrap gap-2 pt-0.5">
            {actions.map((a) => (
              <button
                key={a.label}
                type="button"
                aria-label={`${a.label}：${plainTaskTitle(t)}`}
                onClick={a.run}
                className={`flex min-h-[48px] flex-1 items-center justify-center whitespace-nowrap rounded-full px-4 py-2.5 text-[15px] font-semibold ${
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
      )}
    </article>
  );
}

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
  const now = useNow(30000);
  const { displayName } = usePrefsCtx();
  const { hidden: decidedHidden, decided } = useDecisionsCtx();
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  const [bucket, setBucket] = useState<TaskBucket | "all">("all");
  const [query, setQuery] = useState("");
  const [caps, setCaps] = useState<Record<string, number>>({});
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
    !q ||
    `${plainTaskTitle(t)} ${t.title} ${t.owner ? displayName(t.owner) : ""}`
      .toLowerCase()
      .includes(q);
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
      <p className="page-lede pb-3">
        共 {snap.tasks.length} 件 · 做完 {countOf("done")} 件
        {waiting > 0 ? ` · ${waiting} 等你定` : ""}
        {countOf("doing") > 0 ? ` · ${countOf("doing")} 进行中` : ""}
      </p>
      <DispositionCards snap={snap} bots={bots} chiefCn={displayName(chiefName)} />
      <div className="pb-3">
        <OrcaStatusCard snap={snap} />
      </div>
      <InfraTodoSection snap={snap} onGoDecision={onGoDecision} />
      <section aria-label="任务树" className="grp mb-3 px-2 py-2.5">
        <TaskTree snap={snap} onOpenTask={onOpenTask} />
      </section>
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
          className="chips-scroll mt-2 flex gap-2 overflow-x-auto pb-0.5"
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
      </div>
      <div className="space-y-5">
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
              <div className="space-y-2">
                {shown.map((t) => (
                  <MobileTaskCard
                    key={t.id}
                    snap={snap}
                    t={t}
                    now={now}
                    bucket={g.id}
                    decided={decidedHidden.has(t.id)}
                    onOpen={onOpenTask}
                    onTalk={onTalkTask}
                    onGoDecision={onGoDecision}
                    onComposeTask={onComposeTask}
                  />
                ))}
                {list.length > shown.length && (
                  <button
                    type="button"
                    aria-label={`展开${g.label}其余 ${list.length - shown.length} 件任务`}
                    onClick={() =>
                      setCaps((prev) => ({ ...prev, [g.id]: cap + 20 }))
                    }
                    className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface)] px-4 py-3 text-[15px] font-medium text-[var(--text)]"
                  >
                    还有 {list.length - shown.length} 件，展开看
                  </button>
                )}
              </div>
            </section>
          );
        })}
        {!anyShown && (
          <p className="py-12 text-center text-[15px] text-[var(--dim)]">
            {q ? "没有这样的任务，换个词看看。" : "这里没有任务。"}
          </p>
        )}
      </div>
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
  demo?: boolean;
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


// ---------- 三省六部（调度管家制度看板） ----------
// 数据来自后端 sansheng.py 快照；「更多 → 三省六部」看角色/流转/封驳/管家巡检。
type SanshengData = {
  schema: string; generatedAt: string; demo?: boolean; wired?: boolean;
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
  if (!data) return (
    <section aria-label="三省六部" className="grp px-5 py-4">
      <p className="text-[17px] font-semibold text-[var(--text)]">三省六部</p>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">流转数据还没读到，不编造。</p>
    </section>);
  return (
    <section aria-label="三省六部" className="grp px-5 py-4">
      <div className="flex items-baseline gap-2">
        <p className="min-w-0 flex-1 text-[17px] font-bold leading-6 text-[var(--text)]">三省六部</p>
        {data.demo && <span className="shrink-0 rounded-full bg-[var(--accent-soft)] px-2.5 py-1 text-[12px] font-medium text-[var(--red)]">示例</span>}
        <button type="button" onClick={onRefresh} disabled={refreshing}
          className="shrink-0 text-[13px] font-medium text-[var(--dim)]">{refreshing ? "刷新中" : "刷新"}</button>
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        太子分拣 → 中书规划 → 门下封驳 → 尚书派发 → 六部执行 → 验收
        {data.readError ? ` · ${data.readError}` : ""}
      </p>
      <div className="mt-3 flex flex-wrap gap-1.5">
        {data.stages.map((st) => (
          <span key={st.key} className="rounded-full bg-[var(--surface-alt)] px-2.5 py-1 text-[12px] text-[var(--text)]">
            {st.label} {st.count}
          </span>))}
      </div>
      <p className="mt-4 text-[15px] font-semibold text-[var(--text)]">三省与管家</p>
      {data.roles.map((r) => (
        <div key={r.role} className="mt-2 flex flex-wrap gap-x-2 text-[14px] leading-6">
          <span className="w-12 shrink-0 font-semibold text-[var(--text)]">{r.role}</span>
          <span className="min-w-[52%] flex-1 text-[var(--dim)]">{r.duty}</span>
          <span className="w-full pl-14 text-[var(--dim)]">{r.who}</span>
        </div>))}
      <p className="mt-4 text-[15px] font-semibold text-[var(--text)]">六部专长</p>
      {data.departments.map((d) => (
        <div key={d.dept} className="mt-2 flex flex-wrap gap-x-2 text-[14px] leading-6">
          <span className="w-12 shrink-0 font-semibold text-[var(--text)]">{d.dept}</span>
          <span className="min-w-[52%] flex-1 text-[var(--dim)]">{d.duty}</span>
          <span className="w-full pl-14 text-[var(--dim)]">{d.who}</span>
        </div>))}
      <p className="mt-4 text-[15px] font-semibold text-[var(--text)]">任务流转</p>
      {data.tasks.length === 0 && <p className="mt-1 text-[14px] text-[var(--dim)]">暂无任务。</p>}
      {data.tasks.map((t) => (
        <div key={t.id} className="mt-2 text-[14px] leading-6">
          <span className="font-medium text-[var(--text)]">{t.title}</span>
          <span className="text-[var(--dim)]"> · {SS_STAGE[t.stage] ?? t.stage} · {t.dept} · {t.who}</span>
        </div>))}
      <p className="mt-4 text-[15px] font-semibold text-[var(--text)]">门下封驳</p>
      {data.rejections.length === 0 && <p className="mt-1 text-[14px] text-[var(--dim)]">暂无封驳。</p>}
      {data.rejections.map((r, i) => (
        <p key={i} className="mt-1 text-[14px] leading-6 text-[var(--dim)]">{r.task}：{r.reason}</p>))}
      <p className="mt-4 text-[15px] font-semibold text-[var(--text)]">尚书管家巡检</p>
      {data.patrol.length === 0
        ? <p className="mt-1 text-[14px] text-[var(--dim)]">执行中任务落盘正常，无卡住（{data.stuckMin ?? 30} 分钟无落盘催活）。</p>
        : data.patrol.map((n, i) => (
            <p key={i} className="mt-1 text-[14px] leading-6 text-[var(--red)]">{n.task}：{n.text}</p>))}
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
          搜查源和变化事件还没读到，不编造。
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
              ? "bg-[var(--surface-alt)] text-[var(--green)]"
              : "bg-[var(--accent-soft)] text-[var(--red)]"
          }`}
        >
          {data.daemon.running ? "常驻在跑" : "常驻没在跑"}
        </span>
        {data.demo && (
          <span className="shrink-0 rounded-full bg-[var(--surface-alt)] px-2.5 py-1 text-[12px] font-medium text-[var(--amber)]">
            示例
          </span>
        )}
      </div>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
        {c.sources} 个源 · 最后查 {rtChecked(data.lastCheckedAt ?? "", now)} ·{" "}
        {data.eventsTotal ?? c.newEntries + c.pageChanges + c.hubPushes} 条变化
        {c.errors > 0 ? ` · ${c.errors} 个源失败` : ""}
      </p>
      {data.sources.length > 0 && (
        <ul className="grp-divide mt-2 border-t border-[var(--border)]">
          {data.sources.slice(0, 5).map((s) => {
            const st = rtStatus(s.status);
            return (
              <li
                key={s.url}
                className="flex items-baseline gap-2 py-1.5 text-[14px] leading-5"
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
        className="mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 text-[15px] font-medium text-[var(--accent)]"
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
  if (!data) {
    return (
      <section aria-label="实时搜查" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">实时搜查</p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          搜查源和变化事件还没读到。后端 realtime_search.py 产出快照后这里自动显示。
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
            {data.demo && (
              <p
                role="status"
                className="mt-1 text-[13px] leading-5 text-[var(--amber)]"
              >
                {data.readError || "示例数据：没连上实时搜查快照。"}
              </p>
            )}
          </div>
          <button
            type="button"
            aria-label="刷新实时搜查"
            onClick={onRefresh}
            className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--accent)]"
          >
            {refreshing ? "刷新中" : "刷新"}
          </button>
        </div>
      </section>

      <section aria-label="搜查源" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">搜查源</p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          每个源的最后查时间、状态、条目数；失败带原因，不拿旧数充新数。
        </p>
        {data.sources.length === 0 ? (
          <p className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
            还没有搜查源。realtime_watch 的 sources.json 里加源后这里会出现。
          </p>
        ) : (
          <ul className="grp-divide mt-2 border-t border-[var(--border)]">
            {data.sources.map((s) => {
              const st = rtStatus(s.status);
              return (
                <li key={s.url} className="py-2.5">
                  <div className="flex items-baseline gap-2">
                    <span className="min-w-0 flex-1 text-[15px] font-semibold leading-5 text-[var(--text)]">
                      {s.name}
                    </span>
                    <span
                      className={`shrink-0 rounded-full px-2 py-0.5 text-[12px] font-medium ${st.cls}`}
                    >
                      {st.text}
                    </span>
                  </div>
                  <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
                    最后查 {rtChecked(s.lastCheckedAt, now)}
                    {s.interval ? ` · 每 ${Math.max(1, Math.round(s.interval / 60))} 分钟` : ""}
                    {s.items ? ` · ${s.items} 条` : ""}
                    {s.fails ? ` · 连续失败 ${s.fails} 次` : ""}
                  </p>
                  {s.hub && (
                    <p className="one-line mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
                      推送 hub：{s.hub}
                    </p>
                  )}
                  {s.lastError && (
                    <p className="mt-0.5 text-[13px] leading-5 text-[var(--red)]">
                      上次失败：{s.lastError}
                    </p>
                  )}
                  {s.stale && (
                    <p className="mt-0.5 text-[13px] leading-5 text-[var(--amber)]">
                      超过三个间隔没查，可能卡住了。
                    </p>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <section aria-label="变化事件" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">变化事件</p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          最近的在前，带来源、时间和改动摘要；页面变化可展开看 diff。
        </p>
        {data.events.length === 0 ? (
          <p className="mt-2 text-[14px] leading-6 text-[var(--dim)]">
            还没有变化事件。源有更新时这里会出现。
          </p>
        ) : (
          <ol className="mt-2 border-t border-[var(--border)]">
            {[...data.events].reverse().map((e) => (
              <li
                key={`${e.seq}-${e.source}-${e.at}`}
                className="border-b border-[var(--border)] py-2.5 last:border-b-0"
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
      </section>

      {data.errors.length > 0 && (
        <section aria-label="搜查错误" className="grp px-5 py-4">
          <p className="text-[17px] font-semibold text-[var(--text)]">失败的源</p>
          <ul className="grp-divide mt-2 border-t border-[var(--border)]">
            {data.errors.map((e, i) => (
              <li key={`${e.source}-${i}`} className="py-2 text-[14px] leading-6">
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
  const [onlyRunning, setOnlyRunning] = useState(false);
  const [showAllStuck, setShowAllStuck] = useState(false);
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
  const shownStuck = showAllStuck ? stuckBots : stuckBots.slice(0, 8);
  // Member lists fold by default: first screen is one row per cluster
  // （群名 + 人数 + 在干活几人）, tap to see the people.
  const q = query.trim().toLowerCase();
  const matches = (b: Bot) =>
    (!onlyRunning || b.running) &&
    (!q || `${displayName(b.name)} ${b.fn}`.toLowerCase().includes(q));
  const clusters = clusterGroups(bots.filter(matches), fnOrder);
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
        className="flex min-h-[72px] w-full items-center gap-4 rounded-[24px] px-3 py-3.5 text-left hover:bg-[var(--surface-alt)]"
      >
        <Avatar name={b.name} running={b.running} chief={b.name === chief?.name} size={56} />
        <span className="min-w-0 flex-1">
          <span className="flex items-baseline gap-2">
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
            {b.last && (
              <span className="shrink-0 text-[12px] leading-4 tabular-nums text-[var(--chat-meta)]">
                {listTimeLabel(b.last)}
              </span>
            )}
          </span>
          <span className="one-line mt-0.5 block text-[14px] leading-5 text-[var(--dim)]">
            {line}
          </span>
        </span>
      </button>
    );
  };
  const topHonor = [...honors.values()].sort((a, b) => b.total - a.total)[0];
  return (
    <div>
      <div className="mb-3 space-y-3">
        <PatrolCard snap={snap} pushMode={pushMode} />
        <RealtimeSearchCard data={realtime} now={now} onOpen={onOpenRealtime} />
        <ContextPolicyCard snap={snap} />
        <SessionsLiveCard snap={snap} />
        <ContextLogCard snap={snap} />
        <QueueBoard bots={bots} />
        <AgentMsgSection bots={bots} />
        <OrcaStatusCard snap={snap} />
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
            ? `数据更新 ${clockText(new Date(dataMs).toISOString())} · ${ageText(now - dataMs)} · ${pushMode === "live" ? "SSE 实时推送中" : pushMode === "off" ? "自动更新已关" : "SSE 没接上，20 秒轮询兜底（巡检在拉起）"}`
            : `数据更新时间未知 · ${pushMode === "live" ? "SSE 实时推送中" : pushMode === "off" ? "自动更新已关" : "SSE 没接上，20 秒轮询兜底（巡检在拉起）"}`}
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
            {stuckBots.length > 8 && (
              <button
                type="button"
                aria-label={
                  showAllStuck
                    ? "收起可能卡住的人"
                    : `展开其余 ${stuckBots.length - 8} 个可能卡住的人`
                }
                aria-expanded={showAllStuck}
                onClick={() => setShowAllStuck((v) => !v)}
                className="flex min-h-[48px] w-full items-center justify-center py-2 text-[15px] font-medium text-[var(--accent)]"
              >
                {showAllStuck
                  ? "收起"
                  : `还有 ${stuckBots.length - 8} 人可能卡住，展开看`}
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
        <button
          type="button"
          aria-pressed={onlyRunning}
          onClick={() => setOnlyRunning((v) => !v)}
          className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-3.5 py-2 text-sm font-medium ${
            onlyRunning
              ? "bg-[var(--accent)] text-[var(--on-accent)]"
              : "bg-[var(--surface)] text-[var(--dim)]"
          }`}
        >
          只看在干活的
        </button>
      </div>
      <div className="grp grp-divide mt-3">
        {q || onlyRunning
          ? clusters.flatMap((c) => c.bots).map(row)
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
          <p className="py-10 text-center text-[15px] text-[var(--dim)]">
            没有这样的人。
          </p>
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
  onBot,
}: {
  snap: Snapshot;
  bots: Bot[];
  chief: Bot | null;
  awards: Award[];
  onBot: (name: string) => void;
}) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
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
  const visible = showAll ? rows : rows.slice(0, 15);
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
    formRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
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
      <EvolutionSection snap={snap} />
      {/* 排行榜 */}
      <section aria-label="积分排行榜" className="grp">
        <div className="flex items-baseline gap-2 px-4 pb-1 pt-4">
          <h3 className="sec-title">排行榜</h3>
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
            <p>自动勋章按真实记录发：首交付、交付能手、顶梁章、严把关、想法多、想法王。</p>
          </div>
        )}
        <div className="grp-divide">
          {visible.map((r, i) => {
            const isOpen = expanded === r.bot.name;
            const medalCount = r.autoMedals.length + r.medals.length;
            return (
              <div key={r.bot.name}>
                <div className="flex items-center gap-2 px-3 py-1.5">
                  <span
                    aria-label={`第 ${i + 1} 名`}
                    className={`grid h-9 w-9 shrink-0 place-items-center rounded-full text-[15px] font-bold tabular-nums ${
                      i < 3
                        ? "bg-[var(--accent)] text-[var(--on-accent)]"
                        : "bg-[var(--surface-alt)] text-[var(--dim)]"
                    }`}
                  >
                    {i + 1}
                  </span>
                  <Avatar
                    name={r.bot.name}
                    running={r.bot.running}
                    chief={r.bot.name === chief?.name}
                    size={38}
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
                  <span className="shrink-0 text-right">
                    <span className="block text-[20px] font-bold leading-6 tabular-nums text-[var(--text)]">
                      {r.total}
                    </span>
                    <span className="block text-xs text-[var(--faint)]">分</span>
                  </span>
                  <button
                    type="button"
                    aria-label={`给${displayName(r.bot.name)}授奖或扣分`}
                    onClick={() => startGrant(r.bot)}
                    className="flex min-h-[48px] shrink-0 items-center gap-1 rounded-full bg-[var(--surface-alt)] px-3 py-2 text-sm font-medium text-[var(--text)]"
                  >
                    <Icon d={ICON.medal} size={15} />
                    授奖
                  </button>
                </div>
                {isOpen && (
                  <div className="obs-panel px-4 pb-3 pl-[60px]">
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
                              className="flex items-center gap-1.5 rounded-full bg-[var(--surface-alt)] py-1 pl-1 pr-2.5 text-[13px] font-medium text-[var(--text)]"
                            >
                              <MedalCoin char={m?.char ?? "章"} name={m?.name ?? "勋章"} granted size={24} />
                              {m?.name ?? "勋章"}
                            </span>
                          );
                        })}
                        {r.autoMedals.map((m) => (
                          <span
                            key={m.id}
                            className="flex items-center gap-1.5 rounded-full bg-[var(--surface-alt)] py-1 pl-1 pr-2.5 text-[13px] font-medium text-[var(--text)]"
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
                  </div>
                )}
              </div>
            );
          })}
        </div>
        {rows.length > 15 && (
          <button
            type="button"
            aria-label={showAll ? "只看前 15 名" : `看全部 ${rows.length} 个人`}
            onClick={() => setShowAll((v) => !v)}
            className="flex min-h-[52px] w-full items-center justify-center border-t border-[var(--border)] text-[15px] font-medium text-[var(--accent)]"
          >
            {showAll ? "只看前 15 名" : `看全部 ${rows.length} 个人`}
          </button>
        )}
        {rows.length === 0 && (
          <p className="px-4 py-8 text-center text-[15px] text-[var(--dim)]">
            名单还没加载出来，稍等一下。
          </p>
        )}
      </section>

      {/* 你来授奖 / 扣分 */}
      <section aria-label="授奖" className="grp px-4 py-4" ref={formRef}>
        <h3 className="sec-title">你来授奖</h3>
        <p className="mt-1 text-sm leading-6 text-[var(--dim)]">
          选人、选勋章或分数、写一句理由，点下去立刻进排行榜，记录在下面可查。
        </p>
        {pick ? (
          <div className="mt-3 flex items-center gap-2.5 rounded-[20px] bg-[var(--surface-alt)] px-3 py-2">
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

        <div className="mt-3 grid grid-cols-3 gap-2" role="group" aria-label="授奖方式">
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
                className={`flex min-h-[56px] items-center gap-2.5 rounded-[20px] px-3 py-2 text-left ${
                  medalId === m.id
                    ? "bg-[var(--surface-alt)] shadow-[inset_0_0_0_2px_var(--accent)]"
                    : "bg-[var(--surface-alt)]"
                }`}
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
          className="mt-3 flex min-h-[56px] w-full items-center justify-center gap-2 rounded-full bg-[var(--accent)] text-[17px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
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
      </section>

      {/* 奖惩记录 */}
      <section aria-label="奖惩记录" className="grp">
        <div className="flex items-baseline gap-2 px-4 pb-1 pt-4">
          <h3 className="sec-title">奖惩记录</h3>
          <span className="text-sm text-[var(--dim)]">
            {awards.length > 0 ? `你亲授的 ${awards.length} 条` : "还没有你亲授的"}
          </span>
        </div>
        {awards.length === 0 ? (
          <p className="px-4 pb-5 pt-1 text-[15px] leading-7 text-[var(--dim)]">
            谁干得好，就在上面给他授一枚章；没做好扣分也行，只扣分、不羞辱。授过的都记在这里。
          </p>
        ) : (
          <div className="grp-divide pb-2">
            {awards.slice(0, 30).map((a) => {
              const m = a.kind === "medal" ? grantMedalOf(a.medal) : undefined;
              const when = parseTime(a.createdAt);
              return (
                <div key={a.id} className="flex items-center gap-2.5 px-4 py-2">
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
    </div>
  );
}

const DISPUTE_WORDS = ["红", "缺陷", "待核", "分歧", "裁决", "假测试", "不过门", "失败", "冲突", "质疑", "复核"];

function DisputesPanel({ snap, onBot }: { snap: Snapshot; onBot: (name: string) => void }) {
  const { displayName } = usePrefsCtx();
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
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
        <Plaque value={String(verifying.length)} label="待验收 / 失败任务" danger={verifying.some((t) => t.status === "FAILED")} />
        <Plaque value={String(flagged.length)} label="复核相关记录（快照内）" />
        <Plaque value={String(snap.tasks.filter((t) => t.status === "BLOCKED").length)} label="等前置" />
      </div>
      {verifying.length > 0 && (
        <>
          <h3 className="mt-7 text-base font-semibold text-[var(--text)]">等裁决的任务</h3>
          <div className="mt-1 divide-y divide-[var(--border)]">
            {verifying.map((t) => (
              <div key={t.id} className="py-3">
                <p className="flex items-center gap-2.5 text-[15px]">
                  <StatusDot status={t.status} />
                  <span className="font-mono text-[13px] text-[var(--dim)]">{t.id.split("-")[0]}</span>
                  <span className="font-medium text-[var(--text)]">{t.title || t.id}</span>
                  <span className="text-[13px] text-[var(--dim)]">{STATUS_LABEL[t.status]}</span>
                </p>
                {t.evidence && (
                  <div className="mt-1 pl-6">
                    <ExpandableText text={t.evidence} />
                  </div>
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
      <h3 className="mt-7 text-base font-semibold text-[var(--text)]">复核 / 裁决记录</h3>
      {flagged.length === 0 ? (
        <p className="py-8 text-center text-sm text-[var(--dim)]">快照里没有复核相关记录。</p>
      ) : (
        <div>
          {flagged.slice(0, 60).map((m) => (
            <MessageRow key={m.id} m={m} onBot={onBot} />
          ))}
        </div>
      )}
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
    return [...events, ...msgs];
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
  const hist = [...history].reverse();
  const last = hist[0];
  const sentence = (h: HistoryPoint) =>
    `做完 ${h.done} 件（共 ${h.total}）${h.running ? `，${h.running} 件在做` : ""}${h.blocked ? `，${h.blocked} 件在等别人` : ""}`;
  const [more, setMore] = useState(20);
  return (
    <div>
      <p className="page-lede">
        {last ? `最近一次 ${clockText(last.at)}：${sentence(last)}。` : "还没有记下来的时间点。"}
      </p>
      {hist.length > 0 && (
        <section aria-label="以前的时间点" className="grp grp-divide mt-3 px-2">
          {hist.slice(0, more).map((h, i) => (
            <ActivityRow
              key={`${h.at}-${i}`}
              time={h.at}
              label={<span className="text-[var(--text)]">{sentence(h)}</span>}
              text={h.latestEvent ? humanizeLog(h.latestEvent) : "这个时间点没有别的说明。"}
            />
          ))}
          {hist.length > more && (
            <button
              type="button"
              onClick={() => setMore((v) => v + 30)}
              className="flex min-h-[44px] w-full items-center justify-center text-[14px] text-[var(--dim)]"
            >
              再看早一点的（还有 {hist.length - more} 个）
            </button>
          )}
        </section>
      )}
      <details className="fold grp mt-3">
        <summary className="fold-head">一条条重放（{stream.length} 条）</summary>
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
      </details>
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
  return (
    <div className="space-y-3">
      <p className="px-1 text-sm leading-6 text-[var(--dim)]">
        常用指令存成模板，带 {"{{占位符}}"} 的填好参数、预览没问题，再填入{targetLabel}草稿——不直接发送，你确认了再发。聊天里长按一条消息、点「收藏为模板」也能把一句话存进来。设计借鉴 CrewVela（MIT）。
      </p>
      {notice && <p role="status" className="px-1 text-sm font-medium text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="px-1 text-sm text-[var(--red)]">{error}</p>}
      {using && (
        <section aria-label={`使用模板 ${using.title}`} className="rounded-[24px] bg-[var(--surface)] px-5 py-4 ring-1 ring-[var(--accent)]">
          <p className="text-[16px] font-semibold text-[var(--text)]">用模板「{using.title}」</p>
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
              onClick={() => onUse(preview)}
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
      <div className="grp grp-divide px-5">
        {templatesQ.isPending && <p className="py-4 text-[15px] text-[var(--dim)]">正在打开模板库…</p>}
        {templates.map((t) => (
          <div key={t.id} className="py-3">
            <p className="flex flex-wrap items-baseline gap-x-2">
              <span className="text-[16px] font-semibold text-[var(--text)]">{t.title}</span>
              <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--dim)]">
                {t.source === "preset" ? "预置" : t.source === "favorite" ? "收藏来的" : "我建的"}
              </span>
              {templateParams(t.body).length > 0 && (
                <span className="text-[13px] text-[var(--faint)]">
                  参数：{templateParams(t.body).join("、")}
                </span>
              )}
            </p>
            <p className="mt-1 break-words text-[14px] leading-6 text-[var(--dim)]">{t.body}</p>
            <div className="mt-2 flex flex-wrap gap-1.5">
              <button
                type="button"
                aria-label={`使用模板 ${t.title}`}
                onClick={() => {
                  setUsing(t);
                  setValues({});
                  setNotice("");
                  window.scrollTo({ top: 0 });
                }}
                className="flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-4 py-2 text-[15px] font-semibold text-[var(--on-accent)]"
              >
                用这个
              </button>
              <button
                type="button"
                aria-label={`编辑模板 ${t.title}`}
                onClick={() => setEditing({ id: t.id, title: t.title, body: t.body })}
                className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[15px] font-medium text-[var(--text)]"
              >
                编辑
              </button>
              <button
                type="button"
                aria-label={`删除模板 ${t.title}`}
                disabled={remove.isPending}
                onClick={() => remove.mutate(t.id)}
                className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[15px] font-medium text-[var(--red)] disabled:opacity-50"
              >
                删除
              </button>
            </div>
          </div>
        ))}
        {!templatesQ.isPending && templates.length === 0 && (
          <p className="py-4 text-[15px] text-[var(--dim)]">模板库是空的，在下面新建一个。</p>
        )}
      </div>
      {editing ? (
        <section aria-label="编辑模板" className="rounded-[24px] bg-[var(--surface)] px-5 py-4">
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
      ) : (
        <button
          type="button"
          aria-label="新建模板"
          onClick={() => setEditing({ id: "", title: "", body: "" })}
          className="flex min-h-[56px] w-full items-center justify-center gap-2 rounded-full bg-[var(--surface)] px-4 py-3 text-[16px] font-semibold text-[var(--text)] ring-1 ring-[var(--border)]"
        >
          <Icon d={ICON.plus} size={18} />
          新建模板
        </button>
      )}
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
          <DailySection title="要留意" lines={current.anomalies} open />
          <DailySection title="等你定" lines={current.gates} open />
          <DailySection title="做完了" lines={current.done} />
          <DailySection title="没办完" lines={current.pending} />
          <DailySection title="花钱" lines={current.costs} />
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
  };
  return (
    <div className="space-y-3">
      <p className="px-1 text-sm leading-6 text-[var(--dim)]">
        跨单聊、群聊、往来记录、任务、想法和消息队列一起搜，文件名和产物名也能搜。点一条跳回原来的地方并高亮。设计借鉴 CrewVela（MIT）。
      </p>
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
      {submitted && !searchQ.isFetching && (
        <p className="px-1 text-sm tabular-nums text-[var(--dim)]" role="status">
          「{submitted}」找到 {searchQ.data?.total ?? 0} 条
          {(searchQ.data?.total ?? 0) > hits.length ? `，先看最近 ${hits.length} 条` : ""}
        </p>
      )}
      <div className="grp grp-divide px-5">
        {hits.map((hit, i) => (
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
        {submitted && !searchQ.isFetching && hits.length === 0 && (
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
      setNotice(bound ? "存好了。" : "存好了。还没绑定，绑好之前不会往飞书发任何东西。");
      queryClient.invalidateQueries({ queryKey: ["feishu"] });
    },
    onError: (e) => setError(e instanceof Error ? e.message : "没存上，再试一次。"),
  });
  const copyDraft = async () => {
    try {
      await navigator.clipboard.writeText(draftText);
      setNotice("测试提问复制好了，粘到飞书群里就能用。");
    } catch {
      setError("复制没成，长按选中文字手动复制。");
    }
  };
  return (
    <div className="space-y-3">
      <section aria-label="飞书绑定状态" className="rounded-[24px] bg-[var(--surface)] px-5 py-4 ring-1 ring-[var(--accent)]">
        <p className="flex flex-wrap items-center gap-2">
          <span className="text-[17px] font-semibold text-[var(--text)]">飞书群提问</span>
          <span className={`rounded-full px-2.5 py-0.5 text-[13px] font-semibold ${
            bound ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "bg-[var(--surface-alt)] text-[var(--amber)]"
          }`}>
            {feishuQ.isPending ? "查绑定中" : bound ? "已绑定" : "未绑定"}
          </span>
        </p>
        <p className="mt-1.5 text-[15px] leading-6 text-[var(--dim)]">
          {bound
            ? "凭据齐了，可以往飞书群发消息。群里提问进现有消息队列，由负责回复的人答，回复回飞书；断网恢复只到一次，不重复。"
            : "还没连通，不假装已绑定。只接飞书一条通道，不扩其他聊天软件。凭据齐不齐只显状态，绝不显值。"}
        </p>
        {!feishuQ.isPending && (
          <p className="mt-1 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
            应用编号 {saved?.hasAppId ? "已注入" : "未注入"} · 应用密钥 {saved?.hasAppSecret ? "已注入" : "未注入"} · 群编号 {saved?.hasChatId ? "已注入" : "未注入"}
          </p>
        )}
      </section>
      <section aria-label="绑定步骤" className="rounded-[24px] bg-[var(--surface)] px-5 py-4">
        <p className="text-[16px] font-semibold text-[var(--text)]">绑定步骤</p>
        <ol className="mt-2 list-decimal space-y-2 pl-5 text-[15px] leading-6 text-[var(--dim)]">
          <li>在飞书开放平台建一个企业自建应用，开启机器人能力，拿到应用编号和密钥。</li>
          <li>把机器人拉进要提问的飞书群，取到群编号；群名填到下面。</li>
          <li>三样凭据存安全保管，由宿主注入环境（FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_CHAT_ID），不写进文件和页面。</li>
          <li>事件订阅二选一：长连接常驻进程，或公网回调转发进控制台消息队列。收到的提问进现有队列状态机，不另建一套待我定。</li>
          <li>负责回复的人在下面选好（按中文名）；绑好后这里能直接发测试消息到群里。</li>
        </ol>
      </section>
      <section aria-label="飞书预留设置" className="rounded-[24px] bg-[var(--surface)] px-5 py-4">
        <label className="block text-sm text-[var(--dim)]">
          飞书群名（预留）
          <input
            {...FIELDS.saveFeishu.groupName}
            type="text"
            aria-label="飞书群名"
            placeholder="比如：示例工程群"
            value={group}
            onChange={(e) => setGroupName(e.target.value)}
            className="mt-1 min-h-[52px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
        </label>
        <label className="mt-3 block text-sm text-[var(--dim)]">
          负责回复的人
          <select
            aria-label="飞书负责回复的人"
            value={responderCn}
            onChange={(e) => setResponder(e.target.value)}
            className="mt-1 min-h-[52px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base text-[var(--text)] outline-none"
          >
            {[chiefName, ...bots.map((b) => displayName(b.name))]
              .filter((v, i, arr) => arr.indexOf(v) === i)
              .slice(0, 60)
              .map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
          </select>
        </label>
        <label className="mt-3 block text-sm text-[var(--dim)]">
          测试提问草稿
          <textarea
            {...FIELDS.saveFeishu.draft}
            aria-label="飞书测试提问草稿"
            rows={3}
            value={draftText}
            onChange={(e) => setDraft(e.target.value)}
            className="mt-1 w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base leading-6 text-[var(--text)] outline-none"
          />
        </label>
        <div className="mt-3 flex flex-wrap gap-1.5">
          {bound && (
            <button
              type="button"
              aria-label="把草稿发到飞书群"
              disabled={send.isPending || !draftText.trim()}
              onClick={() => send.mutate()}
              className="flex min-h-[56px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
            >
              发到飞书群
            </button>
          )}
          <button
            type="button"
            aria-label="复制测试提问"
            onClick={() => void copyDraft()}
            className="flex min-h-[56px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)]"
          >
            复制测试提问
          </button>
          <button
            type="button"
            aria-label="存下飞书预留设置"
            disabled={save.isPending}
            onClick={() => save.mutate()}
            className="flex min-h-[56px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-3 text-[16px] font-semibold text-[var(--text)] disabled:opacity-50"
          >
            存下设置
          </button>
        </div>
        {notice && <p role="status" className="mt-2 text-sm font-medium text-[var(--text)]">{notice}</p>}
        {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      </section>
    </div>
  );
}

// ---------- 愿景思维导图 / 平台清单 / 费用额度 ----------
// Vision is a real mind map: one centre, six branch lines, two child
// nodes per branch, dashed cross-line dependencies. Drag to pan, pinch
// or +/- to zoom, tap any node for its detail card. Platform and cost
// data are the recorded facts from the brief (2026-12-14); anything not
// recorded says 未记录 / 待接入自动刷新 — numbers are never invented.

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
    costNote: "订阅内额度还没接入自动刷新",
    costUsed: "今日消耗未记录",
    costUpdated: "待接入自动刷新",
    costBarPct: null,
    costBarLabel: "额度待接入",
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
    costUpdated: "待接入自动刷新",
    costBarPct: null,
    costBarLabel: "额度待接入",
  },
  {
    name: "Claude Code",
    tier: "高端",
    model: "Sonnet 5 主力（经 ys666 中转，0.125 倍分组）",
    effort: "思考未记录",
    who: "审美与提示词把关（名单里对上的人列在下面）",
    status: "在用 · 审美把关、提示词、EGI",
    costBig: "$10.12",
    costNote: "ys666 余额 · 2026-12-14 查账；12-13 一天花 $43.39",
    costUsed: "Claude Code 12-13 花 $12.59，单日上限 $3",
    costUpdated: "2026-12-14 核对",
    costBarPct: null,
    costBarLabel: "总量未记录，进度待接入 · 红线：最多可用 60%",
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
    costUpdated: "待接入自动刷新",
    costBarPct: null,
    costBarLabel: "额度待接入",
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
    costUpdated: "待接入自动刷新",
    costBarPct: null,
    costBarLabel: "额度待接入",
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
    costUpdated: "待接入自动刷新",
    costBarPct: null,
    costBarLabel: "额度待接入",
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
    costUpdated: "待接入自动刷新",
    costBarPct: null,
    costBarLabel: "额度待接入",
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
    costUpdated: "待接入自动刷新",
    costBarPct: null,
    costBarLabel: "额度待接入",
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
    costUpdated: "待接入自动刷新",
    costBarPct: null,
    costBarLabel: "额度待接入",
  },
  {
    name: "GLM API",
    tier: "中端",
    model: "glm-5.3 直连",
    effort: "思考未记录",
    who: "按需直连调用（名单里对上的人列在下面）",
    status: "在用 · 密钥已存安全保管并实测通",
    costBig: "未记录",
    costNote: "订阅内具体剩余额度未记录",
    costUsed: "今日消耗未记录",
    costUpdated: "待接入自动刷新",
    costBarPct: null,
    costBarLabel: "额度待接入",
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
    costUpdated: "待接入自动刷新",
    costBarPct: null,
    costBarLabel: "额度待接入",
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
    costUpdated: "待接入自动刷新",
    costBarPct: null,
    costBarLabel: "额度待接入",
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
  "demo-project": {
    vision: "通用开放世界小说运行时，模型原生表达、宿主退到不可见",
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
    next: "真数据自动刷新全接通",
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
  "demo-project": { col: 0, row: 0 },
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
  { from: "egi", to: "demo-project", label: "表达进游戏", lx: 98, ly: 220 },
  { from: "stream", to: "demo-project", label: "流式进游戏", lx: 195, ly: 368 },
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
      { label: "总愿景", value: "通用开放世界小说运行时，模型原生表达、宿主退到不可见" },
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
      ? "示例项目"
      : (byId.get(selected)?.title ??
        branches.flatMap((b) => b.children).find((c) => c.id === selected)?.title ??
        "示例项目");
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
            aria-label="看节点详情：示例项目总愿景"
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
            <span className="vision-centre-title block font-bold leading-tight">示例项目</span>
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
  const [open, setOpen] = useState<string>("");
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
            ? quotaSummaryLine(snap, p.name).replace(/^真额度：/, "")
            : pending
              ? "还没接上"
              : "没记录";
          const isOpen = open === p.name;
          const logo = PLATFORM_LOGO[p.name];
          return (
            <section key={p.name} aria-label={`平台 ${p.name}`}>
              <button
                type="button"
                aria-expanded={isOpen}
                onClick={() => setOpen(isOpen ? "" : p.name)}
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
                <span aria-hidden="true" className={`chevron shrink-0 text-[var(--faint)] ${isOpen ? "open" : ""}`}>▾</span>
              </button>
              {isOpen && (
                <div className="obs-item plat-detail">
                  {rest && <p className="text-[14px] leading-6 text-[var(--text)]">{rest}</p>}
                  <DetailLine label="模型" value={p.model} />
                  <DetailLine label="额度" value={quotaText} />
                  <DetailLine
                    label="谁在用"
                    value={
                      users.length
                        ? `${users.slice(0, 8).map((b) => displayName(b.name)).join("、")}${users.length > 8 ? ` 等 ${users.length} 人` : ""}`
                        : p.who
                    }
                  />
                  <DetailLine label="思考" value={p.effort} />
                  {pending && (
                    <p className="break-all text-[12px] leading-5 text-[var(--faint)]">接入说明：{pending.note}</p>
                  )}
                </div>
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
      return `真额度：5小时剩余 ${lane.remain5hPct ?? "未记录"}% · 本周剩余 ${lane.remainWeekPct ?? "未记录"}%`;
    const week = provider.windows.find((w) => w.label === "周窗") ?? provider.windows[0];
    if (week)
      return `真额度：${week.label}剩余 ${week.remaining ?? "未记录"}/${week.total ?? "未记录"}（已用 ${week.usedPct ?? "未记录"}%）`;
  }
  if (pending) return `额度还没接上：${pending.note}`;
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
}: {
  remainPct: number | null;
  usedPct: number | null;
  label: string;
  pending?: boolean;
}) {
  const r = 44;
  const c = 2 * Math.PI * r;
  const filled = remainPct === null ? 0 : Math.max(0, Math.min(100, remainPct));
  const [shown, setShown] = useState(0);
  useEffect(() => {
    const t = requestAnimationFrame(() => setShown(filled));
    return () => cancelAnimationFrame(t);
  }, [filled]);
  const tone = quotaTone(usedPct);
  return (
    <span
      className="relative grid h-[108px] w-[108px] shrink-0 place-items-center"
      role="img"
      aria-label={label}
    >
      <span
        aria-hidden="true"
        className="absolute inset-1 rounded-full"
        style={{
          background: pending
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
          strokeDasharray={pending ? "4 7" : undefined}
          strokeLinecap="round"
        />
        {!pending && (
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
          {pending || remainPct === null ? "—" : `${remainPct}%`}
        </span>
        <span className="block text-[11px] leading-4 text-[var(--dim)]">
          {pending ? "还没接上" : "剩余"}
        </span>
      </span>
    </span>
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
        深浅是当天控制台真实记录条数（快照节点 + 互发消息 + 事件），点格子看当天。没有记录的日子就是空格。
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
            ? `${pickedCell.date.getMonth() + 1}月${pickedCell.date.getDate()}日：${pickedCell.total} 条（快照 ${pickedCell.snaps} · 消息 ${pickedCell.msgs} · 事件 ${pickedCell.events}）`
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
          aria-label="刷新真额度"
          disabled={refreshing}
          onClick={onRefreshCosts}
          className="flex min-h-[48px] items-center gap-2 rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[15px] font-medium text-[var(--text)] disabled:opacity-50"
        >
          <Icon d={ICON.refresh} size={16} />
          {refreshing ? "正在刷新…" : "刷新真额度"}
        </button>
      </div>
      <FreshLine iso={q.fetchedAt} label="额度抓取时间" />
      {byProvider.length === 0 && (
        <section aria-label="额度总览" className="grp px-5 py-5">
          <p className="text-[15px] leading-6 text-[var(--text)]">
            还没抓到真额度，点刷新请小总重跑 quota.py 回写。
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
            aria-label={`${p.label} 真额度`}
            className="grp px-5 py-5"
            style={{
              background: `radial-gradient(110% 150% at 90% -30%, ${pTone.glow} 0%, transparent 55%), var(--surface)`,
            }}
          >
            <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
              <span className="text-[19px] font-semibold text-[var(--text)]">{p.label}</span>
              <span className="rounded-full bg-[var(--accent)] px-2 py-0.5 text-xs font-semibold text-[var(--on-accent)]">
                真数据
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
                    label={`${p.label} ${w.windowLabel}剩余 ${w.remainPct ?? "未记录"}%`}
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
        <section aria-label="额度待接入的平台" className="grp px-5 py-5">
          <p className="text-[17px] font-semibold text-[var(--text)]">还没接上</p>
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
            接口已备，登录态加密不提取明文，等安全通道接通再显真数。
          </p>
          <div className="mt-4 grid grid-cols-2 gap-x-3 gap-y-5">
            {q.pending.map((p) => (
              <div key={p.provider} className="flex flex-col items-center text-center">
                <QuotaRing
                  remainPct={null}
                  usedPct={null}
                  pending
                  label={`${p.label} 额度还没接上`}
                />
                <p className="mt-2 text-[15px] font-semibold text-[var(--text)]">{p.label}</p>
                <p className="text-[13px] leading-5 text-[var(--dim)]">{p.note}</p>
              </div>
            ))}
          </div>
        </section>
      )}
      <p className="px-1 text-[13px] leading-5 text-[var(--faint)]">
        额度来源：{q.source || "quota-live.json"}
        {fetched ? ` · 抓取于 ${fetched}` : " · 还没抓到真数据"}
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
type CostWindow = "today" | "week" | "month";
function costWindowStart(w: CostWindow): number {
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  if (w === "week") d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  if (w === "month") d.setDate(1);
  return d.getTime();
}
function usdText(v: number | null): string {
  return v === null ? "待核对" : `$${v.toFixed(v < 1 ? 3 : 2)}`;
}

function CostOverview({ snap }: { snap: Snapshot }) {
  const c: CostData = snap.costs;
  const bought = c.subscriptions.filter((s) => s.state === "已购");
  const notBought = c.subscriptions.filter((s) => s.state === "未买");
  return (
    <section aria-label="费用总览" className="grp px-5 py-5">
      <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
        <div>
          <p className="text-[13px] font-medium text-[var(--dim)]">今日实际花费</p>
          <p className="text-[44px] font-bold leading-[48px] tabular-nums text-[var(--text)]">
            {usdText(c.todaySpentUsd)}
          </p>
        </div>
        <div>
          <p className="text-[13px] font-medium text-[var(--dim)]">本月实际花费</p>
          <p className="text-[28px] font-bold leading-[36px] tabular-nums text-[var(--text)]">
            {usdText(c.monthSpentUsd)}
          </p>
        </div>
        <div>
          <p className="text-[13px] font-medium text-[var(--dim)]">ys666 余额</p>
          <p className="text-[28px] font-bold leading-[36px] tabular-nums text-[var(--text)]">
            {usdText(c.balanceUsd)}
          </p>
        </div>
      </div>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        {c.todayNote}。{c.monthNote}。{c.balanceNote}。
      </p>
      <div className="mt-2">
        <FreshLine iso={c.checkedAt} label="费用查账时间" />
      </div>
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
    </section>
  );
}

function CostAlerts({ snap }: { snap: Snapshot }) {
  const c: CostData = snap.costs;
  const alerts: { level: "red" | "yellow" | "green"; text: string }[] = [];
  for (const d of c.daily) {
    if (d.spentUsd !== null && d.spentUsd > 5)
      alerts.push({ level: "red", text: `${d.date} 一天花了 $${d.spentUsd.toFixed(2)}，超单日 $5 告警线。${d.note}` });
  }
  const claude = c.models.find((m) => m.name.includes("Claude Code"));
  if (claude?.spentUsd != null && claude.spentUsd > 3)
    alerts.push({ level: "red", text: `Claude Code ${claude.window}花了 $${claude.spentUsd.toFixed(2)}，超单日上限 $3。` });
  const preset = c.models.find((m) => m.name.includes("现行预置"));
  if (preset?.spentUsd != null)
    alerts.push({
      level: preset.spentUsd >= 2 ? "red" : preset.spentUsd >= 1.6 ? "yellow" : "green",
      text: `现行预置钥匙今日约 $${preset.spentUsd.toFixed(3)}，限额 $2${preset.spentUsd >= 2 ? "，已超限" : "，在限额内"}。`,
    });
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
  const start = costWindowStart(win);
  const rows = snap.costs.daily.filter((d) => {
    const ms = Date.parse(`${d.date}T00:00:00`);
    return !Number.isNaN(ms) && ms >= start;
  });
  const max = Math.max(0.01, ...rows.map((d) => d.spentUsd ?? 0));
  return (
    <section aria-label="按天花费趋势" className="grp px-5 py-5">
      <h3 className="text-[17px] font-semibold text-[var(--text)]">按天花费</h3>
      {rows.length === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          这个时间窗里还没有查账记录，待核对，不编数。
        </p>
      ) : (
        <div className="mt-3 space-y-3">
          {rows.map((d) => (
            <div key={d.date}>
              <p className="flex flex-wrap justify-between gap-2 text-[14px] tabular-nums text-[var(--text)]">
                <span className="font-medium">{d.date}</span>
                <span className={(d.spentUsd ?? 0) > 5 ? "font-semibold text-[var(--red)]" : ""}>
                  {usdText(d.spentUsd)}
                </span>
              </p>
              <div className="mt-1 h-2.5 overflow-hidden rounded-full bg-[var(--surface-alt)]">
                <div
                  className="bar-fill h-full rounded-full"
                  style={{
                    width: `${Math.max(1.5, ((d.spentUsd ?? 0) / max) * 100)}%`,
                    background: (d.spentUsd ?? 0) > 5 ? "var(--red)" : "var(--primary)",
                  }}
                />
              </div>
              <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">{d.note}</p>
            </div>
          ))}
        </div>
      )}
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
                      value={`${recs} 条（控制台真实记录，非费用）`}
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
        DS-Bot 式按 Bot 统计：条数是窗口内真实想法记录，是活动量不是费用。按人费用真账见上面「按人费用」卡，不拿记录数冒充花费。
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
    <div className="space-y-4">
      {/* 顶部先明示抓取时间与来源：已接哪几家、未接哪几家，
          未接的只标待接入，不显假数。 */}
      <section aria-label="额度抓取时间与来源" className="grp px-5 py-4">
        <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">
          额度抓取时间与来源
        </h3>
        <div className="mt-1">
          <FreshLine iso={snap.quota.fetchedAt} label="额度抓取时间" />
        </div>
        <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
          来源：{snap.quota.source || "未记录"} · 已接真数据：
          {snap.quota.providers.map((p) => p.label || p.provider).join("、") ||
            "还没接上"}
        </p>
        <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
          {snap.quota.pending.length > 0
            ? `待接入 ${snap.quota.pending.length} 家：${snap.quota.pending
                .map((p) => p.label || p.provider)
                .join("、")}（接口已备、待安全通道，不显假数）`
            : "待接入：没有未接平台的记录。"}
        </p>
        <div className="mt-2 border-t border-[var(--border)] pt-2">
          <FreshLine iso={snap.costs.checkedAt} label="费用查账时间" />
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
            费用来源：{snap.costs.source || "未记录"}
          </p>
        </div>
      </section>
      <CostLiveCard snap={snap} />
      <CostOverview snap={snap} />
      <CostAlerts snap={snap} />
      <div className="flex gap-2" role="group" aria-label="费用时间窗切换">
        {winChip("today", "今日")}
        {winChip("week", "本周")}
        {winChip("month", "本月")}
      </div>
      <DailyTrend snap={snap} win={win} />
      <ModelCostList snap={snap} win={win} />
      <MemberCostList snap={snap} win={win} />
      <QuotaBoard snap={snap} onRefreshCosts={onRefreshCosts} refreshing={refreshing} />
      <ActivityHeatmap snap={snap} history={history} />
      <p className="px-1 text-[14px] leading-6 text-[var(--dim)]">
        预算红线：所有钱最多用 {spendCapPct}% · 输出价超过 ${priceCapOutputUsdPerM}
        /百万 token 的模型禁用。
      </p>
      <h3 className="px-1 pt-2 sec-title">平台明细</h3>
      <div className="grp grp-divide px-5">
        {PLATFORMS.map((p) => {
          const quotaLine = quotaSummaryLine(snap, p.name);
          const big =
            p.name === "Claude Code" && snap.costs.balanceUsd !== null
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
            <section key={p.name} aria-label={`${p.name} 费用额度`} className="py-4">
              <div className="flex items-start gap-3">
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
                  <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
                    {p.model} · {p.effort}
                  </p>
                  <p className="text-[13px] leading-5 text-[var(--dim)]">谁在用：{p.who}</p>
                </div>
                <div className="shrink-0 text-right">
                  <p className="text-[20px] font-bold leading-6 tabular-nums text-[var(--text)]">
                    {big}
                  </p>
                  <p className="text-[12px] leading-4 tabular-nums text-[var(--faint)]">
                    {p.costUpdated}
                  </p>
                </div>
              </div>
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
                  待接入自动刷新 · 点这里请小总核对
                </button>
              )}
            </section>
          );
        })}
      </div>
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
  const { priceCapOutputUsdPerM, spendCapPct, compliant, banned } = snap.budget;
  const ys666Usd = snap.costs.balanceUsd ?? snap.budget.ys666Usd;
  const capUsd = ys666Usd !== null ? (ys666Usd * spendCapPct) / 100 : null;
  return (
    <div>
      <CostsPanel snap={snap} history={history} onRefreshCosts={onRefreshCosts} refreshing={refreshing} />
      <h3 className="mt-7 px-1 sec-title">预算账本（同源）</h3>
      <div className="mt-2 grid grid-cols-2 gap-2.5 sm:grid-cols-3">
        <Plaque value={ys666Usd !== null ? `$${ys666Usd.toFixed(2)}` : "—"} label="ys666 余额" />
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

      {snap.ledger.length > 0 && (
        <>
          <h3 className="mt-7 px-1 sec-title">账本</h3>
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

      <div className="mt-7 grid gap-6 sm:grid-cols-2">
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

      {snap.roles.length > 0 && (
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
    </div>
  );
}

// 所有人全景（2026-12-14 串台修复）：不再用编队图谱的绝对定位卡片
// （87 人时卡片层层叠压、搜索与筛选被压住、连线穿过列表）。改成
// 简洁纵向列表：一行一人，搜索独立一行，筛选条吸顶在列表上方
// （不透明底，不与卡片重叠），分页加载，点人进他的对话。
type PeopleFilter = "all" | "running" | "idle" | "norecord";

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
    b.running ? "running" : b.count > 0 ? "idle" : "norecord";
  const counts: Record<PeopleFilter, number> = {
    all: bots.length,
    running: bots.filter((b) => bucket(b) === "running").length,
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
  const shown = list.slice(0, visible);
  const filters: { id: PeopleFilter; label: string }[] = [
    { id: "all", label: "全部" },
    { id: "running", label: "运行中" },
    { id: "idle", label: "没在跑" },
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
      <p className="px-1 pb-3 text-[15px] leading-6 text-[var(--dim)]">
        一共 {bots.length} 个人，{counts.running} 个正在干活。点一个人进他的对话。
      </p>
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
      <div className="grp grp-divide">
        {shown.map((b) => {
          const st = statusOf(b);
          const note = noteOf(b.name);
          return (
            <button
              key={b.name}
              type="button"
              aria-label={`打开${displayName(b.name)}的对话，${st.word}，${fnLabel(b.fn)}`}
              onClick={() => onBot(b.name)}
              className="flex min-h-[76px] w-full items-center gap-3 px-4 py-3 text-left hover:bg-[var(--surface-alt)]"
            >
              <Avatar
                name={b.name}
                running={b.running}
                chief={b.name === chief?.name}
                size={48}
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
            </button>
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
  { name: "index.json 总索引（机器读，全量 528 条）", path: "work/agents/index.json", zone: "三区入口" },
  { name: "build-index.py 索引生成器（重跑更新）", path: "work/agents/build-index.py", zone: "三区入口" },
  { name: "README.md 三区说明", path: "work/agents/README.md", zone: "三区入口" },
  { name: "BASIC-INFO.md", path: "work/agents/BASIC-INFO.md", zone: "三区入口" },
  { name: "COMMON-RULES.md 共同守则", path: "work/agents/shared/COMMON-RULES.md", zone: "共同工作区" },
  { name: "CURRENT.md 现行快照 v1.3.164 RC6", path: "work/agents/shared/CURRENT.md", zone: "共同工作区" },
  { name: "ARCH-LOG.md 架构日志（人读）", path: "work/agents/shared/ARCH-LOG.md", zone: "共同工作区" },
  { name: "arch-log.json 架构日志（机器读）", path: "work/agents/shared/arch-log.json", zone: "共同工作区" },
  { name: "产物区登记 INDEX.md", path: "work/agents/shared/artifacts/INDEX.md", zone: "共同工作区 · 产物" },
];

function CopyPathRow({ path, label }: { path: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      aria-label={`复制路径 ${path}`}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(path);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1600);
        } catch {
          setCopied(false);
        }
      }}
      className="flex min-h-[48px] w-full items-center gap-2 rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2 text-left hover:bg-[var(--hover)]"
    >
      <span className="min-w-0 flex-1">
        {label && (
          <span className="block text-[13px] font-medium leading-5 text-[var(--text)]">
            {label}
          </span>
        )}
        <span className="block break-all font-mono text-[12px] leading-5 text-[var(--dim)]">
          {path}
        </span>
      </span>
      <span
        className={`flex shrink-0 items-center gap-1 text-[13px] font-medium ${copied ? "text-[var(--green)]" : "text-[var(--dim)]"}`}
      >
        <Icon d={copied ? ICON.check : ICON.copy} size={15} />
        {copied ? "已复制" : "复制"}
      </span>
    </button>
  );
}

function ArchLogPanel() {
  const [filter, setFilter] = useState<string>("全部");
  const [query, setQuery] = useState("");
  const [openIdx, setOpenIdx] = useState<number | null>(0);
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
  const total = 528;
  return (
    <div className="space-y-7">
      {/* 现行版本卡 */}
      <section aria-label="现行版本" className="grp px-5 py-5">
        <p className="text-[13px] font-medium text-[var(--dim)]">
          现行版本 · 派活前先读这页对齐
        </p>
        <p className="mt-1 text-[28px] font-bold leading-9 tracking-tight text-[var(--text)]">
          v1.3.164 <span className="text-[20px] font-semibold">RC6</span>
        </p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          测试站现行版。旧架构和旧规矩不在现行文件里，往下翻日志归档。
        </p>
        <ol className="mt-4 space-y-2.5">
          {[
            ["1", "共同守则", "work/agents/shared/COMMON-RULES.md"],
            ["2", "现行快照", "work/agents/shared/CURRENT.md"],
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
      </section>

      {/* 总索引卡 */}
      <section aria-label="总索引" className="grp px-5 py-5">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <h3 className="text-[20px] font-bold leading-7 text-[var(--text)]">
            总索引
          </h3>
          <p className="text-[15px] text-[var(--dim)]">
            全量 <span className="font-semibold text-[var(--text)]">528</span>{" "}
            条 · 2026-12-14 19:42 生成
          </p>
        </div>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          取东西先查索引，不用各区翻目录。人读 INDEX.md，机器读
          index.json；文件有增减重跑 build-index.py 更新。日志标题还写着 519
          条，和实际 528 条对不上，已进待我定。
        </p>
        <div className="mt-2">
          <FreshLine iso="2026-12-14T11:42:00+00:00" label="索引生成时间" />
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
            label="总索引 · 机器读（全量 528 条）"
          />
          <CopyPathRow
            path="work/agents/build-index.py"
            label="索引生成器 · 重跑更新"
          />
        </div>
        <p className="mt-4 text-[13px] leading-5 text-[var(--dim)]">
          全量条目在 index.json 文件里，页面只显汇总和日志条目，不直接打开本地文件。查全量：复制上面的路径，在工作区 grep
          关键词。
        </p>
      </section>

      {/* 搜索 + 筛选 */}
      <section aria-label="日志时间线">
        <h3 className="sec-title px-1">日志</h3>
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
          日志更新到 2026-12-14。版本再更新时先改现行快照，旧内容移进这本日志。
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
}: {
  snap: Snapshot;
  now: number;
  decidedHidden: ReadonlySet<string>;
  onGoDecision: () => void;
  onGoTasks: () => void;
  onGoPanel: (panel: Panel) => void;
  onQuickAsk: (text: string) => void;
}) {
  const [open, setOpen] = useState(false);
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
        detail: "这件不自动派，你定了才动。点开去待我定选。",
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
      .filter((a) => a.includes("还没接上"))
      .map((a) => ({
        key: `infra-quota-${a}`,
        label: `额度还没接上：${a.replace(" 额度还没接上", "")}`,
        detail: "接口已备，登录态加密不提取明文，等安全通道；不显示假的 0。",
        run: () => onGoPanel("budget"),
      })),
    ...snap.opportunities.slice(0, 3).map((o, i) => ({
      key: `opp-${i}`,
      label: `机会：${cleanRecordText(o)}`,
      detail: "点开让总指挥展开说值不值得做。",
      run: () => onQuickAsk(`这个机会展开说说，值不值得做：${o}`),
    })),
  ];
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
      <button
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
      </button>
      {open && (
        <div className="obs-item space-y-2 border-t border-[var(--border)] pb-4 pt-3">
          {items.length === 0 ? (
            <p className="text-[15px] leading-6 text-[var(--dim)]">
              没有等你定的、没有卡住的、额度也没告警。
            </p>
          ) : (
            items.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-label={`${item.label}，点开处理`}
                onClick={item.run}
                className="block min-h-[56px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-left hover:bg-[var(--hover)]"
              >
                <span className="block text-[15px] font-semibold leading-6 text-[var(--text)]">
                  {item.label}
                </span>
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
            {options.map((o) => (
              <button
                key={o}
                type="button"
                aria-pressed={picked === o}
                aria-label={`选：${o}`}
                disabled={sending}
                onClick={() => setPicked(o)}
                className={`flex min-h-[52px] w-full items-center rounded-2xl px-4 py-2.5 text-left text-[15px] font-medium disabled:opacity-60 ${
                  picked === o
                    ? "bg-[var(--accent)] text-[var(--on-accent)]"
                    : "bg-[var(--surface-alt)] text-[var(--text)] hover:bg-[var(--hover)]"
                }`}
              >
                {o}
              </button>
            ))}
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
  const [picked, setPicked] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const chosen = justDecided[INDEX_DECISION_KEY] ?? "";
  if (!chosen && hidden.has(INDEX_DECISION_KEY)) return null;
  const options = ["让总指挥把日志标题改成 528 条", "先放着，下次重跑索引再说"];
  const send = async () => {
    if (!picked || sending || chosen) return;
    setSending(true);
    setError("");
    try {
      await decide({
        key: INDEX_DECISION_KEY,
        title: "索引条数提醒",
        option: picked,
        messageText: `索引条数提醒的决定：${picked}。`,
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
    <section aria-label="索引条数提醒" className="space-y-3">
      <h2 className="px-1 sec-title">有个小对不上</h2>
      <div className="grp px-5 py-4">
        <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
          日志标题写 519 条，总索引实际 528 条
        </p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          总索引 2026-12-14 19:42 生成，全量 528 条；架构日志那条标题还写着旧的
          519 条。你定改不改：
        </p>
        {chosen ? (
          <DecidedRow
            option={chosen}
            onUndo={() =>
              undo({
                key: INDEX_DECISION_KEY,
                title: "索引条数提醒",
                option: chosen,
                messageText: `索引条数提醒的决定作废：刚才点的「${chosen}」作废，我撤销了，等我重新定。`,
              })
            }
          />
        ) : (
          <>
            <div className="mt-3 space-y-2" role="group" aria-label="索引条数怎么处理">
              {options.map((o) => (
                <button
                  key={o}
                  type="button"
                  aria-pressed={picked === o}
                  aria-label={`选：${o}`}
                  disabled={sending}
                  onClick={() => setPicked(o)}
                  className={`flex min-h-[52px] w-full items-center rounded-2xl px-4 py-2.5 text-left text-[15px] font-medium disabled:opacity-60 ${
                    picked === o
                      ? "bg-[var(--accent)] text-[var(--on-accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--text)] hover:bg-[var(--hover)]"
                  }`}
                >
                  {o}
                </button>
              ))}
            </div>
            <button
              type="button"
              disabled={!picked || sending}
              aria-label="把索引提醒的决定发给总指挥"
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
    </section>
  );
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
        最强模型定架构。被滤掉的：输出价超过 $3.5/百万的模型、谷歌反重力；
        预算上限是所有钱最多用 60%，Claude Code 单日上限 $3。
      </p>
    </div>
  );
}

// 浏览器任务卡（browser-use 式一步一行）：事件源还没接上，明标不编步骤；
// 撞验证的两个选项可以直接发给总指挥。
function BrowserTaskCard({ snap, onAsk }: { snap: Snapshot; onAsk: (text: string) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <section aria-label="浏览器任务" className="rounded-[24px] bg-[var(--surface)] px-5 py-1">
      <button
        type="button"
        aria-expanded={open}
        aria-label={open ? "收起浏览器任务" : "展开浏览器任务"}
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-[56px] w-full items-center gap-2.5 py-2 text-left"
      >
        <span className="min-w-0 flex-1">
          <span className="block text-[16px] font-semibold leading-6 text-[var(--text)]">
            浏览器任务
          </span>
          <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
            {snap.browserEvents.length > 0
              ? `已收到 ${snap.browserEvents.length} 条真步骤事件`
              : "步骤事件源还没接上，不编步骤"}
          </span>
        </span>
        <span
          aria-hidden="true"
          className={`chevron shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}
        >
          <Icon d={ICON.chevDown} size={18} />
        </span>
      </button>
      {open && (
        <div className="obs-item space-y-2.5 border-t border-[var(--border)] pb-4 pt-3">
          {snap.browserEvents.length === 0 ? (
            <p className="text-[15px] leading-6 text-[var(--dim)]">
              浏览器任务的每一步（打开页面、填表、撞验证、等你接管）还没接到控制台，
              所以这里不显示假步骤。真跑的执行者每步落一条事件后，这里一步一行。
            </p>
          ) : (
            <ul className="space-y-1">
              {snap.browserEvents.slice(-12).map((e) => (
                <li key={e.id || `${e.ts}-${e.step}`} className="flex flex-wrap gap-x-2 text-[14px] leading-6 text-[var(--dim)]">
                  <span className="tabular-nums text-[var(--faint)]">{e.ts ? listTimeLabel(e.ts) : ""}</span>
                  <span className="min-w-0 flex-1 text-[var(--text)]">{e.step}</span>
                  <span>{e.state === "waiting_user" ? "等你接管" : e.state === "done" ? "完成" : e.state === "timeout" ? "超时" : e.state === "failed" ? "失败" : e.state === "running" ? "正在做" : e.state}</span>
                  {e.url && <span className="w-full break-all text-[13px]">{e.title ? `${e.title} · ` : ""}{e.url}</span>}
                </li>
              ))}
            </ul>
          )}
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
        </div>
      )}
    </section>
  );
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
  const [selected, setSelected] = useState<string>("");
  const { hidden: decidedHidden, cardHidden } = useDecisionsCtx();
  const byId = new Map<string, Task>(snap.tasks.map((t) => [t.id, t]));
  // 未做完的 + 它们直接依赖的已做完（汇合上下文），其余已做完不占屏。
  const unfinished = snap.tasks.filter((t) => t.status !== "DONE");
  const keep = new Set<string>(unfinished.map((t) => t.id));
  for (const t of unfinished)
    for (const d of t.dependsOn) if (byId.has(d)) keep.add(d);
  const nodes = snap.tasks.filter((t) => keep.has(t.id));
  const depthOf = (t: Task, seen: Set<string>): number => {
    const deps = t.dependsOn
      .map((d) => byId.get(d))
      .filter((d): d is Task => !!d && keep.has(d.id) && !seen.has(d.id));
    if (deps.length === 0) return 0;
    return (
      1 +
      Math.max(
        ...deps.map((d) => depthOf(d, new Set([...seen, t.id]))),
      )
    );
  };
  const layers = new Map<number, Task[]>();
  for (const t of nodes) {
    const d = depthOf(t, new Set());
    layers.set(d, [...(layers.get(d) ?? []), t]);
  }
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
      {layerIds.map((d) => (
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
              {t.owner ? displayName(t.owner) : "还没定负责人"} ·{" "}
              {statusWord}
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
  return (
    <div className="space-y-7">
      <section aria-label="现行说法" className="grp px-5 py-5">
        <p className="text-[13px] font-medium text-[var(--dim)]">现行说法</p>
        <p className="mt-1 text-[22px] font-bold leading-8 text-[var(--text)]">
          测试站 v1.3.164 RC6
        </p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          出处：现行快照 CURRENT.md。旧架构、旧规矩不在现行文件里，都在下面这条时间线里归档。
        </p>
        <div className="mt-4 space-y-2">
          <CopyPathRow path="work/agents/shared/CURRENT.md" label="现行快照 · 出处" />
          <CopyPathRow path="work/agents/shared/COMMON-RULES.md" label="共同守则 · 出处" />
        </div>
        <div className="mt-4">
          <FreshLine iso="2026-12-14T11:42:00+00:00" label="总索引生成时间（528 条）" />
        </div>
      </section>

      <IndexReminderCard />

      <section aria-label="记忆时间线">
        <h3 className="sec-title px-1">记忆时间线</h3>
        <p className="px-1 pt-1 text-[14px] leading-6 text-[var(--dim)]">
          每条新说法下面灰字是它替代的旧说法，旧的已作废、不再当现行用。
        </p>
        <div className="grp grp-divide mt-4">
          {ARCH_LOG_ENTRIES.map((e) => (
            <div key={`${e.date}-${e.title}`} className="px-5 py-4">
              <p className="flex flex-wrap items-center gap-2">
                <span className="text-[13px] tabular-nums text-[var(--dim)]">
                  {e.date}
                </span>
                <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-[12px] font-semibold text-[var(--dim)]">
                  {e.type}
                </span>
                <span className="text-[13px] text-[var(--faint)]">
                  负责人 {e.owner}
                </span>
              </p>
              <p className="mt-1.5 text-[16px] font-medium leading-6 text-[var(--text)]">
                {e.title}
              </p>
              <p className="mt-1 text-[14px] leading-6 text-[var(--faint)]">
                <span className="mr-1.5 rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-[12px] font-semibold">
                  已作废
                </span>
                旧说法：{e.replaces}
              </p>
            </div>
          ))}
        </div>
        <div className="mt-4 space-y-2">
          <CopyPathRow path="work/agents/shared/arch-log.json" label="时间线本体 · 机器读" />
          <CopyPathRow path="work/agents/shared/ARCH-LOG.md" label="时间线本体 · 人读" />
        </div>
        <p className="px-1 pt-4 text-[13px] leading-5 text-[var(--dim)]">
          这里只显架构日志里真实登记的 {ARCH_LOG_ENTRIES.length}{" "}
          条；其余长期记忆条目还没接到这一页，不在这里编。
        </p>
      </section>
    </div>
  );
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
  { id: "agent_dispatch_integrity", cn: "派活交接把关", line: "派活前核对交接包、回执和真实进度", health: "nofm" },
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
  { id: "live_change_verification", cn: "改动实测", line: "改完真跑一遍验", health: "nofm" },
  { id: "model_cost_routing_preflight", cn: "花钱预检", line: "派活前查钱和上限", health: "nofm" },
  { id: "motion-vocab", cn: "动效词汇（另一份）", line: "和动效词汇重名，建议留一份", health: "dup" },
  { id: "muse-active-learning", cn: "主动学习", line: "卡住时自己找办法", health: "ok" },
  { id: "product-review", cn: "产品评审", line: "当产品把应用审一遍", health: "ok" },
  { id: "second_chance", cn: "示例项目", line: "示例项目的长期管理", health: "nofm" },
  { id: "serial-novel-1m-v4", cn: "长篇小说", line: "百万字连载写作", health: "ok" },
  { id: "shadcn-layouts", cn: "布局排版", line: "把页面布局排对", health: "ok" },
];
const SKILL_STATE_KEY = "u05-skill-state";
function SkillsPanel({ onAsk }: { onAsk: (text: string) => void }) {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("全部");
  const [draft, setDraft] = useState("");
  const [draftErr, setDraftErr] = useState("");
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
          : "在用";
  const filters = ["全部", "在用", "久未用", "建议归档", "已钉住", "已归档"];
  const q = query.trim().toLowerCase();
  const shown = SKILLS.filter(
    (s) =>
      (filter === "全部" || lifeOf(s) === filter) &&
      (!q || `${s.cn} ${s.id} ${s.line}`.toLowerCase().includes(q)),
  );
  const toggleIn = (list: string[], id: string) =>
    list.includes(id) ? list.filter((x) => x !== id) : [...list, id];
  return (
    <div className="space-y-5">
      <SkillDiskSection />
      <p className="px-1 text-[15px] leading-6 text-[var(--dim)]">
        下面是技能目录对照表：一共 {SKILLS.length} 个技能。黄点是缺说明头（5
        个，机器读不到它的用途），红点是重名（1 组）。归档只是收起来，随时恢复，永不删除。
      </p>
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
          使用记录还没接到这一页，久未用的先判不出来，不乱标。
        </p>
      ) : shown.length === 0 ? (
        <p className="py-10 text-center text-[15px] text-[var(--dim)]">
          没有这样的技能，换个词看看。
        </p>
      ) : (
        <div className="grp grp-divide">
          {shown.map((s) => {
            const life = lifeOf(s);
            return (
              <div key={s.id} className="px-5 py-3.5">
                <p className="flex items-center gap-2">
                  <span
                    aria-hidden="true"
                    className="h-2.5 w-2.5 shrink-0 rounded-full"
                    style={{
                      background:
                        s.health === "dup"
                          ? "var(--red)"
                          : s.health === "nofm"
                            ? "#d97706"
                            : "var(--green)",
                    }}
                  />
                  <span className="min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
                    {s.cn}
                  </span>
                  <span className="shrink-0 rounded-full bg-[var(--surface-alt)] px-2.5 py-1 text-[12px] font-semibold text-[var(--dim)]">
                    {life}
                  </span>
                </p>
                <p className="mt-1 pl-[18px] text-[14px] leading-6 text-[var(--dim)]">
                  {s.line}
                  {s.health === "nofm" ? " · 缺说明头" : ""}
                  {s.health === "dup" ? " · 和另一份重名" : ""}
                </p>
                <div className="mt-2 flex gap-2 pl-[18px]">
                  <button
                    type="button"
                    aria-pressed={state.pinned.includes(s.id)}
                    aria-label={`${state.pinned.includes(s.id) ? "取消钉住" : "钉住"}技能 ${s.cn}`}
                    onClick={() =>
                      save({ ...state, pinned: toggleIn(state.pinned, s.id) })
                    }
                    className="flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]"
                  >
                    {state.pinned.includes(s.id) ? "取消钉住" : "钉住"}
                  </button>
                  <button
                    type="button"
                    aria-label={`${state.archived.includes(s.id) ? "恢复" : "归档"}技能 ${s.cn}`}
                    onClick={() =>
                      save({
                        ...state,
                        archived: toggleIn(state.archived, s.id),
                      })
                    }
                    className="flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]"
                  >
                    {state.archived.includes(s.id) ? "恢复" : "归档"}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}
      <section aria-label="新技能" className="grp px-5 py-5">
        <h3 className="text-[17px] font-semibold text-[var(--text)]">新技能</h3>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          一句话说清这个技能干什么，发给总指挥确认后存；也可以在上面「装一个新技能」直接写文件落盘。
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
          }}
          className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)]"
        >
          我点头了，发给总指挥存
        </button>
      </section>
    </div>
  );
}

// 评测榜（promptfoo 式）：按真实记录算每个模型的交活/汇报，样本少明标。
function EvalPanel({ snap, bots }: { snap: Snapshot; bots: Bot[] }) {
  const [open, setOpen] = useState(true);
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
  return (
    <div className="space-y-5">
      <section aria-label="模型评测榜" className="rounded-[24px] bg-[var(--surface)] px-5 py-1">
        <button
          type="button"
          aria-expanded={open}
          aria-label={open ? "收起评测榜" : "展开评测榜"}
          onClick={() => setOpen((v) => !v)}
          className="flex min-h-[56px] w-full items-center gap-2.5 py-2 text-left"
        >
          <span className="min-w-0 flex-1">
            <span className="block text-[17px] font-semibold leading-6 text-[var(--text)]">
              评测榜
            </span>
            <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
              按最近 {snap.messages.length} 条真实记录算，{rows.length} 个模型
            </span>
          </span>
          <span
            aria-hidden="true"
            className={`chevron shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}
          >
            <Icon d={ICON.chevDown} size={18} />
          </span>
        </button>
        {open && (
          <div className="obs-item border-t border-[var(--border)] pb-4 pt-3">
            {rows.length === 0 ? (
              <p className="text-[15px] leading-6 text-[var(--dim)]">
                记录里还没带模型名，榜单算不出来，不编。
              </p>
            ) : (
              <div className="space-y-2">
                {rows.map((r, i) => (
                  <div
                    key={r.model}
                    className="rounded-2xl bg-[var(--surface-alt)] px-4 py-3"
                  >
                    <p className="flex flex-wrap items-baseline gap-x-2">
                      <span className="text-[15px] font-bold tabular-nums text-[var(--dim)]">
                        {i + 1}
                      </span>
                      <span className="min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
                        {r.model}
                      </span>
                      {r.total < 5 && (
                        <span className="shrink-0 rounded-full bg-[var(--surface)] px-2.5 py-1 text-[12px] font-semibold text-[var(--dim)]">
                          样本少，仅供参考
                        </span>
                      )}
                    </p>
                    <p className="mt-1 text-[14px] leading-6 tabular-nums text-[var(--dim)]">
                      交活 {r.done} · 汇报 {r.report} · 记录共 {r.total} 条 ·{" "}
                      {r.people} 个人在用
                      {r.roster > 0 ? ` · 名单里 ${r.roster} 人` : ""}
                    </p>
                  </div>
                ))}
              </div>
            )}
            <p className="mt-3 text-[13px] leading-5 text-[var(--faint)]">
              这是记录量榜，不是质量分：交活和汇报多只说明用得多。样本少于 5
              条的标了仅供参考。
            </p>
          </div>
        )}
      </section>
      <FreshLine iso={snap.updated} label="记录数据时间" />
    </div>
  );
}


// ---------- 上下文水位 / 自动压缩 / 压缩审批 ----------
// 真水位只认 context-live.json 的 contextTokens（当前上下文）和
// usedPct（窗口占比）；cumulativeTokens 是累计用量，单独小字显示，
// 永不冒充水位。context-live 读不到就明标还没接上，不编数字、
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
}: {
  s: ContextSession;
  autoCompact: boolean;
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
  return (
    <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
      {pct >= 0 && (
        <span
          aria-hidden="true"
          className="h-2 w-24 shrink-0 overflow-hidden rounded-full bg-[var(--surface-alt)]"
        >
          <span
            className="bar-fill block h-full rounded-full"
            style={{
              width: `${pct}%`,
              background: s.overLine ? "var(--amber)" : "var(--accent)",
            }}
          />
        </span>
      )}
      <span
        className={`text-[13px] tabular-nums ${s.overLine ? "font-semibold text-[var(--amber)]" : "text-[var(--dim)]"}`}
      >
        {s.contextTokens < 0
          ? pct >= 0
            ? `当前上下文绝对值没读数 · 占 ${Math.round(pct * 10) / 10}%`
            : "当前上下文没读数，占比也算不出"
          : `上下文 ${fmtTokens(s.contextTokens)} token${
              s.windowTokens > 0
                ? ` / 窗口 ${fmtTokens(s.windowTokens)}`
                : ""
            } · ${
              pct >= 0
                ? `占 ${Math.round(pct * 10) / 10}%`
                : "窗口未知，占比算不出"
            }`}
        {actionText ? ` · ${actionText}` : ""}
        {s.unknownReason ? ` · 没读数原因：${s.unknownReason}` : ""}
        {s.contextEstimated ? " · 占比反推估算" : ""}
        {s.fallbackLowerBound > 0
          ? ` · 可见下限约 ${fmtTokens(s.fallbackLowerBound)} token（不作占比）`
          : ""}
      </span>
      {last &&
        s.action !== "compacted" &&
        (last.beforeTokens > 0 || last.afterTokens > 0) && (
          <span className="text-[12px] tabular-nums text-[var(--faint)]">
            上次压缩 {fmtTokens(last.beforeTokens)} →{" "}
            {fmtTokens(last.afterTokens)} token
            {last.at ? `（${clockText(last.at)}）` : ""}
          </span>
        )}
      {s.cumulativeTokens > 0 && (
        <span className="text-[12px] tabular-nums text-[var(--faint)]">
          累计用量 {fmtTokens(s.cumulativeTokens)} token
        </span>
      )}
      {s.action === "approval" && s.actionNote && (
        <span className="w-full text-[12px] leading-5 text-[var(--dim)]">
          {s.actionNote}
        </span>
      )}
    </span>
  );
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
          ? "已保存并同步到后端，统筹已收到，按这份策略盯水位。"
          : `已存控制台，后端还没同步（${r.syncError || "宿主文件写不了"}），先不算生效；统筹已收到消息去落盘。`,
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
    ? `上次保存还没同步到后端（${controlQ.data?.policySyncError || "宿主文件写不了"}），先不算生效，统筹已收到消息去落盘。`
    : controlQ.data?.policy
      ? "已同步到后端，统筹按这份策略盯水位；过线自动处置，需要你拍板的进待我定。"
      : hostPolicy
        ? "这是后端当前策略。改了点保存，写回后端并通知统筹。"
        : "默认自动开。水位数据还没接上，策略先定好；保存会写给后端并通知统筹，接上就按这份处置。";
  return (
    <section aria-label="自动压缩策略" className="grp px-5 py-4">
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
  const log = [...snap.contextLive.log].reverse().slice(0, 10);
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
    <section aria-label="最近压缩记录" className="grp px-5 py-4">
      <p className="text-[17px] font-semibold text-[var(--text)]">
        最近压缩记录
      </p>
      {log.length === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          还没有压缩记录。
          {snap.contextLive.generatedAt
            ? "后端处置后会在这里留痕：谁、何时、压前压后多少、自动还是批准。"
            : "水位数据还没接上，后端处置后会在这里留痕。"}
        </p>
      ) : (
        <ul className="grp-divide mt-1">
          {log.map((e, i) => (
            <li
              key={`${e.at}-${e.agent}-${i}`}
              className="py-2 text-[14px] leading-6 text-[var(--dim)]"
            >
              {e.agent ? (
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
              {e.result ? ` · ${e.result}` : ""}
            </li>
          ))}
        </ul>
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
            className="grp px-5 py-4"
          >
            <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
              压缩审批：{sessionAgentLabel(a.agent)}
              {a.title ? `「${a.title}」` : ""}
            </p>
            <p className="mt-1 text-[14px] leading-6 tabular-nums text-[var(--dim)]">
              当前上下文 {fmtTokens(a.contextTokens)} token
              {a.estAfterTokens > 0
                ? `，预计压后约 ${fmtTokens(a.estAfterTokens)} token${saved > 0 ? `（省 ${fmtTokens(saved)}）` : ""}`
                : "，压后多少后端没给预计"}
              。统筹也可以直接批，你点了立刻执行。
            </p>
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
                  ? "决定已同步到后端。"
                  : "决定已存控制台，后端还没同步，已通知统筹按这条执行。"}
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
                  onClick={() => void decide(a, "approve")}
                  className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
                >
                  {busy === `${a.id}-approve` ? "批准中…" : "批准压缩"}
                </button>
                <button
                  type="button"
                  aria-label={`先别压缩${sessionAgentLabel(a.agent)}的会话`}
                  disabled={!!busy}
                  onClick={() => void decide(a, "skip")}
                  className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50"
                >
                  {busy === `${a.id}-skip` ? "保存中…" : "先别做"}
                </button>
              </div>
            )}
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
  const [actor, setActor] = useState("我");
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
        note: "",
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
          {stuck.length > 0 ? `${stuck.length} 条卡住/失败` : "没有卡住的任务"}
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
          正常推进的活不出处置卡。卡住或失败的活会在这里出卡，统筹、频道负责人或你本人都能直接控制。
        </p>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {done && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{done}</p>}
      <div className="grp-divide mt-1">
        {stuck.map((t) => (
          <div key={t.id} id={`disposition-${t.id}`} className="py-3">
            <p className="text-[15px] font-semibold leading-6 text-[var(--text)]">{plainTaskTitle(t)}</p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              主人 {t.owner ? displayName(t.owner) : "没登记"} · {STATUS_LABEL[t.status]}
              {t.lastActivityAt ? ` · 最后动静 ${clockText(t.lastActivityAt)}` : " · 最后动静未知"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              原指令：{t.acceptance ? cleanRecordText(t.acceptance).slice(0, 160) : "数据源没给原指令，未知"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              卡住原因：{t.statusNote ? cleanRecordText(t.statusNote).slice(0, 200) : "数据源没给，未知，不编"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">{waitsOf(t)}</p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <button type="button" disabled={!!busy} onClick={() => void act(t, "resume")}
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
              <button type="button" disabled={!!busy} onClick={() => void act(t, "reassign")}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)] disabled:opacity-50">
                {busy === `${t.id}-reassign` ? "改派中…" : "改派"}
              </button>
              <button type="button" disabled={!!busy} onClick={() => void act(t, "cancel")}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--red)] disabled:opacity-50">
                {busy === `${t.id}-cancel` ? "取消中…" : "取消整支"}
              </button>
            </div>
          </div>
        ))}
      </div>
      {(logQ.data?.dispositions.length ?? 0) > 0 && (
        <details className="mt-2">
          <summary className="min-h-[48px] cursor-pointer text-[14px] font-medium text-[var(--dim)]">
            处置留痕（{logQ.data?.dispositions.length} 条）
          </summary>
          <div className="grp-divide">
            {(logQ.data?.dispositions ?? []).slice(0, 20).map((d) => {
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
        </details>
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
      setNotice(out.gated ? `闸门拦下：${out.gated}` : `已入队：${fromCn} → ${toCn}，等投递回执。`);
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
        成员发现、主动发问、回执都在这。免费/订阅优先；非免费要显式放行，单日 {discQ.data?.dailyLimit ?? 20} 条、单链 {discQ.data?.chainLimit ?? 5} 层上限，超限进待我定。
      </p>
      <details className="mt-1">
        <summary className="min-h-[48px] cursor-pointer text-[14px] font-medium text-[var(--dim)]">
          成员发现（{discQ.data?.members.length ?? 0} 人）
        </summary>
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
              <button type="button" onClick={() => setToCn(displayName(m.key))}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                发给他
              </button>
            </div>
          ))}
          {(discQ.data?.members.length ?? 0) === 0 && (
            <p className="py-2 text-[14px] text-[var(--dim)]">成员名单还没读到，未知，不编。</p>
          )}
        </div>
      </details>
      <div className="mt-2 flex flex-wrap gap-2">
        <select aria-label="发件队员" value={fromCn} onChange={(e) => setFromCn(e.target.value)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">谁发…</option>
          {names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <select aria-label="收件队员" value={toCn} onChange={(e) => setToCn(e.target.value)}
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
        {entries.slice(0, 20).map((e) => (
          <div key={e.id} className={`py-2.5 ${e.replyTo ? "pl-5" : ""}`}>
            <p className="text-[14px] leading-5 text-[var(--text)]">
              {e.replyTo ? "↳ " : ""}{e.from} → {e.to}：{cleanRecordText(e.text).slice(0, 160)}
            </p>
            <p className="mt-0.5 text-[13px] text-[var(--dim)]">
              {clockText(e.createdAt)} · 回执：{receiptOf(e)}
            </p>
            <div className="mt-1 flex flex-wrap gap-2">
              {!e.readAt && e.status !== "cancelled" && (
                <button type="button" aria-label={`标已读：${e.from}发给${e.to}`}
                  onClick={() => void api.markAgentMsgRead({ id: e.id }).then(() => queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] }))}
                  className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                  标已读
                </button>
              )}
              <button type="button" aria-label={`回复：${e.from}发给${e.to}`}
                onClick={() => { setFromCn(e.to); setToCn(e.from); setReplyTo(e.id); }}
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
            </div>
          </div>
        ))}
        {entries.length === 0 && (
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
  const [error, setError] = useState("");
  const gated = (queueQ.data?.entries ?? []).filter(
    (e) => e.status === "paused" && e.error.includes("待我定"),
  );
  if (gated.length === 0) return null;
  const op = async (id: string, kind: "resume" | "cancel") => {
    setError("");
    try {
      await api.queueOp({ id, op: kind });
      await queryClient.invalidateQueries({ queryKey: ["queue-board"] });
      await queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] });
    } catch (e) {
      setError(`没处理成：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  return (
    <section aria-label="互发超限待我定" className="grp mb-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">互发超限，等你放行</h3>
      {error && <p role="alert" className="mt-1 text-sm text-[var(--red)]">{error}</p>}
      <div className="grp-divide mt-1">
        {gated.map((e) => (
          <div key={e.id} className="py-3">
            <p className="text-[14px] leading-5 text-[var(--text)]">{e.from} → {e.to}：{cleanRecordText(e.text).slice(0, 160)}</p>
            <p className="mt-0.5 text-[13px] text-[var(--dim)]">{e.error}</p>
            <div className="mt-2 flex gap-2">
              <button type="button" onClick={() => void op(e.id, "resume")}
                className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)]">放行发送</button>
              <button type="button" onClick={() => void op(e.id, "cancel")}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--red)]">丢弃</button>
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

function EventsPanel() {
  const [cursor, setCursor] = useState<number>(() => {
    try { return Number(localStorage.getItem("u05-event-cursor") ?? 0) || 0; } catch { return 0; }
  });
  const [seen, setSeen] = useState<{ seq: number; kind: string; summary: string; source: string; createdAt: string }[]>([]);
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
  useEffect(() => { void pull(cursor); /* 首进带游标补齐 */ }, []); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <section aria-label="事件流" className="grp px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">事件流</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        服务端事件日志 + 序号游标：断线回来带游标补齐，不漏不重、不重复调用模型。宿主侧真事件源还没接，事件来自控制台自己的落盘动作（处置/互发/审批/记忆/文件/浏览器授权），每行标数据源与时刻；状态新鲜度以时刻为准，过期明标不装新鲜。
      </p>
      <p className="mt-1 text-[13px] text-[var(--dim)]">当前游标 {cursor}{gap ? " · 游标太旧补不齐，已全量重拉" : ""}</p>
      <button type="button" onClick={() => void pull(cursor)}
        className="mt-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">
        带游标补齐
      </button>
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      <div className="grp-divide mt-2">
        {[...seen].reverse().map((e) => (
          <p key={e.seq} className="py-2 text-[14px] leading-5 text-[var(--text)]">
            {cleanRecordText(e.summary)}
            <span className="block text-[13px] text-[var(--dim)]">
              {clockText(e.createdAt)} · 数据源 {e.source || "未知"} · 序号 {e.seq}
            </span>
          </p>
        ))}
        {seen.length === 0 && <p className="py-2 text-[14px] text-[var(--dim)]">还没有事件记录。</p>}
      </div>
    </section>
  );
}

function MemoryAuditPanel() {
  const queryClient = useQueryClient();
  const auditQ = useQuery({ queryKey: ["memory-audit"], queryFn: () => api.getMemoryAudit({}) });
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const counts = auditQ.data?.counts;
  const undo = async (id: string) => {
    setError(""); setNotice("");
    try {
      const out = await api.undoMemoryChange({ id });
      setNotice(`已撤销， 回滚指令${out.queueStatus === "queued" ? "已入队给小总" : out.queueStatus}。`);
      await queryClient.invalidateQueries({ queryKey: ["memory-audit"] });
    } catch (e) {
      setError(`撤销没成：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  return (
    <section aria-label="记忆变更审计" className="grp px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">记忆变更审计</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        谁改了记忆、改了什么、何时。存储不动现有记忆体系，这里只记审计；能撤的给撤销入口并真入队回滚，不能撤的明说。
      </p>
      <p className="mt-1 text-[14px] text-[var(--text)]">
        新记 {counts?.saved ?? 0} · 改了 {counts?.updated ?? 0} · 忘了 {counts?.forgotten ?? 0}
      </p>
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
      <div className="grp-divide mt-1">
        {(auditQ.data?.entries ?? []).map((e) => (
          <details key={e.id} className="py-1">
            <summary className="flex min-h-[48px] cursor-pointer flex-wrap items-center gap-2 text-[14px] text-[var(--text)]">
              <span>{e.who || "有人"} {e.action === "saved" ? "新记" : e.action === "updated" ? "改了" : "忘了"}一条记忆</span>
              <span className="text-[13px] text-[var(--dim)]">{clockText(e.createdAt)}{e.undone ? " · 已撤销" : ""}</span>
            </summary>
            <p className="pb-2 text-[14px] leading-5 text-[var(--dim)]">{cleanRecordText(e.detail)}</p>
            {!e.undone && (
              e.reversible ? (
                <button type="button" onClick={() => void undo(e.id)}
                  className="mb-2 min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">
                  撤销这条
                </button>
              ) : (
                <p className="pb-2 text-[13px] text-[var(--dim)]">这条不能撤：当时没留回滚依据。</p>
              )
            )}
          </details>
        ))}
        {(auditQ.data?.entries.length ?? 0) === 0 && (
          <p className="py-2 text-[14px] text-[var(--dim)]">还没有记忆变更记录，不编造。总指挥改记忆时回写审计后这里才有。</p>
        )}
      </div>
    </section>
  );
}

function ScreenshotAsk({ bots }: { bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [hasImage, setHasImage] = useState(false);
  const [redacted, setRedacted] = useState(false);
  const [toCn, setToCn] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const dragRef = useRef<{ x: number; y: number } | null>(null);
  const onFile = (file: File | undefined) => {
    if (!file) return;
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const scale = Math.min(1, 900 / img.width);
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext("2d")?.drawImage(img, 0, 0, canvas.width, canvas.height);
      URL.revokeObjectURL(url);
      setHasImage(true); setRedacted(false);
    };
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
    if (!canvas || !hasImage) { setError("先选一张图。"); return; }
    if (!redacted) { setError("发送前必须涂黑确认：敏感处涂黑，勾上确认再发。"); return; }
    if (!toCn || !note.trim()) { setError("选好队员，写一句话再发。"); return; }
    setError(""); setNotice("");
    try {
      const dataUrl = canvas.toDataURL("image/png");
      const out = await api.sendScreenshotAsk({
        id: `shot-${Date.now()}`,
        toCn, note: note.trim(),
        imageBase64: dataUrl.split(",")[1] ?? "",
        mimeType: "image/png", redacted,
      });
      setNotice(`已真投递入队给 ${toCn}（${out.entry.status === "queued" ? "排队等投递" : out.entry.status}），回执在队列和互发区看。`);
      setNote("");
    } catch (e) {
      setError(`没发出去：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  return (
    <section aria-label="截屏提问" className="grp mb-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">截屏提问</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        网页形态做不到真截当前页，明标：用上传图片圈选涂黑的等价入口。在图上拖动涂黑敏感处，确认后走现有消息队列真投递真回执。
      </p>
      <label className="mt-2 flex min-h-[48px] cursor-pointer items-center rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">
        选图片
        <input type="file" accept="image/png,image/jpeg" className="sr-only" aria-label="选要提问的图片"
          onChange={(e) => onFile(e.target.files?.[0])} />
      </label>
      <canvas ref={canvasRef} aria-label="涂黑画布：在图上拖动涂黑敏感处"
        className={`mt-2 w-full touch-none rounded-[16px] border border-[var(--border)] ${hasImage ? "" : "hidden"}`}
        onPointerDown={(e) => { dragRef.current = pos(e); }}
        onPointerMove={(e) => {
          const start = dragRef.current; const canvas = canvasRef.current;
          if (!start || !canvas) return;
          const cur = pos(e);
          const g = canvas.getContext("2d");
          if (g) { g.fillStyle = "#000"; g.fillRect(Math.min(start.x, cur.x), Math.min(start.y, cur.y), Math.abs(cur.x - start.x), Math.abs(cur.y - start.y)); }
        }}
        onPointerUp={() => { dragRef.current = null; }} />
      {hasImage && (
        <label className="mt-2 flex min-h-[48px] items-center gap-2 text-[14px] text-[var(--text)]">
          <input type="checkbox" checked={redacted} onChange={(e) => setRedacted(e.target.checked)} />
          涂黑确认：敏感处已涂黑，可以发
        </label>
      )}
      <div className="mt-2 flex flex-wrap gap-2">
        <select aria-label="截屏提问发给谁" value={toCn} onChange={(e) => setToCn(e.target.value)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">发给谁…</option>
          {bots.map((b) => <option key={b.name} value={displayName(b.name)}>{displayName(b.name)}</option>)}
        </select>
        <input aria-label="截屏提问一句话" value={note} onChange={(e) => setNote(e.target.value)}
          placeholder="一句话问什么" {...FIELDS.sendScreenshotAsk.note}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" onClick={() => void send()}
          className="min-h-[48px] rounded-full bg-[var(--accent)] px-5 text-[15px] font-medium text-[var(--on-accent)]">
          发送
        </button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
    </section>
  );
}

function RemotePanel() {
  const [device, setDevice] = useState("");
  const [out, setOut] = useState<{ code: string; status: string; note: string } | null>(null);
  const [error, setError] = useState("");
  const pair = async () => {
    setError("");
    try {
      setOut(await api.createPairingCode({ id: `pair-${Date.now()}`, device: device.trim() }));
    } catch (e) {
      setError(`配对码没生成：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  return (
    <section aria-label="远程直连" className="grp px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">远程直连</h3>
      <p className="mt-0.5 text-[14px] leading-5 text-[var(--dim)]">
        状态：待配对，未接。手机直连电脑/家里设备的加密通道还没通，不拿轮询冒充直连。所需条件：电脑或家里设备装配对端、扫码确认授权，之后才建 WebRTC 加密直连与增量同步；断线恢复靠事件流游标补齐。
      </p>
      <div className="mt-2 flex flex-wrap gap-2">
        <input aria-label="要配对的设备名" value={device} onChange={(e) => setDevice(e.target.value)}
          placeholder="设备名，如家里电脑" {...FIELDS.createPairingCode.device}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" onClick={() => void pair()}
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
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
    </section>
  );
}

function FileTransferSection({ bots }: { bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const listQ = useQuery({ queryKey: ["file-transfers"], queryFn: () => api.getFileTransfers({}) });
  const [fromCn, setFromCn] = useState("");
  const [toCn, setToCn] = useState("");
  const [path, setPath] = useState("");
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
        发送/接收/评审意见落盘留痕，文件定位可查。写操作与隔离规矩冲突处先评审明标：跨工作区真传输未放开，文件本体在共享工作区只读看，不擅自任意写。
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
  sse: "SSE 实时推送",
};
function PatrolCard({ snap, pushMode }: { snap: Snapshot; pushMode?: "live" | "fallback" | "off" }) {
  const patrol = snap.patrol;
  const sseLine = patrol.lines.find((l) => l.key === "sse");
  const bad = patrol.lines.filter((l) => !l.ok);
  return (
    <section aria-label="巡检状态" className="grp px-5 py-4">
      <p className="text-[17px] font-bold leading-6 text-[var(--text)]">巡检</p>
      {patrol.lines.length === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          巡检状态还没读到，不编造。SSE 推送{pushMode === "live" ? "正在推" : "没接上，20 秒轮询兜底"}。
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
            SSE 实时推送：
            {sseLine
              ? sseLine.ok
                ? `巡检判定正常${pushMode === "live" ? "，正在推" : pushMode === "off" ? "，自动更新关着" : "，页面还没连上，轮询兜底"}`
                : `巡检判定异常${sseLine.lastError ? `（${sseLine.lastError}）` : ""}，正在拉起，页面先轮询兜底`
              : "巡检里还没这条线，页面先轮询兜底"}
          </p>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {patrol.lines.map((l) => (
              <span
                key={l.key}
                className={`rounded-full px-2.5 py-1 text-[12px] font-medium ${l.ok ? "bg-[var(--surface-alt)] text-[var(--dim)]" : "bg-[var(--accent-soft)] text-[var(--red)]"}`}
              >
                {PATROL_LINE_CN[l.key] ?? l.key} {l.ok ? "正常" : "异常"}
              </span>
            ))}
          </div>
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
  const [showHistory, setShowHistory] = useState(false);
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
    "flex min-h-[48px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50";
  const entryRow = (e: QueueEntry) => (
    <li key={e.id} className="py-2.5">
      <p className="flex flex-wrap items-baseline gap-x-2 text-[14px] leading-6">
        <span className="shrink-0 font-semibold text-[var(--text)]">{e.from} → {e.to}</span>
        <span
          className={`shrink-0 rounded-full px-2 py-0.5 text-[12px] font-semibold ${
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
      <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{e.text}</p>
      {e.error && (e.status === "failed" || e.status === "dead") && (
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--red)]">{e.error}</p>
      )}
      <div className="mt-2 flex flex-wrap gap-2">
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
      </div>
    </li>
  );
  return (
    <section aria-label="消息队列" className="grp px-5 py-4">
      <p className="text-[17px] font-bold leading-6 text-[var(--text)]">消息队列</p>
      {queueQ.isPending ? (
        <p className="mt-1 text-[14px] text-[var(--dim)]">读取队列中…</p>
      ) : queueQ.isError ? (
        <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">
          队列读不到，条数先不报，不编造。
        </p>
      ) : (
        <>
          <p className="mt-1 flex flex-wrap gap-x-3 gap-y-0.5 text-[14px] leading-6 tabular-nums text-[var(--dim)]">
            <span>在跑 <b className="text-[var(--text)]">{data?.running ?? 0}</b></span>
            <span>排队中 <b className="text-[var(--text)]">{data?.queued ?? 0}</b></span>
            <span>发送中 <b className="text-[var(--text)]">{data?.sending ?? 0}</b></span>
            <span>已送到 <b className="text-[var(--text)]">{data?.delivered ?? 0}</b></span>
            <span>已暂停 <b className="text-[var(--text)]">{data?.paused ?? 0}</b></span>
            <span className={(data?.needsCheck ?? 0) > 0 ? "font-semibold text-[var(--red)]" : ""}>
              待核对 <b>{data?.needsCheck ?? 0}</b>
            </span>
            <span className={(data?.dead ?? 0) > 0 ? "font-semibold text-[var(--red)]" : ""}>
              死信 <b>{data?.dead ?? 0}</b>
            </span>
          </p>
          {notice && <p role="status" className="mt-1 text-[14px] font-medium text-[var(--text)]">{notice}</p>}
          {error && <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">{error}</p>}
          {needsCheck.length > 0 && (
            <div className="mt-2 border-t border-[var(--border)] pt-1">
              <p className="pt-1 text-[15px] font-semibold text-[var(--red)]">
                待核对（{needsCheck.length}）· 没确认送没送到，不自动重发，你确认
              </p>
              <ul className="grp-divide">{needsCheck.map(entryRow)}</ul>
            </div>
          )}
          {dead.length > 0 && (
            <div className="mt-2 border-t border-[var(--border)] pt-1">
              <p className="pt-1 text-[15px] font-semibold text-[var(--red)]">
                死信（{dead.length}）· 试满次数没送到，你重投、确认已送到或丢弃
              </p>
              <ul className="grp-divide">{dead.map(entryRow)}</ul>
            </div>
          )}
          {active.length === 0 && needsCheck.length === 0 && dead.length === 0 ? (
            <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
              现在队列是空的，没有在跑或排队的消息。
            </p>
          ) : (
            [...lanes.entries()].map(([to, list]) => {
              const bot = botByCn.get(to);
              return (
                <div key={to} className="mt-2 border-t border-[var(--border)] pt-2">
                  <p className="flex items-center gap-2">
                    {bot && <Avatar name={bot.name} running={bot.running} size={32} />}
                    <span className="text-[15px] font-semibold text-[var(--text)]">{to}</span>
                    <span className="text-[13px] tabular-nums text-[var(--dim)]">
                      {list.filter(isRunning).length} 在跑 · {list.filter((e) => e.status === "queued").length} 排队
                      {list.some((e) => e.status === "paused") ? ` · ${list.filter((e) => e.status === "paused").length} 暂停` : ""}
                    </span>
                  </p>
                  <ul className="grp-divide">{list.map(entryRow)}</ul>
                </div>
              );
            })
          )}
          {history.length > 0 && (
            <>
              <button
                type="button"
                aria-expanded={showHistory}
                aria-label={showHistory ? "收起队列历史" : `展开队列历史 ${history.length} 条`}
                onClick={() => setShowHistory((v) => !v)}
                className="flex min-h-[48px] w-full items-center justify-center text-[14px] font-medium text-[var(--accent)]"
              >
                {showHistory ? "收起历史" : `已投递/已取消历史 ${history.length} 条，展开看`}
              </button>
              {showHistory && <ul className="grp-divide border-t border-[var(--border)]">{history.slice(0, 30).map(entryRow)}</ul>}
            </>
          )}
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
  const { hidden: decidedHidden } = useDecisionsCtx();
  const [approverMode, setApproverMode] = useState<"me" | "lead">("me");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [answers, setAnswers] = useState<Record<string, Record<string, { selected: string[]; custom: string }>>>({});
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
      setError(`没批成：${e instanceof Error ? e.message : "服务异常"}。卡还在，没假装已批。`);
    },
  });
  const hookCards = approvalsQ.data?.cards ?? [];
  const hookKeys = new Set(hookCards.map((c) => `${c.agent}|${c.summary}`));
  const sessionCards = snap.sessionsLive.waitingForYou.filter(
    (w) =>
      !decidedHidden.has(`approval:${w.id}`) &&
      !hookKeys.has(`${w.agent}|${w.text}`),
  );
  const history = approvalsQ.data?.history ?? [];
  const kindWord = (k: string) =>
    k === "question" ? "提问" : k === "plan" ? "计划审批" : "权限审批";
  const primaryBtn =
    "flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50";
  const plainBtn =
    "flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50";
  const cardShell = (key: string, head: ReactNode, body: ReactNode) => (
    <li key={key} className="py-3">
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
        {c.summary && <p className="mt-1 text-[15px] leading-6 text-[var(--text)]">{c.summary}</p>}
        {c.toolName && (
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">申请工具：{c.toolName}</p>
        )}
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
                    className={`flex min-h-[48px] items-center rounded-full px-4 py-2 text-[14px] font-semibold ${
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
              onClick={() => decide.mutate({ cardId: c.id, kind: "allow", approver, message: "", answers: {}, partial: c.partial })}
              className={primaryBtn}>批准</button>
          )}
          {c.kind === "plan" && !c.partial && (
            <button type="button" aria-label="批准这个计划" disabled={decide.isPending}
              onClick={() => decide.mutate({ cardId: c.id, kind: "approve_plan", approver, message: "", answers: {}, partial: c.partial })}
              className={primaryBtn}>批准计划</button>
          )}
          {c.kind === "question" && !c.partial && (
            <button type="button" aria-label="提交答案" disabled={decide.isPending}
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
                decide.mutate({ cardId: c.id, kind: "answer", approver, message: "", answers: filled, partial: c.partial });
              }}
              className={primaryBtn}>提交答案</button>
          )}
          {c.kind === "plan" ? (
            <button type="button" aria-label="退回继续规划" disabled={decide.isPending}
              onClick={() => decide.mutate({ cardId: c.id, kind: "keep_planning", approver, message: reason, answers: {}, partial: c.partial })}
              className={plainBtn}>继续规划</button>
          ) : (
            <button type="button" aria-label={`拒绝${sessionAgentLabel(c.agent)}的申请`} disabled={decide.isPending}
              onClick={() => decide.mutate({ cardId: c.id, kind: "deny", approver, message: reason, answers: {}, partial: c.partial })}
              className={plainBtn}>拒绝</button>
          )}
        </div>
      </>,
    );
  };
  const total = hookCards.length + sessionCards.length;
  return (
    <section aria-label="审批与提问" className="grp px-5 py-4">
      <p className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-[17px] font-bold leading-6 text-[var(--text)]">
          {total > 0 ? `${total} 件等批准/回答` : "没有等批准的"}
        </span>
        <span className="text-[13px] text-[var(--dim)]">
          全局 hook {approvalsQ.data?.hookInstalled ? "已装" : "未确认装上"} · 归口 {leadCn}
        </span>
      </p>
      {leads.length > 0 && (
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          频道负责人：{leads.map((l) => `${l.room} ${l.leadCn}`).join(" · ")}
        </p>
      )}
      {(approvalsQ.data?.hookByAgent?.length ?? 0) > 0 && (
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          hook 逐家：
          {approvalsQ.data?.hookByAgent
            .map((h) => `${h.label} ${h.installed ? "已装" : h.note || "未装"}`)
            .join(" · ")}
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
              className={`flex min-h-[48px] flex-1 items-center justify-center rounded-full px-4 py-2 text-[14px] font-semibold ${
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
      {total === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          现在没有会话等你批准或回答。有人申请权限、提问或交计划，这里会出现卡，你或{leadCn}都能批；超时没人批就交回原客户端，不擅自放行。
        </p>
      ) : (
        <ul className="grp-divide mt-1 border-t border-[var(--border)]">
          {hookCards.map(renderHookCard)}
          {sessionCards.map((w, i) =>
            cardShell(
              w.id || `session-${i}`,
              <p className="flex flex-wrap items-baseline gap-x-2 text-[15px] leading-6">
                <span className="shrink-0 font-semibold text-[var(--text)]">{sessionAgentLabel(w.agent)}</span>
                <span className="shrink-0 rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-[12px] font-semibold text-[var(--dim)]">
                  {kindWord(w.kind)}
                </span>
                <span className="text-[13px] text-[var(--dim)]">归口：{leadCn}</span>
              </p>,
              <>
                {(w.title || w.text) && (
                  <p className="mt-1 text-[15px] leading-6 text-[var(--text)]">{w.text || w.title}</p>
                )}
                {w.plan && (
                  <div className="mt-1.5 max-h-56 overflow-auto rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5">
                    <MarkdownText text={w.plan} />
                  </div>
                )}
                {w.questions.map((q) => (
                  <p key={q.question} className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
                    {q.question}
                    {q.options.length > 0 ? `（${q.options.join(" / ")}）` : ""}
                  </p>
                ))}
                <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
                  {w.answerable
                    ? "这张是会话记录里看到的，hook 卡还没到；等 hook 卡出现就能在这里批，或跳回原会话答。"
                    : "这家在这里答不了，不拦截，回原客户端答。"}
                  {w.answerHow ? ` ${w.answerHow}` : ""}
                </p>
                {w.jumpCommand && (
                  <p className="mt-1 break-all rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-[13px] leading-5 text-[var(--text)]">
                    跳回原会话：{w.jumpCommand}
                    {w.cwd ? `（目录 ${w.cwd}）` : ""}
                  </p>
                )}
              </>,
            ),
          )}
        </ul>
      )}
      {history.length > 0 && (
        <div className="mt-2 border-t border-[var(--border)] pt-2">
          <p className="text-[14px] font-semibold text-[var(--text)]">最近批过的</p>
          <ul className="mt-1 space-y-1">
            {history.slice(0, 8).map((h) => (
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
  const [confirmDelete, setConfirmDelete] = useState("");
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
    <section aria-label={`${botCn}的例程`} className="grp px-5 py-4">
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
          还没有例程。建一条定时的活，到点自动派给{botCn}，不用总指挥一直盯；新建默认关，你开了才跑。
        </p>
      )}
      <ul className="grp-divide mt-1">
        {routines.map((r) => (
          <li key={r.id} className="py-3">
            <p className="flex flex-wrap items-baseline gap-x-2 text-[15px] leading-6">
              <span className="font-semibold text-[var(--text)]">{r.title}</span>
              <span className={`rounded-full px-2 py-0.5 text-[12px] font-semibold ${r.enabled ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"}`}>
                {r.enabled ? "开着" : "关着"}
              </span>
              {r.missed && (
                <span className="rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--red)]">
                  漏跑了，下次巡检补跑
                </span>
              )}
              <span className="text-[13px] tabular-nums text-[var(--dim)]">{scheduleWord(r)}（北京时间）</span>
            </p>
            <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{r.instruction}</p>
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
                disabled={toggle.isPending} onClick={() => toggle.mutate(r)} className={btn}>
                {r.enabled ? "暂停" : "启用"}
              </button>
              <button type="button" aria-label={`立即跑一次例程 ${r.title}`}
                disabled={runNow.isPending} onClick={() => runNow.mutate(r.id)} className={btn}>
                立即跑一次
              </button>
              <button type="button" aria-label={`编辑例程 ${r.title}`}
                onClick={() => startEdit(r)} className={btn}>编辑</button>
              {confirmDelete === r.id ? (
                <button type="button" aria-label={`确认删除例程 ${r.title}`}
                  disabled={del.isPending} onClick={() => del.mutate(r.id)}
                  className="flex min-h-[48px] items-center justify-center rounded-full bg-[var(--red)] px-4 py-2 text-[14px] font-semibold text-white disabled:opacity-50">
                  确认删除
                </button>
              ) : (
                <button type="button" aria-label={`删除例程 ${r.title}`}
                  onClick={() => setConfirmDelete(r.id)} className={btn}>删除</button>
              )}
            </div>
          </li>
        ))}
      </ul>
      {editing !== null ? (
        <div className="mt-2 border-t border-[var(--border)] pt-3">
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
                className={`flex min-h-[48px] flex-1 items-center justify-center rounded-full px-4 py-2 text-[14px] font-semibold ${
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
              placeholder="预算上限+单日封顶，如：单次最多 $1、单日封顶 $3，或只用免费模型" value={form.budget}
              onChange={(e) => setForm({ ...form, budget: e.target.value })} className={inputCls} />
            <select aria-label="例程结果去向" value={form.resultTarget}
              onChange={(e) => setForm({ ...form, resultTarget: e.target.value })} className={inputCls}>
              <option value="">结果去向：聊天流留标记</option>
              <option value="profile">结果去向：只进档案页</option>
            </select>
            <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">执行在聊天流留标记；结果去向失效（队员不在了）时派活会明标失败，不假装跑了。</p>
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
        </div>
      ) : (
        <button type="button" aria-label={`给${botCn}新建例程`} onClick={() => startEdit(null)}
          className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)]">
          新建例程
        </button>
      )}
    </section>
  );
}

// 队员档案页：真头像原样，状态/集群/等级分数勋章，职责与常驻指令
// 可编辑落盘，模型/思考/备用/线路/技能/记忆改了即改派活口径
// （服务端把档案写进派活指令；备用模型先登记不自动切）。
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
          ? "压缩指令已投递，等他回报压了多少。还没压完，不冒充已压缩。"
          : "压缩指令已入队等投递，还没压，不冒充已压缩。",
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
    <div className="space-y-3">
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
        <div className="mt-3 flex flex-wrap gap-2">
          <button type="button" aria-label={`给${cn}发消息`} onClick={() => onSingle(bot)}
            className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)]">
            发消息
          </button>
          <button type="button" aria-label={`派活给${cn}`} onClick={() => onSingle(bot)}
            className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)]">
            派活
          </button>
          <button type="button" aria-label={`看${cn}的任务`} onClick={onGoTasks}
            className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)]">
            看任务
          </button>
          <button type="button" aria-label="看工作区文件" onClick={onGoFiles}
            className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)]">
            文件
          </button>
        </div>
      </section>

      <section aria-label="上下文水位" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">上下文水位</p>
        {waterContext ? (
          <>
            <div className="mt-2">
              <ContextWaterLine s={waterContext} autoCompact={snap.contextLive.policy.autoCompact} />
            </div>
            <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
              同平台（{sessionAgentLabel(waterContext.agent)}）最近会话
              {waterContext.title ? `「${waterContext.title}」` : ""}的真实上下文，不是{cn}本人的精确值。自动压缩在「谁在干」顶部定策略，统筹负责处置。
            </p>
          </>
        ) : waterSession ? (
          <>
            <div className="mt-2">
              <WaterLine total={waterSession.tokens.total} />
            </div>
            <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
              上下文水位还没接上。同平台（{sessionAgentLabel(waterSession.agent)}）最近会话
              {waterSession.title ? `「${waterSession.title}」` : ""}只有累计用量，不是{cn}的当前上下文，占比算不出，不编百分比。
            </p>
          </>
        ) : (
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
            水位未知：同平台最近会话没读到数，不编造。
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
      </section>

      <section aria-label="档案配置" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">档案配置</p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          改了存好，之后派活就按这份档案交代（职责、模型、思考程度、线路、技能、记忆）。备用模型先登记，不自动切换。空着 = 用记录里的值。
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
                备用模型（先登记，不自动切）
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
      </section>

      <RoutinesSection botKey={bot.name} botCn={cn} />

      <section aria-label={`${cn}的任务与奖惩`} className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">任务与奖惩</p>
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
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">还没有亲授奖惩记录，基础分按真实交付算。</p>
        )}
        {myTasks.length > 0 && (
          <ul className="grp-divide mt-2 border-t border-[var(--border)]">
            {myTasks.slice(0, 12).map((t) => (
              <li key={t.id}>
                <button type="button" aria-label={`打开任务：${plainTaskTitle(t)}`}
                  onClick={() => onOpenTask(t)}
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
      </section>
    </div>
  );
}

// 文件只读浏览（共享工作区）：进文件夹、返回上级、点文件预览。
// 服务端 realpath 限定在工作区内，没有写/删/改名。
function FilesPanel() {
  const [dir, setDir] = useState("");
  const [openPath, setOpenPath] = useState("");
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
  const parent = dir.includes("/") ? dir.slice(0, dir.lastIndexOf("/")) : "";
  const sizeWord = (n: number) =>
    n >= 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`;
  const file = readQ.data;
  const binaryLike =
    !!file?.text && (file.text.includes("�") || /\.(png|jpe?g|gif|webp|pdf|zip|db|sqlite|mp4|mp3)$/i.test(openPath));
  return (
    <div className="space-y-3">
      <section aria-label="工作区文件" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">共享工作区文件（只读）</p>
        <p className="mt-0.5 break-all text-[13px] leading-5 text-[var(--dim)]">
          {dir ? `当前：${dir}` : "当前：工作区根目录"} · 只能看，不能改删
        </p>
        {dir && (
          <button type="button" aria-label="返回上级目录"
            onClick={() => { setDir(parent); setOpenPath(""); }}
            className="mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
            ← 返回上级
          </button>
        )}
        {listQ.isPending ? (
          <p className="mt-2 text-[14px] text-[var(--dim)]">读取中…</p>
        ) : listQ.data?.error ? (
          <p role="alert" className="mt-2 text-[14px] text-[var(--red)]">{listQ.data.error}</p>
        ) : entries.length === 0 ? (
          <p className="mt-2 text-[14px] text-[var(--dim)]">这个目录是空的。</p>
        ) : (
          <ul className="grp-divide mt-1">
            {entries.map((e) => (
              <li key={e.path}>
                <button
                  type="button"
                  aria-label={e.isDir ? `打开文件夹 ${e.name}` : `预览文件 ${e.name}`}
                  onClick={() => (e.isDir ? (setDir(e.path), setOpenPath("")) : setOpenPath(e.path))}
                  className="flex min-h-[52px] w-full items-center gap-3 py-2 text-left"
                >
                  <span className="shrink-0 text-[var(--dim)]">
                    <Icon d={e.isDir ? ICON.folder : ICON.list} size={20} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block break-all text-[15px] font-medium leading-6 text-[var(--text)]">{e.name}</span>
                    <span className="block text-[12px] tabular-nums text-[var(--dim)]">
                      {e.isDir ? "文件夹" : sizeWord(e.size)} · {listTimeLabel(new Date(e.mtimeMs).toISOString())}
                    </span>
                  </span>
                  <span className="shrink-0 text-[var(--faint)]"><Icon d={ICON.chevRight} size={16} /></span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
      {openPath && (
        <section aria-label="文件预览" className="grp px-5 py-4">
          <p className="break-all text-[16px] font-semibold leading-6 text-[var(--text)]">{openPath}</p>
          {readQ.isPending ? (
            <p className="mt-1 text-[14px] text-[var(--dim)]">读取中…</p>
          ) : file?.error ? (
            <p role="alert" className="mt-1 text-[14px] leading-6 text-[var(--red)]">{file.error}</p>
          ) : binaryLike ? (
            <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
              这是二进制文件（{sizeWord(file?.size ?? 0)}），只读预览不打开，免得满屏乱码。
            </p>
          ) : (
            <>
              <p className="mt-0.5 text-[13px] tabular-nums text-[var(--dim)]">
                {sizeWord(file?.size ?? 0)}{file?.truncated ? " · 太长，只显示前 60000 字" : ""}
              </p>
              <pre className="mt-2 max-h-[60dvh] overflow-auto whitespace-pre-wrap break-all rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[13px] leading-6 text-[var(--text)]">
                {file?.text ?? ""}
              </pre>
            </>
          )}
          <button type="button" aria-label="关闭文件预览" onClick={() => setOpenPath("")}
            className="mt-3 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
            关闭预览
          </button>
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
      detail = "跨站页面浏览器不让控制台直接操控（同源限制），操控没成，不假装成功。负责人真操控要走宿主浏览器事件源/外部打开。";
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
    setFrameKey((k) => k + 1);
  };
  const events = snap.browserEvents;
  const byTask = new Map<string, typeof events>();
  for (const e of events) {
    const list = byTask.get(e.taskId) ?? [];
    list.push(e);
    byTask.set(e.taskId, list);
  }
  const stateWord = (s: string) =>
    s === "running" ? "正在做" : s === "done" ? "完成" : s === "timeout" ? "超时" :
    s === "waiting_user" ? "等你接管" : s === "failed" ? "失败" : s || "未记录";
  return (
    <div className="space-y-3">
      <section aria-label="浏览器只看面" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">浏览器</p>
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          多标签、地址栏、当前页标题/URL/步骤/截图真上屏，能看能停。操控：我、Muse（小总）、负责人和负责人授权的人可直接操作（点按/输入/滚动/填表），谁操作留痕；未授权只能看。跨站页面受浏览器同源限制，控制台内嵌面操控不到时会明说失败，不假装成功，真操控走宿主浏览器事件源。有些站点不让内嵌，会白屏——点外部打开。
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <select aria-label="谁在操控浏览器" value={actor} onChange={(e) => setActor(e.target.value)}
            className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
            <option value="我">我（我）</option>
            <option value="小总">小总（Muse）</option>
            {bots.map((b) => <option key={b.name} value={displayName(b.name)}>{displayName(b.name)}</option>)}
          </select>
          <span className="text-[13px] text-[var(--dim)]">{canControl ? `${actor} 已授权可操控` : `${actor} 未授权，只能看不能操控`}</span>
        </div>
        <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label="浏览器操控">
          <button type="button" aria-label="向上滚动当前页" onClick={() => void control("向上滚动", (w) => w.scrollBy(0, -400))}
            className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">上滚</button>
          <button type="button" aria-label="向下滚动当前页" onClick={() => void control("向下滚动", (w) => w.scrollBy(0, 400))}
            className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">下滚</button>
          <button type="button" aria-label="点按当前页中心" onClick={() => void control("点按中心", (w) => { const el = w.document.elementFromPoint(w.innerWidth / 2, w.innerHeight / 2) as HTMLElement | null; if (!el) throw new Error("中心没元素"); el.click(); })}
            className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">点中心</button>
          <button type="button" aria-label="停止加载当前页" onClick={() => void control("停止加载", (w) => w.stop())}
            className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">停</button>
        </div>
        <div className="mt-2 flex gap-2">
          <input aria-label="往当前页输入文字" value={typeText} onChange={(e) => setTypeText(e.target.value)}
            placeholder="输入/填表文字" {...FIELDS.recordBrowserOp.detail}
            className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
          <button type="button" aria-label="把文字填进当前页焦点框"
            onClick={() => void control("输入填表", (w) => { const el = w.document.activeElement as HTMLInputElement | null; if (!el || !("value" in el)) throw new Error("当前页没有焦点输入框"); el.value = typeText; el.dispatchEvent(new Event("input", { bubbles: true })); })}
            className="min-h-[48px] shrink-0 rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)]">填入</button>
        </div>
        <details className="mt-2">
          <summary className="min-h-[48px] cursor-pointer text-[14px] font-medium text-[var(--dim)]">
            操控授权名单（我、小总恒可；已授权 {(ctrlQ.data?.authorized.length ?? 0)} 人）
          </summary>
          <div className="grp-divide">
            {(ctrlQ.data?.authorized ?? []).map((x) => (
              <div key={x.name} className="flex min-h-[48px] flex-wrap items-center gap-2 py-1">
                <span className="flex-1 text-[14px] text-[var(--text)]">{x.name}<span className="text-[13px] text-[var(--dim)]"> · {x.grantedBy} 授权</span></span>
                <button type="button" aria-label={`收回${x.name}的操控授权`}
                  onClick={() => void api.setBrowserAuth({ name: x.name, grantedBy: actor, grant: false }).then(() => queryClient.invalidateQueries({ queryKey: ["browser-control"] }))}
                  className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--red)]">收回</button>
              </div>
            ))}
          </div>
          <div className="mt-2 flex flex-wrap gap-2">
            <select aria-label="授权给谁操控" value={grantName} onChange={(e) => setGrantName(e.target.value)}
              className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
              <option value="">授权给…</option>
              {bots.map((b) => <option key={b.name} value={displayName(b.name)}>{displayName(b.name)}</option>)}
            </select>
            <button type="button" aria-label="确认授权操控"
              onClick={() => { if (!grantName) { setNotice("先选授权给谁。"); return; } void api.setBrowserAuth({ name: grantName, grantedBy: actor, grant: true }).then(() => queryClient.invalidateQueries({ queryKey: ["browser-control"] })); }}
              className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)]">授权</button>
          </div>
          {(ctrlQ.data?.ops.length ?? 0) > 0 && (
            <div className="grp-divide mt-2">
              {(ctrlQ.data?.ops ?? []).slice(0, 10).map((o) => (
                <p key={o.id} className="py-1.5 text-[13px] leading-5 text-[var(--dim)]">
                  {clockText(o.createdAt)} · {o.actor} {o.op} · {o.ok ? "成了" : "没成"}
                </p>
              ))}
            </div>
          )}
        </details>
        <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label="浏览器标签">
          {tabs.map((t, i) => (
            <span key={t.id} className="flex items-center gap-1">
              <button type="button" aria-pressed={t.id === activeId}
                aria-label={`切换到标签 ${i + 1}${t.url ? `：${t.url}` : ""}`}
                onClick={() => { setActiveId(t.id); setAddress(t.url); }}
                className={`flex min-h-[48px] max-w-[180px] items-center rounded-full px-4 py-2 text-[13px] font-semibold ${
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
                  className="grid h-12 w-10 place-items-center rounded-full bg-[var(--surface-alt)] text-[var(--dim)]">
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
            className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
            + 新标签
          </button>
        </div>
        <div className="mt-2 flex gap-2">
          <input type="url" inputMode="url" aria-label="浏览器地址栏" placeholder="填网址，比如 example.com"
            value={address} onChange={(e) => setAddress(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") go(); }}
            className="min-h-[52px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
          <button type="button" aria-label="打开这个网址" onClick={go}
            className="flex min-h-[52px] shrink-0 items-center rounded-full bg-[var(--accent)] px-5 py-2.5 text-[15px] font-semibold text-[var(--on-accent)]">
            打开
          </button>
        </div>
        {notice && <p role="alert" className="mt-2 text-[14px] text-[var(--red)]">{notice}</p>}
        {active?.url ? (
          <>
            <div className="mt-3 flex flex-wrap gap-2">
              <button type="button" aria-label="刷新当前页" onClick={() => setFrameKey((k) => k + 1)}
                className="flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
                刷新
              </button>
              <a href={active.url} target="_blank" rel="noreferrer" aria-label="在外部打开当前页"
                className="flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
                外部打开
              </a>
              <button type="button" aria-label="复制当前地址"
                onClick={() => {
                  void navigator.clipboard?.writeText(active.url)
                    .then(() => setNotice("地址复制好了。"))
                    .catch(() => setNotice("复制没成，长按地址栏手动复制。"));
                }}
                className="flex min-h-[48px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)]">
                复制地址
              </button>
            </div>
            <iframe
              ref={frameRef}
              key={`${active.id}-${frameKey}`}
              title={`浏览器只看：${active.url}`}
              src={active.url}
              sandbox="allow-scripts allow-same-origin allow-forms allow-popups"
              className="mt-3 h-[55dvh] w-full rounded-[24px] border border-[var(--border)] bg-white"
            />
            <p className="mt-1.5 text-[13px] leading-5 text-[var(--dim)]">
              白屏多半是站点不让内嵌，点外部打开看。页面里的点击输入不回传控制台。
            </p>
          </>
        ) : (
          <p className="mt-3 text-[14px] leading-6 text-[var(--dim)]">填个网址点打开，就能在这里看。</p>
        )}
      </section>
      <ScreenshotAsk bots={bots} />
      <section aria-label="浏览器任务事件" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">浏览器任务</p>
        {events.length === 0 ? (
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
            事件源还没接到：没有浏览器任务在往控制台报步骤，不编步骤。真跑浏览器任务的执行者每步落一条事件，这里一步一行，停了停在最后一步标时间。
          </p>
        ) : (
          [...byTask.entries()].map(([taskId, list]) => {
            const last = list[list.length - 1];
            return (
              <div key={taskId} className="mt-2 border-t border-[var(--border)] pt-2">
                <p className="flex flex-wrap items-baseline gap-x-2 text-[15px] leading-6">
                  <span className="font-semibold text-[var(--text)]">{last?.title || taskId}</span>
                  <span className={`rounded-full px-2 py-0.5 text-[12px] font-semibold ${
                    last?.state === "waiting_user"
                      ? "bg-[var(--accent-soft)] text-[var(--red)]"
                      : "bg-[var(--surface-alt)] text-[var(--dim)]"
                  }`}>
                    {stateWord(last?.state ?? "")}
                  </span>
                  {last?.ts && (
                    <span className="tabular-nums text-[12px] text-[var(--faint)]">
                      最后一步 {listTimeLabel(last.ts)}
                    </span>
                  )}
                </p>
                {last?.url && <p className="break-all text-[13px] leading-5 text-[var(--dim)]">{last.url}</p>}
                <ul className="mt-1 space-y-1">
                  {list.slice(-12).map((e) => (
                    <li key={e.id || `${e.ts}-${e.step}`} className="flex flex-wrap gap-x-2 text-[14px] leading-6 text-[var(--dim)]">
                      <span className="tabular-nums text-[var(--faint)]">{e.ts ? listTimeLabel(e.ts) : ""}</span>
                      <span className="min-w-0 flex-1 text-[var(--text)]">{e.step}</span>
                      <span>{stateWord(e.state)}</span>
                      {e.note && <span className="w-full text-[13px]">{e.note}</span>}
                      {e.screenshot && <span className="w-full break-all text-[13px]">截图：{e.screenshot}</span>}
                    </li>
                  ))}
                </ul>
              </div>
            );
          })
        )}
      </section>
    </div>
  );
}

// ACP 统一接入面：逐家入口实测（--version 探针），协议本身未通明标，
// 现行 argv 适配继续用，不推倒。反重力按我的规矩停用不测。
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
  { id: "antigravity", name: "谷歌反重力", note: "按你的规矩停用，不测不用" },
];
function AcpPanel({ snap }: { snap: Snapshot }) {
  const [prompt, setPrompt] = useState("");
  const [reply, setReply] = useState("");
  const [acpError, setAcpError] = useState("");
  const session = useMutation({
    mutationFn: (text: string) => api.acpSession({ prompt: text }),
    onSuccess: (r) => {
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
    onError: (e) => setAcpError(`没发成：${e instanceof Error ? e.message : "服务异常"}。`),
  });
  const probeQ = useQuery({
    queryKey: ["acp-probe"],
    queryFn: () => api.acpProbe({}),
    staleTime: 60000,
  });
  const probed = new Map<string, ApiResponse<typeof api, "acpProbe">["providers"][number]>((probeQ.data?.providers ?? []).map((p) => [p.id, p]));
  const sessionsByAgent = new Map<string, number>(snap.sessionsLive.byAgent.map((b) => [b.agent, b.count]));
  return (
    <div className="space-y-3">
      <section aria-label="ACP 接入状态" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">ACP 统一接入</p>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          OpenCode 已接真 ACP 会话（免费模型，权限卡进待我定同一套；示例壳未接真进程，发送只回明标）；其余各家下面是入口实测，现行 argv 适配继续用，协议逐家接通再切。
        </p>
        <p className="mt-1 text-[13px] tabular-nums text-[var(--dim)]">
          {probeQ.isPending
            ? "正在逐家实测入口…"
            : probeQ.isError
              ? "入口实测没跑成，下面只标已知口径，不编造。"
              : `实测于 ${probeQ.data?.probedAt ? listTimeLabel(probeQ.data.probedAt) : "刚刚"}`}
        </p>
        <label className="mt-3 block text-[13px] text-[var(--dim)]">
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
        <button type="button" aria-label="重新实测各家入口" disabled={probeQ.isFetching}
          onClick={() => void probeQ.refetch()}
          className="mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50">
          重新实测
        </button>
      </section>
      <section aria-label="各家入口" className="grp grp-divide">
        {ACP_PROVIDERS.map((p) => {
          const probe = probed.get(p.id);
          const sessions = sessionsByAgent.get(p.id);
          return (
            <div key={p.id} className="px-5 py-3.5">
              <p className="flex flex-wrap items-baseline gap-x-2">
                <span className="min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">{p.name}</span>
                <span className={`shrink-0 rounded-full px-2.5 py-1 text-[12px] font-semibold ${
                  p.id === "antigravity"
                    ? "bg-[var(--surface-alt)] text-[var(--dim)]"
                    : probe?.found
                      ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                      : "bg-[var(--surface-alt)] text-[var(--dim)]"
                }`}>
                  {p.id === "antigravity"
                    ? "已停用"
                    : probe
                      ? probe.found
                        ? "入口在"
                        : "入口没找到"
                      : "无本地入口/未测"}
                </span>
              </p>
              <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
                {p.id === "opencode" ? "ACP 真会话已通 · 免费模型" : `ACP 未通 · ${p.note}`}
                {probe?.found && probe.version ? ` · ${probe.version}` : ""}
                {sessions ? ` · 会话 ${sessions} 个` : ""}
              </p>
            </div>
          );
        })}
      </section>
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
    <section aria-label="技能落盘" className="grp px-5 py-4">
      <p className="text-[17px] font-semibold text-[var(--text)]">技能落盘（文件为准）</p>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        下面是技能目录里真实在的技能：启用 = 文件在，停用 = 文件改名收起，卸下 = 移到回收区不真删。装新的直接写文件，覆盖先备份可回滚。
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
              <div className="mt-2 flex flex-wrap gap-2">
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
            </li>
          ))}
        </ul>
      )}
      <div className="mt-2 border-t border-[var(--border)] pt-3">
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
                setError("正文太短，至少 20 字，不落盘空技能。");
                return;
              }
              op.mutate({ op: "install", slug: form.slug.trim(), name: form.name, description: form.description, body: form.body });
            }}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50">
            装上（写文件）
          </button>
        </div>
      </div>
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
function CostLedgerSection({ snap }: { snap: Snapshot }) {
  const queryClient = useQueryClient();
  const [openWho, setOpenWho] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [form, setForm] = useState({ who: "", model: "", channel: "metered" as "subscription" | "free" | "metered" | "preset", costUsd: "", taskId: "", note: "" });
  const live = snap.costLive;
  const record = useMutation({
    mutationFn: (args: Parameters<typeof api.recordCost>[0]) => api.recordCost(args),
    onSuccess: () => {
      setError("");
      setNotice("记上了，账本已追加一行，汇总随之更新。");
      queryClient.invalidateQueries({ queryKey: ["live"] });
    },
    onError: (e) => {
      setNotice("");
      setError(`没记上：${e instanceof Error ? e.message : "服务异常"}。`);
    },
  });
  const inputCls =
    "mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]";
  const rowsOf = (who: string) => live.rows.filter((r) => (who === "unknown" ? !r.who : r.who === who));
  const detail = (who: string) => (
    <ul className="mt-1 space-y-1 border-t border-[var(--border)] pt-2">
      {rowsOf(who).slice(-20).reverse().map((r, i) => (
        <li key={`${r.ts}-${i}`} className="flex flex-wrap gap-x-2 text-[13px] leading-5 text-[var(--dim)]">
          <span className="tabular-nums">{r.ts ? listTimeLabel(r.ts) : "时刻未记录"}</span>
          <span className="min-w-0 flex-1">
            {r.model || "模型未记录"} · {r.channel || "渠道未记录"}
            {r.taskId ? ` · 任务 ${r.taskId}` : ""}
            {r.note ? ` · ${r.note}` : ""}
          </span>
          <span className="tabular-nums font-medium text-[var(--text)]">${r.usd.toFixed(2)}</span>
        </li>
      ))}
      <li className="text-[13px] tabular-nums text-[var(--dim)]">
        逐条加总 ${rowsOf(who).reduce((s, r) => s + r.usd, 0).toFixed(2)}，与汇总一致。
      </li>
    </ul>
  );
  const aa = live.amountAccount;
  return (
    <div className="mt-3 border-t border-[var(--border)] pt-3">
      {aa && aa.channels.length > 0 && (
        <div className="mb-3">
          <p className="text-[15px] font-semibold text-[var(--text)]">金额口径（摊销估算）</p>
          <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
            {aa.estimateNote || "订阅按月费摊销、按量按实价、免费记 0；估算不是账单实付，待填不编。"}
          </p>
          <ul className="grp-divide mt-1">
            {aa.channels.map((c) => (
              <li key={c.label} className="flex flex-wrap items-baseline gap-x-2 py-2 text-[14px] leading-6">
                <span className="min-w-0 flex-1 text-[var(--text)]">{c.label}</span>
                <span className="tabular-nums font-medium text-[var(--text)]">
                  {c.amount === null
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
      <p className="text-[15px] font-semibold text-[var(--text)]">真账逐条与记账</p>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        账本在 work/cost-ledger.jsonl，每行一笔真账（时间/队员/模型/渠道/金额/任务）。今后队列和适配器每次调用都 append 一行；订阅和免费记额度消耗，不硬折成钱；分不清归属进 unknown，不摊派。记错了记一笔负数冲正，不改历史。
      </p>
      {live.rows.length > 0 ? (
        <div className="mt-2 space-y-1">
          {[...live.byPerson.map((p) => p.name), ...(live.unknownUsd !== 0 ? ["unknown"] : [])].map((who) => (
            <div key={who}>
              <button type="button" aria-expanded={openWho === who}
                aria-label={`${openWho === who ? "收起" : "展开"}${who === "unknown" ? "归属不明" : who}的逐条账`}
                onClick={() => setOpenWho(openWho === who ? "" : who)}
                className="flex min-h-[48px] w-full items-center gap-2 text-left text-[14px] font-medium text-[var(--accent)]">
                {who === "unknown" ? `归属不明 $${live.unknownUsd.toFixed(2)}` : `${who} 逐条`}
                <span aria-hidden="true" className={`chevron ${openWho === who ? "open" : ""}`}>▾</span>
              </button>
              {openWho === who && detail(who)}
            </div>
          ))}
        </div>
      ) : (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          还没有真账行。记第一笔后，这里按人列金额、点开逐条。
        </p>
      )}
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
        <button type="button" aria-label="记一笔真账" disabled={record.isPending}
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
    </div>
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
  const [voiceNote, setVoiceNote] = useState(false);
  return (
    <div className="sticky bottom-3 z-10 mt-6">
      {voiceNote && (
        <p role="status" className="pb-2 text-center text-sm text-[var(--dim)]">
          语音还没接通，打字搜。
        </p>
      )}
      <div className="flex min-h-[60px] items-center gap-2 rounded-full border border-[var(--border)] bg-[var(--surface)] py-1.5 pl-5 pr-2 shadow-[0_10px_36px_-10px_rgba(0,0,0,0.22)]">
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
        ) : (
          <button
            type="button"
            aria-label="语音搜索"
            onClick={() => setVoiceNote(true)}
            className="grid h-11 w-11 shrink-0 place-items-center rounded-full text-[var(--text)] hover:bg-[var(--surface-alt)]"
          >
            <Icon d={ICON.mic} size={22} />
          </button>
        )}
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
  // 分组卡：点开在下方展开组内原入口（更多页首屏只留 9 张卡）。
  children?: MoreItem[];
};

// 更多：回到两列卡片，名称+一行小字在上、单色图标在下，去搜索框（v4）。
function MorePage({
  items,
  query,
  setQuery,
}: {
  items: MoreItem[];
  query: string;
  setQuery: (v: string) => void;
}) {
  void query;
  void setQuery;
  const [openGroup, setOpenGroup] = useState("");
  const card = (item: MoreItem, i: number) => (
        <button
          key={item.label}
          type="button"
          aria-label={item.children ? `${openGroup === item.label ? "收起" : "点开看"}${item.label}` : `打开${item.label}`}
          aria-expanded={item.children ? openGroup === item.label : undefined}
          onClick={() =>
            item.children
              ? setOpenGroup((cur) => (cur === item.label ? "" : item.label))
              : item.run()
          }
          style={{ "--lc-i": i } as React.CSSProperties}
          className="more-card"
        >
          <span className="more-card-text">
            <span className="more-card-label">{item.label}</span>
            {item.meta && <span className="more-card-meta">{item.meta}</span>}
          </span>
          <span aria-hidden="true" className="more-card-ico">
            <Icon d={item.icon} size={28} />
          </span>
        </button>
  );
  const open = items.find((it) => it.label === openGroup && it.children);
  return (
    <div>
      <div className="more-grid">{items.map(card)}</div>
      {open?.children && (
        <section aria-label={`${open.label}分组`} className="obs-panel">
          <p className="mb-2 px-1 text-[15px] font-semibold text-[var(--text)]">{open.label}</p>
          <div className="more-grid">{open.children.map(card)}</div>
        </section>
      )}
    </div>
  );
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
      type="button"
      aria-label={r.label}
      onClick={r.run}
      style={{ minHeight: 62 }}
      className="flex w-full items-center gap-4 px-5 py-3 text-left hover:bg-[var(--surface-alt)]"
    >
      <span className="shrink-0 text-[var(--text)]">
        <Icon d={r.icon} size={24} />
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
        <span className="shrink-0 text-[15px] tabular-nums text-[var(--dim)]">
          {r.meta}
        </span>
      )}
      <span className="shrink-0 text-[var(--faint)]">
        <Icon d={ICON.chevRight} size={18} />
      </span>
    </button>
  );
  return (
    <div className="space-y-7">
      {(!q || "账户 我".includes(q)) && (
        <div className="grp grp-divide">
          <div className="flex min-h-[62px] items-center gap-4 px-5 py-3">
            <Avatar name={chiefKey} chief size={34} />
            <span className="flex-1 text-[17px] text-[var(--text)]">账户</span>
            <span className="text-[15px] text-[var(--dim)]">我</span>
            <span className="shrink-0 text-[var(--faint)]">
              <Icon d={ICON.chevRight} size={18} />
            </span>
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
  const { displayName } = usePrefsCtx();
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
                  onClick={() => setOpen(expanded ? "" : line.id)}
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
                    ▾
                  </span>
                </button>
                {expanded && (
                  <div className="obs-panel space-y-2 pb-4 pl-[70px] pr-1">
                    <p className="text-[15px] leading-6 text-[var(--dim)]">
                      {line.desc}。
                      {repo
                        ? `${repo.name}（${repo.pathLabel}）：${gitShort(repo)}。`
                        : line.gitNote || "还没登记 git 仓。"}
                    </p>
                    {repo?.isRepo && repo.lastCommit && (
                      <p className="text-[14px] leading-6 text-[var(--dim)]">
                        最近一次提交：{repo.lastCommit}
                      </p>
                    )}
                    {repo && repo.worktrees.length > 0 && (
                      <p className="text-[14px] leading-6 text-[var(--dim)]">
                        工作区 {repo.worktrees.length} 个：
                        {repo.worktrees
                          .map((w) => w.branch || w.pathLabel)
                          .join("、")}
                      </p>
                    )}
                    <div className="flex flex-wrap gap-2 pt-1">
                      <button
                        type="button"
                        onClick={onTasks}
                        className="flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-5 py-2.5 text-[15px] font-medium text-[var(--on-accent)]"
                      >
                        看这条线的任务
                      </button>
                      <button
                        type="button"
                        onClick={() => onComposeLine(line.name)}
                        className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-5 py-2.5 text-[15px] font-medium text-[var(--text)]"
                      >
                        跟总指挥说这个站点
                      </button>
                    </div>
                  </div>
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
  const queryClient = useQueryClient();
  const [auto, setAuto] = useState(true);
  const [notice, setNotice] = useState("");
  const [view, setView] = useState<View>(() =>
    typeof window !== "undefined" &&
    window.matchMedia("(max-width: 767px)").matches
      ? { kind: "chat" }
      : { kind: "tasks" },
  );
  const [mobileOpen, setMobileOpen] = useState(true);
  // Side big-type menu （照截图） + the three reference pages' local state.
  const [menuOpen, setMenuOpen] = useState(false);
  const [moreQuery, setMoreQuery] = useState("");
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
  const onMainScroll = () => {
    const el = scrollRef.current;
    if (!el) return;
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
  const viewKey =
    view.kind === "panel"
      ? `panel:${view.panel}`
      : view.kind === "task"
        ? `task:${view.id}`
        : view.kind === "bot"
          ? `bot:${view.name}`
          : view.kind === "profile"
            ? `profile:${view.name}`
          : view.kind === "room"
            ? `room:${view.room.id}`
            : view.kind;
  useEffect(() => {
    if (["chat", "room", "bot", "group"].includes(view.kind)) return;
    scrollRef.current?.scrollTo({ top: 0 });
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
  // 30 秒一轮与搜查器自身节奏相当，读不到时 api 层回示例并明标。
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
    setView({ kind: "bot", name });
    // Search text is per-view; a send draft survives switching views.
    setSearchText("");
    setComposerError("");
    setMobileOpen(true);
  };
  const openView = (v: View) => {
    setView(v);
    setSearchText("");
    setComposerError("");
    setKindFilter("");
    setMobileOpen(true);
  };
  const openChiefInbox = () => {
    if (!chief) return;
    setView({ kind: "bot", name: chief.name });
    setBotTabRequest({ tab: "inbox", nonce: Date.now() });
    setMobileOpen(true);
  };
  const openRoom = (room: RoomRef) => {
    setView({ kind: "room", room });
    setSearchText("");
    setComposerError("");
    setMobileOpen(true);
  };
  // Single chat with anyone; the chief's single chat is his own
  // full-screen conversation, same as everyone else's.
  const openSingle = (bot: Bot) => {
    if (chief && bot.name === chief.name) openChiefInbox();
    else openRoom(singleRoomRef(bot, displayName));
  };
  const openProfile = (bot: Bot) => openView({ kind: "profile", name: bot.name });
  const openProfileByName = (name: string) => openView({ kind: "profile", name });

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
                    : { honors: "奖惩榜", vision: "愿景导图", platforms: "平台", disputes: "验收与争议", replay: "以前的情况", budget: "费用", templates: "任务模板", daily: "日报", search: "历史搜索", feishu: "飞书提问", archlog: "日志与索引", memory: "记忆时间线", skills: "技能库", eval: "评测榜", browser: "浏览器", acp: "ACP 接入", files: "文件", events: "事件流", memaudit: "记忆审计", remote: "远程直连" }[view.panel];
  const headerSub =
    view.kind === "more"
      ? "细分功能都在这里"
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
              budget: snap?.costs.balanceUsd != null ? `ys666 还剩 $${snap.costs.balanceUsd.toFixed(2)} · 每模型费用明细` : "每模型费用明细",
              templates: "填参预览后填入草稿，不直接发",
              daily: "按真实数据生成，结论先行",
              search: "跨聊天任务想法，点跳回原处",
              feishu: "未绑定 · 绑定步骤和测试草稿",
              archlog: "现行 v1.3.164 RC6 · 总索引 528 条",
              memory: "新说法在上，旧说法已作废",
              skills: "落盘真状态 · 装卸启停可回滚",
              eval: "按真实记录算，样本少明标",
              browser: "只看面 · 任务步骤真事件",
              acp: "逐家入口实测 · 协议未通明标",
              files: "共享工作区只读浏览 · 互发评审",
              events: "游标补齐 · 每行标数据源与时刻",
              memaudit: "谁改了记忆 · 可查可撤",
              remote: "待配对未接 · 不冒充直连",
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
    { id: "daily", label: "日报", icon: ICON.daily2, meta: "真实数据生成" },
    { id: "search", label: "历史搜索", icon: ICON.hsearch, meta: "跳回原处" },
    { id: "feishu", label: "飞书提问", icon: ICON.feishu2, meta: "未绑定" },
    { id: "archlog", label: "日志", icon: ICON.list, meta: "总索引 528 条" },
    { id: "memory", label: "记忆时间线", icon: ICON.clock, meta: "新说法替代旧说法" },
    { id: "skills", label: "技能库", icon: ICON.star, meta: "25 个 · 5 缺说明头" },
    { id: "eval", label: "评测榜", icon: ICON.chart, meta: "按真实记录算" },
    { id: "browser", label: "浏览器", icon: ICON.site, meta: "只看 · 任务事件" },
    { id: "acp", label: "ACP 接入", icon: ICON.platform, meta: "逐家入口实测" },
    { id: "files", label: "文件", icon: ICON.folder, meta: "工作区只读 · 互发评审" },
    { id: "events", label: "事件流", icon: ICON.list, meta: "游标补齐不漏不重" },
    { id: "memaudit", label: "记忆审计", icon: ICON.clock, meta: "谁改了记忆可查可撤" },
    { id: "remote", label: "远程直连", icon: ICON.site, meta: "待配对未接明标" },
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
              {source === "workspace" ? "看的是最新情况" : "看的是存下来的情况"}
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
        className={`${mobileOpen ? "flex" : "hidden"} relative min-h-0 min-w-0 flex-1 flex-col md:flex ${chatSurface ? "bg-[var(--chat-bg)]" : "bg-[var(--bg)]"}`}
      >
        <header className={`relative z-20 shrink-0 bg-[var(--bg)] ${view.kind === "room" ? "hidden" : ""} ${["chat", "decision", "tasks", "agents", "more"].includes(view.kind) ? "max-md:hidden" : ""}`}>
          {/* Reference top bar: circular floating button left (menu on
              main pages, back on sub pages), centred title, circular
              action right. Desktop keeps title left + text actions. */}
          <div className="mx-auto flex w-full max-w-[768px] items-center justify-between gap-2.5 px-4 pb-1 pt-2 md:justify-start md:px-5 md:py-2.5">
            {["chat", "decision", "tasks", "agents", "more", "settings", "sites"].includes(view.kind) ? (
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
                aria-label={
                  view.kind === "task"
                    ? "回到任务"
                    : view.kind === "panel" || view.kind === "group" || view.kind === "fleet" || view.kind === "orchestration"
                      ? "回到更多"
                      : "回到聊天"
                }
                onClick={() =>
                  view.kind === "task"
                    ? openView({ kind: "tasks" })
                    : view.kind === "panel" || view.kind === "group" || view.kind === "fleet" || view.kind === "orchestration"
                      ? openView({ kind: "more" })
                      : openView({ kind: "chat" })
                }
                className="float-btn md:hidden"
              >
                <Icon d={ICON.back} size={20} />
              </button>
            )}
            <div className="hidden min-w-0 flex-1 md:block md:text-left">
              <h1
className="flex items-center gap-2 truncate text-base font-bold leading-6 tracking-tight text-[var(--text)]"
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
                    `${source === "workspace" ? "看的是最新情况" : "看的是存下来的情况"}${heartbeatAge !== null ? `，最后更新 ${ageText(heartbeatAge)}` : ""}。数字都来自任务池和真实记录，查不到的明标未记录。`,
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
            <div className="mx-auto flex w-full max-w-[768px] flex-wrap gap-1.5 px-3 pb-2.5 sm:px-4">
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
                全部 {groupMeta.total}
              </button>
              {groupMeta.kinds.slice(0, 8).map((k) => (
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
                  {kindLabel(k.name)} {k.count}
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
                  onBot={openBot}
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
                  onBack={() => openView({ kind: "chat" })}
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
                  query={moreQuery}
                  setQuery={setMoreQuery}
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
                    ...(
                      [
                        { label: "看板", meta: "奖惩 · 愿景 · 平台 · 费用", icon: ICON.chart, ids: ["honors", "vision", "platforms", "disputes", "replay", "budget"] },
                        { label: "产出", meta: "模板 · 日报 · 搜索 · 日志", icon: ICON.tmpl, ids: ["templates", "daily", "search", "archlog"] },
                        { label: "记忆与技能", meta: "记忆 · 技能 · 评测", icon: ICON.clock, ids: ["memory", "skills", "eval", "memaudit"] },
                        { label: "接入与文件", meta: "飞书 · 浏览器 · 文件", icon: ICON.folder, ids: ["feishu", "browser", "acp", "files", "events", "remote"] },
                      ] as const
                    ).map((g) => ({
                      label: g.label,
                      meta: g.meta,
                      icon: g.icon,
                      color: "#9a4b27",
                      run: () => {},
                      children: g.ids
                        .map((id) => panelNav.find((p) => p.id === id))
                        .filter((item): item is (typeof panelNav)[number] => !!item)
                        .map((item) => ({
                          label: item.label,
                          meta: item.meta,
                          icon: item.icon,
                          color: "#9a4b27",
                          run: () => {
                            if (item.id === "templates") setTemplateRoom(null);
                            openView({ kind: "panel", panel: item.id });
                          },
                        })),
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
            ) : view.kind === "settings" ? (
              <div key="settings" className="obs-panel">
                <SettingsPage
                  chiefKey={chief?.name ?? "总指挥"}
                  chiefCn={chiefDisplay}
                  query={settingsQuery}
                  setQuery={setSettingsQuery}
                  footer={`${source === "workspace" ? "看的是最新情况" : "看的是存下来的情况"}${heartbeatAge !== null ? ` · 最后更新 ${ageText(heartbeatAge)}` : ""} · ${bots.length} 个人 · ${runningBots} 个正在干活${staleBots ? ` · ${staleBots} 个人可能卡住` : ""}。通知和语音还没接通，点开会明说，不假装能用。`}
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
                            : "真额度",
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
                        meta: "未接通",
                        run: () => {
                          setNotice("通知还没接通。有等你拍板的事，待我定里会标出来。");
                          setNoticeAction({
                            label: "看待我定",
                            run: () => openView({ kind: "decision" }),
                          });
                        },
                      },
                      {
                        label: "语音",
                        icon: ICON.wave,
                        meta: "未接通",
                        run: () => {
                          setNotice("语音还没接通，先打字发，我照样收到。");
                          setNoticeAction(null);
                        },
                      },
                      {
                        label: "安全防护",
                        icon: ICON.shield,
                        meta: "队列真状态",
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
                        meta: "真实数据",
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
                    onBot={openBot}
                  />
                )}
                {view.panel === "disputes" && <DisputesPanel snap={snap} onBot={openBot} />}
                {view.panel === "replay" && (
                  <ReplayPanel snap={snap} history={live.data?.history ?? []} onBot={openBot} />
                )}
                {view.panel === "vision" && <VisionPanel snap={snap} bots={bots} />}
                {view.panel === "platforms" && <PlatformsPanel bots={bots} snap={snap} />}
                {view.panel === "templates" && (
                  <TemplatesPanel
                    onUse={useTemplate}
                    targetLabel={templateRoom ? `「${templateRoom.title}」` : `跟${chiefDisplay}的聊天`}
                  />
                )}
                {view.panel === "daily" && <DailyPanel />}
                {view.panel === "archlog" && <ArchLogPanel />}
                {view.panel === "memory" && <MemoryPanel />}
                {view.panel === "skills" && <SkillsPanel onAsk={quickAsk} />}
                {view.panel === "eval" && <EvalPanel snap={snap} bots={bots} />}
                {view.panel === "browser" && <BrowserPanel snap={snap} bots={bots.filter((b) => !isHidden(b))} />}
                {view.panel === "acp" && <AcpPanel snap={snap} />}
                {view.panel === "files" && <><FilesPanel /><FileTransferSection bots={bots.filter((b) => !isHidden(b))} /></>}
                {view.panel === "events" && <EventsPanel />}
                {view.panel === "memaudit" && <MemoryAuditPanel />}
                {view.panel === "remote" && <RemotePanel />}
                {view.panel === "realtime" && (
                  <RealtimeSearchPanel
                    data={realtime}
                    onRefresh={() => realtimeQ.refetch()}
                    refreshing={realtimeQ.isFetching}
                  />
                )}
                {view.panel === "sansheng" && (
                  <SanshengPanel data={sansheng}
                    onRefresh={() => sanshengQ.refetch()}
                    refreshing={sanshengQ.isFetching} />
                )}
                {view.panel === "search" && <SearchPanel onJump={jumpToHit} />}
                {view.panel === "feishu" && (
                  <FeishuPanel bots={bots} chiefName={chiefDisplay} />
                )}
                {view.panel === "budget" && (
                  <BudgetPanel
                    snap={snap}
                    history={live.data?.history ?? []}
                    refreshing={refresh.isPending}
                    onRefreshCosts={() => {
                      refresh.mutate();
                      quickAsk(
                        "刷新费用真数据：重跑 ~/workspace/goals/second-chance/work/orca-trial/quota.py 更新 quota-live.json，把 MiniMax/GLM 真数据（5小时/本周剩余、窗口已用剩余）与抓取时间经 saveSnapshot 的 quota 字段回写控制台；OpenCode Go/Qoder/ZCode/Kimi 接口已备但登录态加密不提取明文，明标待安全通道。再核对 ys666 余额等其余平台，查不到的明标未记录，不要编造数字。",
                      );
                    }}
                  />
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
                className="mist-strong flex min-h-[56px] items-end gap-1 rounded-[24px] border border-[var(--chat-line)] py-1.5 pl-1.5 pr-1.5"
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
                      setNotice("语音还没接通，先打字发，我照样收到。");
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
                  { label: "聊天", icon: ICON.chat, run: () => openView({ kind: "chat" }) },
                  { label: "站点", icon: ICON.site, run: () => openView({ kind: "sites" }) },
                  { label: "任务", icon: ICON.tasks, run: () => openView({ kind: "tasks" }) },
                  {
                    label: "待我定",
                    icon: ICON.gate,
                    badge: decisionGates,
                    run: () => openView({ kind: "decision" }),
                  },
                  { label: "谁在干", icon: ICON.users, run: () => openView({ kind: "agents" }) },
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
                  label: "聊天",
                  icon: ICON.tabChat,
                  active: mobileOpen && (view.kind === "chat" || view.kind === "room" || chiefChat),
                  badge: unreplied,
                  run: () => openView({ kind: "chat" }),
                },
                {
                  id: "decision",
                  label: "待我定",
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
                  label: "谁在干",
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
