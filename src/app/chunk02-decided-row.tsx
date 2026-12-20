// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 428–784 行。
import { type Status } from "./index";
import { useEffect, useState } from "./externals";

// The few-seconds 已定 + 撤销 state every 待我定 card shows after she
// taps, before the card disappears for good.
export function DecidedRow({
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

export const STATUS_LABEL: Record<Status, string> = {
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
export const BOARD_ORDER: Status[] = [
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

export const KIND_LABEL: Record<string, string> = {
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
export const kindLabel = (kind: string) =>
  KIND_LABEL[kind] ?? (/^[a-z0-9-]+$/i.test(kind) ? "记录" : kind);

// Tool/activity-style records fold into one quiet row, Codex-style.
export const ACTIVITY_KINDS = new Set(["start", "progress", "task-ack", "roster-change"]);

export const seatText = (seat: number) => (seat > 0 ? String(seat).padStart(2, "0") : "—");
export const modelText = (model: string) => {
  const v = model.trim();
  return v && v !== "未记录" ? v : "模型未记录";
};
export const shortModel = (model: string) =>
  modelText(model).split(/[（(]/)[0]?.trim() || modelText(model);
export const effortText = (effort: string) => {
  const v = effort.trim().replace(/^思考/, "");
  return `思考${v || "未记录"}`;
};
// Which Agent platform a person runs on, read off their recorded model /
// workstation name. Unknown stays 平台未记录 — never guessed into a brand.
export function platformOf(model: string, name = "", fn = ""): string {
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
export function modelTier(model: string, _name = "", _fn = ""): string | null {
  // Tier reads the recorded model only — a workstation name mentioning a
  // platform never upgrades an unrecorded model.
  const t = model;
  if (/subq|ember|免费小模型|免费模型/i.test(t)) return "有限";
  if (/astra|6\.3|muse|spark|sonnet|opus|claude code|k3\.1/i.test(t)) return "高端";
  if (/terra|minimax|glm|deepseek|gemini|qwen|kimi/i.test(t)) return "中端";
  if (/flash/i.test(t)) return "有限";
  return null;
}
export const platformTag = (model: string, effort: string, name = "", fn = "") => {
  const tier = modelTier(model, name, fn);
  return `${platformOf(model, name, fn)} · ${shortModel(model)} · ${effortText(effort)}${tier ? ` · ${tier}` : ""}`;
};
// List rows show the person's name without model/thinking suffixes
// baked into some workstation names; the detail page keeps the full name.
export function shortBotName(name: string): string {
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
export const isChief = (name: string, fn: string) =>
  name.includes("总指挥") || fn === "总控调度";

// Cluster names she sees: internal codenames stay in the data, the
// screen reads plain Chinese.
export const FN_LABEL: Record<string, string> = {
  "首席科学家·K3": "首席科学家·表达内核",
  "首席科学家·K3外": "首席科学家·其他方向",
  mind研究: "想法研究",
};
export const fnLabel = (fn: string) => FN_LABEL[fn] ?? fn;

// ---------- Chinese display names （中文名，编号私底下用） ----------
// The user addresses people by a stable, pleasant Chinese name （小红/小明
// style); seat numbers and internal workstation names stay private and
// never render. Names are assigned deterministically over the roster in
// seat order (new people append, nobody's name changes), the chief is
// 小总， and a name she sets herself in edit mode always wins (persisted
// in prefs). Dispatch happens by Chinese name; the internal key rides
// along invisibly in room members / message context.
export const CN_NAME_POOL: string[] = (() => {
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
export function assignCnNames(keys: string[], chiefKey: string): Map<string, string> {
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
export function fallbackCnName(key: string): string {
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
export function parseTime(value: string): number | null {
  if (!value) return null;
  const hasTz = /Z$|[+-]\d{2}:?\d{2}$/.test(value);
  const ms = Date.parse(hasTz ? value : `${value}Z`);
  return Number.isNaN(ms) ? null : ms;
}
// A message still waiting this long gets a 催一下 button (the server
// also re-wakes it on its own; this is her manual nudge).
export function waitedLong(updatedAt: string): boolean {
  const t = parseTime(updatedAt);
  return t !== null && Date.now() - t > 2 * 60_000;
}
export function ageText(ms: number): string {
  const sec = Math.max(0, Math.floor(ms / 1000));
  if (sec < 60) return `${sec} 秒前`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} 分钟前`;
  const hr = Math.floor(min / 60);
  if (hr < 48) return `${hr} 小时 ${min % 60} 分前`;
  return `${Math.floor(hr / 24)} 天前`;
}
// 拉取状态机（2026-12-18 急修「数据已过期，正在重新拉取」卡死）：
// 旧横条只看数据年龄、文案写死「正在重新拉取」，与真实请求无关——
// 送达断了也永远显示正在拉取，不超时、不报错、没重试入口。
// 现在分四态且每态有上限：dispatching 派拉取请求（15 秒超时）、
// waiting 已派等送达（60 秒没送达明标失败）、failed 明标原因+重试钮、
// idle 未派。成功只认数据时间戳真前进（baseline 对照），不认请求返回。
export const PULL_DISPATCH_TIMEOUT_MS = 15_000;
export const PULL_DELIVERY_TIMEOUT_MS = 60_000;
export type PullPhase = "idle" | "dispatching" | "waiting" | "failed";
export type PullState = {
  phase: PullPhase;
  startedAt: number;
  baselineMs: number | null;
  reason: string;
};
export const PULL_IDLE: PullState = { phase: "idle", startedAt: 0, baselineMs: null, reason: "" };
export function withPullTimeout<T>(promise: Promise<T>, ms: number, message: string): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | null = null;
  return Promise.race([
    promise,
    new Promise<never>((_resolve, reject) => {
      timer = setTimeout(() => reject(new Error(message)), ms);
    }),
  ]).finally(() => {
    if (timer) clearTimeout(timer);
  });
}
export function clockText(value: string): string {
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
export function chatTimeLabel(value: string): string {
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
export function listTimeLabel(value: string): string {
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
export function showTimeDivider(prev: string, cur: string): boolean {
  const c = parseTime(cur);
  if (c === null) return false;
  const p = parseTime(prev);
  if (p === null) return true;
  return c - p > 30 * 60 * 1000 || new Date(c).toDateString() !== new Date(p).toDateString();
}
export function useNow(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(timer);
  }, [intervalMs]);
  return now;
}