// Rust ledger/file-index 前端读取方（续4兵部）：数据来自已取的
// console-snapshot firstScreen.ledgerLive/fileIndexLive 摘要，
// 不新增请求、不轮询；摘要为 null/缺失时如实说未读到，不编数。
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
export type LedgerLive = {
  generatedAt: string; taskLedgerAvailable: boolean; ledgerError: string;
  entriesCount: number;
  tasksSummary: { total: number; byState: Record<string, number>; byOwner: Record<string, number> };
  reconcile: { matched: number; taskNotInLedger: number; stateMismatch: number; unreconciledCount: number };
};
export type FileIndexLive = {
  generatedAt: string; totalFiles: number; totalBytes: number; matchedFiles: number;
  hash: string; byExt: Record<string, number>;
  recent: { path: string; bytes: number; mtimeSec: number }[];
  largest: { path: string; bytes: number }[];
};
export const LEDGER_LIVE_EMPTY: LedgerLive = {
  generatedAt: "", taskLedgerAvailable: false, ledgerError: "", entriesCount: 0,
  tasksSummary: { total: 0, byState: {}, byOwner: {} },
  reconcile: { matched: 0, taskNotInLedger: 0, stateMismatch: 0, unreconciledCount: 0 },
};
export const FILE_INDEX_LIVE_EMPTY: FileIndexLive = {
  generatedAt: "", totalFiles: 0, totalBytes: 0, matchedFiles: 0,
  hash: "", byExt: {}, recent: [], largest: [],
};

const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0);
const str = (v: unknown) => (typeof v === "string" ? v : "");
const rec = (v: unknown): Record<string, number> =>
  v && typeof v === "object" && !Array.isArray(v)
    ? Object.fromEntries(Object.entries(v as object).filter(([, n]) => typeof n === "number" && Number.isFinite(n)))
    : {};
const rows = (v: unknown) => (Array.isArray(v) ? v.filter((r) => r && typeof r === "object") : []);

// 快照摘要形状校验：null/错位一律回空形状，页面走诚实空态。
export function parseLedgerLive(v: unknown): LedgerLive {
  if (!v || typeof v !== "object" || Array.isArray(v)) return LEDGER_LIVE_EMPTY;
  const d = v as Record<string, any>;
  const ts = d.tasksSummary ?? {}, rc = d.reconcile ?? {};
  return {
    generatedAt: str(d.generatedAt), taskLedgerAvailable: d.taskLedgerAvailable === true,
    ledgerError: str(d.ledgerError), entriesCount: num(d.entriesCount),
    tasksSummary: { total: num(ts.total), byState: rec(ts.byState), byOwner: rec(ts.byOwner) },
    reconcile: { matched: num(rc.matched), taskNotInLedger: num(rc.taskNotInLedger),
      stateMismatch: num(rc.stateMismatch), unreconciledCount: num(rc.unreconciledCount) },
  };
}
export function parseFileIndexLive(v: unknown): FileIndexLive {
  if (!v || typeof v !== "object" || Array.isArray(v)) return FILE_INDEX_LIVE_EMPTY;
  const d = v as Record<string, any>;
  return {
    generatedAt: str(d.generatedAt), totalFiles: num(d.totalFiles),
    totalBytes: num(d.totalBytes), matchedFiles: num(d.matchedFiles),
    hash: str(d.hash), byExt: rec(d.byExt),
    recent: rows(d.recent).slice(0, 5).map((r: any) => ({ path: str(r.path), bytes: num(r.bytes), mtimeSec: num(r.mtimeSec) })),
    largest: rows(d.largest).slice(0, 5).map((r: any) => ({ path: str(r.path), bytes: num(r.bytes) })),
  };
}

function RetryLive({ label }: { label: string }) {
  const qc = useQueryClient();
  const [busy, setBusy] = useState(false);
  return (
    <button type="button" disabled={busy} aria-busy={busy} aria-label={`重试读取${label}`}
      className="min-h-[44px] px-3 font-semibold text-[var(--accent)]"
      onClick={async () => { setBusy(true); try { await qc.refetchQueries({ queryKey: ["live"] }); } finally { setBusy(false); } }}>
      {busy ? "正在重试…" : "重试"}
    </button>
  );
}

function Fresh({ iso, label }: { iso: string; label: string }) {
  const ms = Date.parse(iso);
  if (!iso || Number.isNaN(ms)) return <p className="text-[13px] leading-5 text-[var(--dim)]">{label}时刻未记录</p>;
  const diffMin = Math.round((Date.now() - ms) / 60000);
  if (diffMin < -1) return (
    <p className="text-[13px] leading-5 tabular-nums text-[var(--dim)]">
      {label} {new Date(ms).toLocaleString("zh-CN", { hour12: false })} · 时刻异常（在未来），下面的数先别全信
    </p>
  );
  const ageMin = Math.max(0, diffMin);
  return (
    <p className="text-[13px] leading-5 tabular-nums text-[var(--dim)]">
      {label} {new Date(ms).toLocaleString("zh-CN", { hour12: false })} · {ageMin < 1 ? "刚刚" : `${ageMin} 分钟前`}
      {ageMin > 30 ? " · 已过期，下面的数可能不准" : ""}
    </p>
  );
}

// 任务状态英文键 → 中文人话；认不出的键不原样上屏，合并成「其他状态」。
const STATE_ZH: Record<string, string> = {
  completed: "已完成", done: "已完成", failed: "失败", cancelled: "已取消",
  canceled: "已取消", running: "进行中", in_progress: "进行中", active: "进行中",
  open: "进行中", waiting: "等待中", pending: "待处理", todo: "待处理",
  queued: "排队中", dispatched: "已派发", claimed: "已认领", paused: "已暂停",
  blocked: "受阻", review: "待审查", approved: "已通过", rejected: "已封驳",
  partial: "部分完成", closed: "已关闭", dead: "已终止", stale: "已过期",
  retry: "重试中", idle: "空闲", unknown: "未知", "": "未标状态",
};
function stateWords(byState: Record<string, number>): string {
  const merged = new Map<string, number>();
  for (const [k, n] of Object.entries(byState)) {
    const label = STATE_ZH[k.trim().toLowerCase()] ?? "其他状态";
    merged.set(label, (merged.get(label) ?? 0) + n);
  }
  const sorted = [...merged.entries()].sort((a, b) => b[1] - a[1]);
  const shown = sorted.slice(0, 6);
  // 超出前 6 类的余数不静默丢弃：并入已显示的「其他状态」，
  // 没有则追加「其余 N」，保证卡面各数合计 = 任务总数。
  const rest = sorted.slice(6).reduce((s, [, n]) => s + n, 0);
  if (rest > 0) {
    const other = shown.find(([k]) => k === "其他状态");
    if (other) other[1] += rest;
    else shown.push(["其余", rest]);
  }
  return shown.map(([k, n]) => `${k} ${n}`).join(" · ");
}

// ledgerError 分流：按 Rust 侧中文前缀归类，英文原始尾巴（系统报错）不上屏。
function ledgerErrorWord(err: string): string {
  if (!err) return "任务账本还没接上，原因没记录下来，对账暂时做不了。";
  if (err.includes("未连接")) return "任务账本还没接上：还没配置任务记录的来源，接上后这里会自动对账。";
  if (err.includes("不存在") || err.includes("不可读")) return "任务记录文件还没生成，或生成了但读不到；文件就绪后这里会自动对账。";
  if (err.includes("格式不对") || err.includes("读不了")) return "任务记录读到了，但格式不对、解析失败，所以对不了账；原始报错已记录在后台。";
  return "任务账本读取出错，对账暂时做不了；原始报错已记录在后台。";
}
const sizeWord = (n: number) =>
  n >= 1024 ** 3 ? `${(n / 1024 ** 3).toFixed(2)} GB` : n >= 1024 ** 2 ? `${(n / 1024 ** 2).toFixed(1)} MB`
  : n >= 1024 ? `${Math.round(n / 1024)} KB` : `${n} B`;
const topEntries = (r: Record<string, number>, n: number) =>
  Object.entries(r).sort((a, b) => b[1] - a[1]).slice(0, n);

export function LedgerCard({ live }: { live: LedgerLive }) {
  return (
    <section aria-label="任务账本对账" className="grp px-5 py-4">
      <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">任务账本对账</h3>
      {!live.generatedAt ? (
        <p role="status" className="mt-0.5 text-[13px] leading-5 text-[var(--dim)] [overflow-wrap:anywhere]">对账数据未读到（不是对账为零）：对账结果还没生成，或快照里没有这份摘要。<RetryLive label="任务账本对账" /></p>
      ) : (
        <>
          <div className="mt-1"><Fresh iso={live.generatedAt} label="对账数据" /></div>
          {live.taskLedgerAvailable ? (
            <p className="mt-1 text-[14px] leading-6 tabular-nums text-[var(--text)] [overflow-wrap:anywhere]">
              任务 {live.tasksSummary.total} 条 · 记分账 {live.entriesCount} 笔 · 对上 {live.reconcile.matched} 条
              {live.reconcile.unreconciledCount > 0
                ? ` · 没对上 ${live.reconcile.unreconciledCount} 条（不在记分账 ${live.reconcile.taskNotInLedger} · 状态不一致 ${live.reconcile.stateMismatch}）`
                : " · 全部对上"}
            </p>
          ) : (
            <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
              {ledgerErrorWord(live.ledgerError)}
              {live.entriesCount > 0
                ? `（记分账 ${live.entriesCount} 笔已读到。）`
                : "（记分账暂无记录。）"}
            </p>
          )}
          {Object.keys(live.tasksSummary.byState).length > 0 && (
            <p className="mt-1 text-[13px] leading-5 tabular-nums text-[var(--dim)] [overflow-wrap:anywhere]">
              {stateWords(live.tasksSummary.byState)}
            </p>
          )}
        </>
      )}
    </section>
  );
}

export function FileIndexCard({ live }: { live: FileIndexLive }) {
  const exts = topEntries(live.byExt, 6);
  return (
    <section aria-label="仓库文件索引" className="grp px-5 py-4">
      <h3 className="text-[17px] font-semibold leading-6 text-[var(--text)]">仓库文件索引</h3>
      {!live.generatedAt ? (
        <p role="status" className="mt-0.5 text-[13px] leading-5 text-[var(--dim)] [overflow-wrap:anywhere]">索引数据未读到（不是没有文件）：文件索引还没生成，或快照里没有这份摘要。<RetryLive label="仓库文件索引" /></p>
      ) : (
        <>
          <div className="mt-1"><Fresh iso={live.generatedAt} label="索引数据" /></div>
          <p className="mt-1 text-[14px] leading-6 tabular-nums text-[var(--text)] [overflow-wrap:anywhere]">
            共 {live.totalFiles} 个文件 · {sizeWord(live.totalBytes)}
            {exts.length > 0 ? ` · ${exts.map(([k, n]) => `${k || "无后缀"} ${n}`).join(" · ")}` : ""}
          </p>
          {live.recent.length > 0 && (
            <ul className="grp-divide mt-2 border-t border-[var(--border)]">
              {live.recent.map((r) => (
                <li key={r.path} className="flex items-baseline gap-x-2 py-2 text-[14px] leading-6">
                  <span className="min-w-0 flex-1 text-[var(--text)] [overflow-wrap:anywhere]">{r.path}</span>
                  <span className="shrink-0 tabular-nums text-[var(--dim)]">{sizeWord(r.bytes)}</span>
                </li>
              ))}
            </ul>
          )}
          <p className="mt-1 text-[12px] leading-5 text-[var(--dim)]">上面是最近改动的几个文件；完整索引在后台文件里。</p>
        </>
      )}
    </section>
  );
}
