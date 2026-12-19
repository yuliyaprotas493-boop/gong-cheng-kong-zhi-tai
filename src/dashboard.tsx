// 各工作空间数据仪表盘（2026-12-15 绽令）：大环图 + 分类卡片，像存储空间图。
// 数据来自 backend/collector/dashboard.py 真采集快照（/proc、statvfs、
// workspace 文件大小），api 层读不到 live 时回空状态。
// 清除只发令不冒充已清：空间版不能删文件，指令落账由统筹跑
// dashboard.py --clean-list 核对后 --clean --yes 执行；隐私/重要类无按钮。
import { useEffect, useRef, useState } from "react";
import { BottomSheet } from "./ui/BottomSheet";
import { VirtualList } from "./ui/VirtualList";

export type DashboardData = {
  schema: string; generatedAt: string; source: string; scanSeconds: number;
  scanComplete: boolean; wired?: boolean; readError?: string;
  server: {
    cpuPercent: number; cpuCores: number; loadAvg: number[];
    memory: { total: number; used: number; available: number; swapTotal: number; swapUsed: number };
    diskHome: { path: string; total: number; used: number; free: number };
    diskRoot: { path: string; total: number; used: number; free: number };
  };
  workspaceTotalBytes: number;
  workspaces: { name: string; bytes: number; files: number; nodeModulesBytes: number; dept: string; complete: boolean; notScanned?: boolean }[];
  departments: { dept: string; bytes: number; dirs: string[] }[];
  deptRules: { dept: string; keywords: string[] }[];
  weights: Record<"privacy" | "important" | "cleanable", { bytes: number; count: number }>;
  cleanable: { items: { path: string; bytes: number }[]; whitelist: string };
  cleanChannel: string;
};

const PALETTE = ["#9a4b27", "#c07a3e", "#d9a05b", "#e6c07a", "#b08968", "#8a6d4f", "#cfb59a", "#e8dcc3", "#a98467", "#6f4e37"];
export const fmtBytes = (b: number) =>
  b >= 1e9 ? `${(b / 1e9).toFixed(2)} GB` : b >= 1e6 ? `${(b / 1e6).toFixed(1)} MB`
  : b >= 1e3 ? `${(b / 1e3).toFixed(1)} KB` : `${b} B`;
const pct = (a: number, t: number) => (t > 0 ? (100 * a) / t : 0);

function Ring({ parts, centerTop, centerBottom, size = 168 }: {
  parts: { label: string; value: number; color: string }[];
  centerTop: string; centerBottom: string; size?: number;
}) {
  const total = parts.reduce((s, p) => s + p.value, 0) || 1;
  const r = 70, c = 2 * Math.PI * r;
  let acc = 0;
  return (
    <div className="dash-ring relative shrink-0" style={{ width: size, height: size }} role="img"
      aria-label={parts.map((p) => `${p.label} ${pct(p.value, total).toFixed(1)}%`).join("，")}>
      <svg viewBox="0 0 168 168" width={size} height={size} className="-rotate-90" aria-hidden="true" focusable="false">
        <circle cx="84" cy="84" r={r} fill="none" stroke="var(--border)" strokeWidth="20" opacity="0.45" />
        {parts.filter((p) => p.value > 0).map((p) => {
          const frac = p.value / total;
          const el = (
            <circle key={p.label} cx="84" cy="84" r={r} fill="none" stroke={p.color}
              className="dash-seg"
              style={{ "--dash-a": Math.max(frac * c - 2, 0), "--dash-c": c } as import("react").CSSProperties}
              strokeWidth="20" strokeDasharray={`${Math.max(frac * c - 2, 0)} ${c}`}
              strokeDashoffset={-acc * c} />
          );
          acc += frac;
          return el;
        })}
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
        <p className="text-[20px] font-bold leading-6 text-[var(--text)]">{centerTop}</p>
        <p className="max-w-full break-words px-4 text-[12px] leading-4 text-[var(--dim)]">{centerBottom}</p>
      </div>
    </div>
  );
}

function Bar({ label, sub, value, total, color, valueLabel, onClick, delay = 0 }: {
  label: string; sub: string; value: number; total: number; color: string; valueLabel?: string;
  onClick?: () => void; delay?: number;
}) {
  const inner = (<>
      <div className="flex items-baseline gap-2">
        <span className="min-w-0 flex-1 truncate text-[14px] text-[var(--text)]">{label}</span>
        <span className="shrink-0 text-[13px] font-semibold text-[var(--text)]">{valueLabel ?? fmtBytes(value)}</span>
        <span className="w-14 shrink-0 text-right text-[12px] text-[var(--dim)]">{pct(value, total).toFixed(1)}%</span>
      </div>
      <div className="mt-1 h-2 overflow-hidden rounded-full bg-[var(--border)]/40" role="progressbar"
        aria-label={label} aria-valuemin={0} aria-valuemax={100}
        aria-valuenow={Math.round(Math.min(Math.max(pct(value, total), 0), 100))}>
        <div className="dash-bar-fill h-full rounded-full" style={{ width: `${Math.max(pct(value, total), 0.6)}%`, background: color, animationDelay: `${delay}ms` }} />
      </div>
      {sub && <p className="mt-0.5 break-words text-[12px] leading-4 text-[var(--dim)]">{sub}</p>}
    </>);
  return onClick ? (
    <button type="button" onClick={onClick} aria-label={`看 ${label} 详情`}
      className="dash-row block min-h-[48px] w-full py-1.5 text-left">{inner}</button>
  ) : (
    <div className="py-1.5">{inner}</div>
  );
}

const WEIGHT_META = [
  { key: "privacy" as const, label: "隐私", desc: "密钥、凭据类文件。只统计大小数量，不读内容、不列文件名，永远不能一键清。" },
  { key: "important" as const, label: "重要保留", desc: "记忆、目标工程、你的文件和文档产物。要动先经你点头，不一键清。" },
  { key: "cleanable" as const, label: "可清理", desc: "白名单垃圾：缓存目录内文件、超过 7 天的旧日志和临时文件。清前先列清单。" },
];

export function DashboardPanel({ data, onRefresh, refreshing, onOrder }: {
  data: DashboardData | null; onRefresh: () => void; refreshing: boolean;
  onOrder: (text: string) => void;
}) {
  const [confirming, setConfirming] = useState(false);
  const [sheet, setSheet] = useState<
    | { kind: "dept"; dept: string }
    | { kind: "workspace"; name: string }
    | { kind: "allWorkspaces" }
    | { kind: "cleanable" }
    | null>(null);
  const [ordered, setOrdered] = useState("");
  const cleanTriggerRef = useRef<HTMLButtonElement>(null);
  const cancelConfirmRef = useRef<HTMLButtonElement>(null);
  const orderedRef = useRef<HTMLParagraphElement>(null);
  const headingRef = useRef<HTMLParagraphElement>(null);
  const wasConfirming = useRef(false);
  // 回焦兜底（刑部条件4a）：目标被刷新卸载、禁用（可清理变 0）或隐藏时 focus() 静默失败、焦点落 body；
  // 先判 isConnected、聚焦后验 activeElement，失效落容器标题（tabIndex=-1）。
  const focusOrHeading = (el: HTMLElement | null | undefined) => {
    if (el?.isConnected) { el.focus(); if (document.activeElement === el) return; }
    if (headingRef.current?.isConnected) headingRef.current.focus();
  };
  useEffect(() => {
    if (confirming) { wasConfirming.current = true; focusOrHeading(cancelConfirmRef.current); }
    else if (wasConfirming.current) { wasConfirming.current = false; focusOrHeading(cleanTriggerRef.current); }
  }, [confirming]);
  useEffect(() => { if (ordered) focusOrHeading(orderedRef.current); }, [ordered]);
  if (!data) {
    return (
      <section aria-label="数据仪表盘" className="grp px-5 py-4">
        <p ref={headingRef} tabIndex={-1} className="text-[17px] font-semibold text-[var(--text)]">数据仪表盘</p>
        <p className="mt-1 text-[14px] text-[var(--dim)]" role="status" aria-live="polite">
          {refreshing ? "正在读取，稍等一下。" : "还没读到数据，可能是还没加载完或读取失败（不是没有数据）。"}
        </p>
        {!refreshing && (
          <button type="button" onClick={onRefresh}
            className="mt-2 min-h-[48px] rounded-full border border-[var(--border)] px-5 text-[14px] font-semibold text-[var(--accent)]">
            重新读取
          </button>
        )}
      </section>
    );
  }
  const s = data.server;
  const top = data.workspaces.slice(0, 10);
  const restBytes = data.workspaces.slice(10).reduce((a, r) => a + r.bytes, 0);
  const deptParts = data.departments.filter((d) => d.bytes > 0)
    .map((d, i) => ({ label: d.dept, value: d.bytes, color: PALETTE[i % PALETTE.length] }));
  const when = data.generatedAt.replace("T", " ").slice(0, 16);
  return (
    <section aria-label="数据仪表盘" className="grp px-5 py-4">
      <div className="flex items-center gap-2">
        <p ref={headingRef} tabIndex={-1} className="min-w-0 flex-1 text-[17px] font-bold leading-6 text-[var(--text)]">数据仪表盘</p>
        <button type="button" onClick={onRefresh} disabled={refreshing} aria-busy={refreshing} aria-label="刷新数据仪表盘"
          className={`dash-refresh min-h-[48px] rounded-full px-4 text-[14px] font-semibold text-[var(--accent)]${refreshing ? " dash-refreshing" : ""}`}>
          {refreshing ? "读取中" : "刷新"}
        </button>
      </div>
      <div className="dash-status">
        <b>磁盘 {pct(s.diskHome.used, s.diskHome.total).toFixed(1)}% · 内存 {pct(s.memory.used, s.memory.total).toFixed(0)}%</b>
        <span className="dash-when">更新 {when}{data.wired ? "" : " · 上次采集"}</span>
      </div>
      {data.readError && (
        <p role="alert" className="mt-2 break-words rounded-2xl border border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-[13px] leading-5 text-[var(--text)]">
          这次读取出了问题：{data.readError}。下面是上次采集到的数据，不代表现在没有数据。
        </p>
      )}
      <details>
        <summary className="flex min-h-[44px] items-center text-[13px] font-semibold text-[var(--accent)]">数据说明</summary>
        <p className="text-[12px] leading-5 text-[var(--dim)]">
          统筹在盯这台机器和各工作空间占了多少地方，不用你管。采集于 {when}（扫了 {data.scanSeconds} 秒{data.scanComplete ? "，扫全了" : "，没扫全，未扫完的标了下限"}）。
          {data.wired ? "" : "上次采集的数据。"}
          {data.readError ? ` ${data.readError}` : ""}
        </p>
      </details>

      {/* 服务器性能 */}
      <p className="mt-5 text-[15px] font-bold text-[var(--text)]">服务器性能</p>
      <div className="mt-2 flex flex-wrap items-center gap-4">
        <Ring size={150} centerTop={`${pct(s.diskHome.used, s.diskHome.total).toFixed(1)}%`}
          centerBottom={`磁盘已用 ${fmtBytes(s.diskHome.used)} / ${fmtBytes(s.diskHome.total)}`}
          parts={[{ label: "磁盘已用", value: s.diskHome.used, color: PALETTE[0] },
                  { label: "磁盘空闲", value: s.diskHome.free, color: PALETTE[7] }]} />
        <div className="min-w-[180px] flex-1">
          <Bar delay={0} label="CPU" valueLabel={`${s.cpuPercent}%`} sub={`${s.cpuCores} 核，负载 ${s.loadAvg.join(" / ")}`} value={s.cpuPercent} total={100} color={PALETTE[1]} />
          <Bar delay={70} label="内存" sub={`可用 ${fmtBytes(s.memory.available)}，交换区已用 ${fmtBytes(s.memory.swapUsed)}`}
            value={s.memory.used} total={s.memory.total} color={PALETTE[2]} />
          <Bar delay={140} label="系统盘" sub="根目录所在盘" value={s.diskRoot.used} total={s.diskRoot.total} color={PALETTE[4]} />
        </div>
      </div>

      {/* 各工作空间占比 */}
      <p className="mt-6 text-[15px] font-bold text-[var(--text)]">各工作空间占比</p>
      <p className="text-[12px] text-[var(--dim)]">工作空间共 {fmtBytes(data.workspaceTotalBytes)}，按一级目录算；node_modules 单独标出。</p>
      <div className="mt-1">
        {data.workspaces.length === 0 && (
          <p className="py-2 text-[13px] text-[var(--dim)]" role="status">
            {data.readError || !data.scanComplete ? "这次没扫全/读取失败，目录清单不完整，不能当作没有目录。" : "这次采集没有记录到工作空间目录。"}
          </p>
        )}
        {top.map((r, i) => (
          <Bar key={r.name} label={r.name} value={r.bytes} total={data.workspaceTotalBytes}
            color={PALETTE[i % PALETTE.length]} delay={i * 50}
            onClick={() => setSheet({ kind: "workspace", name: r.name })}
            sub={`${r.dept} · ${r.files.toLocaleString()} 个文件${r.nodeModulesBytes > 1e6 ? ` · 其中 node_modules ${fmtBytes(r.nodeModulesBytes)}` : ""}${r.complete ? "" : " · 没扫完，这是下限"} · 点看详情`} />
        ))}
        {restBytes > 0 && (
          <Bar label={`其余 ${data.workspaces.length - top.length} 个目录`} value={restBytes}
            total={data.workspaceTotalBytes} color={PALETTE[9]} sub="" />
        )}
      </div>

      <button type="button" onClick={() => setSheet({ kind: "allWorkspaces" })}
        className="mt-1 min-h-[48px] w-full rounded-full border border-[var(--border)] text-[14px] font-semibold text-[var(--accent)]">
        查看全部 {data.workspaces.length} 个目录（长列表不卡）
      </button>

      {/* 产物归哪个环节 */}
      <p className="mt-6 text-[15px] font-bold text-[var(--text)]">产物归哪个环节</p>
      <div className="mt-2 flex flex-wrap items-center gap-4">
        <Ring size={150} centerTop={fmtBytes(data.workspaceTotalBytes)} centerBottom="产物总量"
          parts={deptParts} />
        <div className="min-w-[180px] flex-1">
          {data.departments.length === 0 && (
            <p className="py-2 text-[13px] text-[var(--dim)]" role="status">
              {data.readError || !data.scanComplete ? "这次没扫全/读取失败，归类结果不完整。" : "这次采集没有可归类的产物。"}
            </p>
          )}
          {data.departments.map((d, i) => (
            <button type="button" key={d.dept} onClick={() => setSheet({ kind: "dept", dept: d.dept })}
              aria-label={`看 ${d.dept} 产物详情`}
              className="dash-row flex min-h-[48px] w-full items-center gap-2 py-1 text-left">
              <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ background: PALETTE[i % PALETTE.length] }} />
              <span className="w-14 shrink-0 truncate text-[14px] text-[var(--text)]">{d.dept}</span>
              <span className="min-w-0 flex-1 truncate text-[13px] font-semibold text-[var(--text)]">{fmtBytes(d.bytes)}</span>
              <span className="shrink-0 text-[12px] text-[var(--dim)]">{pct(d.bytes, data.workspaceTotalBytes).toFixed(1)}% · {d.dirs.length} 个目录 · 点看</span>
            </button>
          ))}
        </div>
      </div>
      <details className="mt-2">
        <summary className="flex min-h-[48px] items-center text-[13px] font-semibold text-[var(--accent)]">归类规则（按目录名关键词，先命中先归）</summary>
        <div className="pb-2 text-[12px] leading-5 text-[var(--dim)]">
          {data.deptRules.map((r) => (
            <p key={r.dept} className="break-words">{r.dept}：{r.keywords.join("、")}</p>
          ))}
          <p>没命中的归「未归类」。</p>
        </div>
      </details>

      {/* 信息权重等级 */}
      <p className="mt-4 text-[15px] font-bold text-[var(--text)]">信息权重等级</p>
      <div className="mt-2 grid gap-2">
        {WEIGHT_META.map((w, wi) => (
          <div key={w.key} className="dash-card rounded-2xl border border-[var(--border)] bg-[var(--surface)] px-4 py-3" style={{ animationDelay: `${wi * 70}ms` }}>
            <div className="flex items-baseline gap-2">
              <span className="min-w-0 flex-1 truncate text-[15px] font-semibold text-[var(--text)]">{w.label}</span>
              <span className="shrink-0 text-[15px] font-bold text-[var(--text)]">{fmtBytes(data.weights[w.key].bytes)}</span>
              <span className="shrink-0 text-[12px] text-[var(--dim)]">{data.weights[w.key].count.toLocaleString()} 个文件</span>
            </div>
            <p className="mt-1 text-[12px] leading-5 text-[var(--dim)]">{w.desc}</p>
          </div>
        ))}
      </div>

      {/* 发令清除 */}
      <p className="mt-6 text-[15px] font-bold text-[var(--text)]">可清理</p>
      <p className="clean-total">{fmtBytes(data.weights.cleanable.bytes)}</p>
      <p className="text-[12.5px] leading-5 text-[var(--dim)]">{data.weights.cleanable.count.toLocaleString()} 个文件。</p>
      <div className="mt-2">
        {data.cleanable.items.slice(0, 8).map((i, idx, arr) => {
          const dir = i.path.includes("/") ? i.path.slice(0, i.path.lastIndexOf("/")) : "";
          const name = i.path.split("/").pop() || i.path;
          const prevDir = idx > 0 && arr[idx-1].path.includes("/") ? arr[idx-1].path.slice(0, arr[idx-1].path.lastIndexOf("/")) : "";
          return (
          <div key={i.path}>
            {dir !== prevDir && <p className="clean-dir break-all">{dir || "根目录"}</p>}
            <div className="clean-item">
              <p className="clean-name"><b className="min-w-0 break-all">{name}</b><span className="shrink-0">{fmtBytes(i.bytes)}</span></p>
              <details className="compact-detail clean-path"><summary className="flex min-h-[44px] items-center">完整路径</summary><p className="path-quiet break-all">{i.path}</p></details>
            </div>
          </div>
          );
        })}
        {data.cleanable.items.length === 0 && (
          <p className="text-[13px] text-[var(--dim)]" role="status">{data.readError || !data.scanComplete ? "这次没扫全/读取失败，可清理清单不完整，不能当作没有可清理项。" : "这次采集没找到可清理项。"}</p>
        )}
      </div>
      {data.cleanable.items.length > 8 && (
        <button type="button" onClick={() => setSheet({ kind: "cleanable" })}
          className="mt-1 min-h-[48px] w-full rounded-full border border-[var(--border)] text-[14px] font-semibold text-[var(--accent)]">
          查看可清理清单前 {data.cleanable.items.length} 项
        </button>
      )}
      {ordered ? (
        <p ref={orderedRef} tabIndex={-1} role="status" aria-live="polite" className="mt-3 rounded-2xl bg-[var(--accent-soft)] px-4 py-3 text-[14px] leading-6 text-[var(--text)]">{ordered}</p>
      ) : confirming ? (
        <div role="group" aria-label="确认发令清除" className="mt-3 rounded-2xl border border-[var(--border)] bg-[var(--surface)] px-4 py-3"
          onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); setConfirming(false); } }}>
          <p className="text-[14px] leading-6 text-[var(--text)]">
            确认发令清除可清理类共 {fmtBytes(data.weights.cleanable.bytes)}（{data.weights.cleanable.count.toLocaleString()} 个文件）？
            只清白名单垃圾，隐私和重要保留不动。确认后先核对清单再执行。
          </p>
          <div className="mt-2 flex gap-2">
            <button type="button" className="min-h-[48px] flex-1 rounded-full bg-[var(--accent)] text-[15px] font-semibold text-[var(--on-accent)]"
              onClick={() => {
                onOrder(`发令清除数据仪表盘可清理类：共 ${fmtBytes(data.weights.cleanable.bytes)}、${data.weights.cleanable.count} 个文件（采集于 ${when}）。只清白名单（缓存目录内文件、超过7天旧日志/临时文件），隐私与重要保留绝不动。执行前先跑 backend/collector/dashboard.py --clean-list 核对清单，再 --clean --yes，留日志，完成后回报释放了多少。`);
                setOrdered("已发令，等待执行。");
                setConfirming(false);
              }}>
              确认发令清除
            </button>
            <button type="button" ref={cancelConfirmRef} className="min-h-[48px] flex-1 rounded-full border border-[var(--border)] text-[15px] font-semibold text-[var(--text)]"
              onClick={() => setConfirming(false)}>
              先不清
            </button>
          </div>
        </div>
      ) : (
        <button type="button" ref={cleanTriggerRef} disabled={data.weights.cleanable.count === 0} title={data.weights.cleanable.count === 0 ? "没有可清理的东西" : undefined}
          className="mt-3 min-h-[48px] w-full rounded-full bg-[var(--accent)] text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-40"
          onClick={() => setConfirming(true)}>
          发令清除可清理类（{fmtBytes(data.weights.cleanable.bytes)}）
        </button>
      )}
      <p className="mt-3 text-[12px] leading-5 text-[var(--dim)]">
        点任意目录或部门看详情。
      </p>
      <BottomSheet open={sheet !== null}
        title={sheet?.kind === "dept" ? `${sheet.dept}的产物`
          : sheet?.kind === "workspace" ? sheet.name
          : sheet?.kind === "allWorkspaces" ? `全部 ${data.workspaces.length} 个目录`
          : "可清理清单"}
        onClose={() => setSheet(null)}>
        {sheet?.kind === "dept" && (() => {
          const d = data.departments.find((x) => x.dept === sheet.dept);
          if (!d) return <p className="text-[14px] text-[var(--dim)]">没找到这一部的记录。</p>;
          return (<div>
            <p className="text-[15px] leading-7 text-[var(--text)]">
              {d.dept}一共占 {fmtBytes(d.bytes)}，是全部产物的 {pct(d.bytes, data.workspaceTotalBytes).toFixed(1)}%，
              分在 {d.dirs.length} 个目录里。不用你管，统筹盯着；想清垃圾只清下面可清理类。
            </p>
            <div className="mt-3">
              <VirtualList ariaLabel={`${d.dept}目录`} items={d.dirs} estimateSize={48} height={360}
                getKey={(x) => x}
                renderItem={(x) => (
                  <p className="flex min-h-[48px] items-center break-all border-b border-[var(--border)]/60 px-4 text-[14px] text-[var(--text)]">{x}</p>
                )} />
            </div>
          </div>);
        })()}
        {sheet?.kind === "workspace" && (() => {
          const r = data.workspaces.find((x) => x.name === sheet.name);
          if (!r) return <p className="text-[14px] text-[var(--dim)]">没找到这个目录的记录。</p>;
          return (
            <p className="break-words text-[15px] leading-7 text-[var(--text)]">
              {r.name} 占 {fmtBytes(r.bytes)}（全部的 {pct(r.bytes, data.workspaceTotalBytes).toFixed(1)}%），
              {r.files.toLocaleString()} 个文件，归{r.dept}。
              {r.nodeModulesBytes > 1e6 ? `其中依赖包 node_modules 占 ${fmtBytes(r.nodeModulesBytes)}，删了能重装、但统筹核对后才动。` : ""}
              {r.complete ? "" : "这次没扫完，数字是下限。"}不用你管。
            </p>
          );
        })()}
        {sheet?.kind === "allWorkspaces" && (
          <VirtualList ariaLabel="全部目录" items={data.workspaces} estimateSize={64} height={480}
            getKey={(r) => r.name}
            renderItem={(r) => (
              <button type="button" onClick={() => setSheet({ kind: "workspace", name: r.name })}
                className="block min-h-[64px] w-full border-b border-[var(--border)]/60 px-4 py-2 text-left active:opacity-70">
                <span className="flex items-baseline gap-2">
                  <span className="min-w-0 flex-1 truncate text-[14px] font-semibold text-[var(--text)]">{r.name}</span>
                  <span className="text-[13px] font-semibold text-[var(--text)]">{fmtBytes(r.bytes)}</span>
                  <span className="text-[12px] text-[var(--dim)]">{pct(r.bytes, data.workspaceTotalBytes).toFixed(1)}%</span>
                </span>
                <span className="text-[12px] text-[var(--dim)]">{r.dept} · {r.files.toLocaleString()} 个文件</span>
              </button>
            )} />
        )}
        {sheet?.kind === "cleanable" && (<div>
          <p className="mb-3 text-[14px] leading-6 text-[var(--text)]">
            这里是采集时最大的前 {data.cleanable.items.length} 项，可清理共 {fmtBytes(data.weights.cleanable.bytes)}、
            {data.weights.cleanable.count.toLocaleString()} 个文件。只看不删，发令清除在下面按钮，统筹核对后才真清。
          </p>
          <VirtualList ariaLabel="可清理清单" items={data.cleanable.items} estimateSize={52} height={440}
            getKey={(i) => i.path}
            renderItem={(i) => (
              <p className="flex min-h-[52px] items-center gap-2 border-b border-[var(--border)]/60 px-4">
                <span className="min-w-0 flex-1"><span className="block break-all text-[14px] font-medium text-[var(--text)]">{i.path.split("/").pop() || i.path}</span><span className="block break-all text-[12px] leading-4 text-[var(--dim)]">{i.path}</span></span>
                <span className="shrink-0 text-[12px] font-semibold text-[var(--text)]">{fmtBytes(i.bytes)}</span>
              </p>
            )} />
        </div>)}
      </BottomSheet>

    </section>
  );
}
