import { useEffect, useRef, useState } from "react";
import "./overview-interactions.css";
import { BottomSheet } from "./BottomSheet";
// 工程控制台首页（纯呈现层）：全局数字、当前项目、需要你处理、全局输入、
// 实时研发动态。数据全走 props，不发请求、不 import App/api。

export type OverviewProject = { name: string; done: number; total: number; pct: number };
export type OverviewParallel = { title: string; owner: string; note: string; pct: number; barLabel: string; onOpen: () => void };
export type OverviewHomeProps = {
  running: number; waiting: number; done: number; total: number;
  runningPeople?: number; // 在干人数（人），与任务件数分开，不许冒充正在执行件数
  tasksNote?: string; // 任务链未接通说明；有它且 total=0 时件数显「—」不假报 0
  updatedLabel: string; // 如「最新情况 · 2分钟前更新」或未连接说明
  projects: OverviewProject[]; // 当前项目，最多显2条
  needCount: number;
  needTitle: string; // 第一件需要她处理的事标题，无则空串
  needNote: string;
  onNeed: () => void;
  chiefName: string;
  onAsk: (text: string) => void; // 全局输入提交+快捷指令
  liveRunning: boolean;
  parallel: OverviewParallel[]; // 最多3张并行小卡
  reviewCount: number; // 等验收/质量审查件数
  deliveredCount: number; // 已交付件数
  onLive: () => void; // 点实时动态标题去动态页
};

const QUICK_ASKS = [
  "检查所有项目，排需要我处理的事",
  "现在什么情况？",
  "谁卡住了？",
  "下一步做什么？",
];

const QUICK_LABELS = ["查待办", "问进度", "查卡点", "下一步"];

function useCountUp(target:number){
  const [v,setV]=useState(target); const prev=useRef(target);
  useEffect(()=>{ const from=prev.current; prev.current=target;
    if(from===target||window.matchMedia("(prefers-reduced-motion: reduce)").matches){setV(target);return;}
    const t0=performance.now(),dur=600; let raf=0;
    const tick=(t:number)=>{const k=Math.min(1,(t-t0)/dur);setV(Math.round(from+(target-from)*(1-Math.pow(1-k,3))));if(k<1)raf=requestAnimationFrame(tick);};
    raf=requestAnimationFrame(tick); return ()=>cancelAnimationFrame(raf);
  },[target]); return v;
}
const clampPct = (pct: number) => Math.max(0, Math.min(100, Number.isFinite(pct) ? pct : 0));

function ProgressBar({ pct, label }: { pct: number; label: string }) {
  const target = clampPct(pct);
  const [width,setWidth]=useState(0);
  useEffect(()=>{const id=requestAnimationFrame(()=>setWidth(target));return ()=>cancelAnimationFrame(id);},[target]);
  return (
    <div
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={target}
      aria-valuetext={target + "%"}
      className="h-2 w-full overflow-hidden rounded-full"
      style={{ background: "var(--border)" }}
    >
      <div
        className="ov-progress-fill h-full rounded-full"
        style={{ width: width + "%", background: "var(--accent)" }}
      />
    </div>
  );
}

function StepMarker({ text, active }: { text: string; active: boolean }) {
  return (
    <span
      aria-hidden="true"
      className="mt-0.5 inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-[12px] leading-none"
      style={{
        color: active ? "var(--on-accent)" : "var(--dim)",
        background: active ? "var(--accent)" : "var(--surface-alt)",
        border: "1px solid var(--border)",
      }}
    >
      {text}
    </span>
  );
}

export function OverviewHome(props: OverviewHomeProps) {
  const {
    running, waiting, done, total, runningPeople = 0, tasksNote = "",
    updatedLabel, projects,
    needCount, needTitle, needNote, onNeed,
    onAsk,
    liveRunning, parallel,
    reviewCount, deliveredCount, onLive,
  } = props;

  const [quickMore, setQuickMore] = useState(false);
  const shownProjects = projects.slice(0, 2);
  const shownParallel = parallel.slice(0, 3);
  const runN=useCountUp(running), waitN=useCountUp(waiting), doneN=useCountUp(done);
  const tasksUnwired = !!tasksNote && total === 0;

  return (
    <div className="overview-compact w-full min-w-0 max-w-full space-y-2 text-[var(--text)]">
      {/* 1. 统计条（施工01）：三列等宽、数字上名称下、整区76-90px，不堆小卡 */}
      <section className="ov-stats ov-card-in w-full min-w-0 rounded-[16px] px-4 py-2.5"
        style={{ background: "var(--surface)", border: "1px solid var(--border)" }}>
        {/* 未接数据时 updatedLabel 带空状态说明，须换行看全，不单行截断 */}
        <p className="break-words text-[12px] leading-4" style={{ color: "var(--faint)" }}>{updatedLabel}</p>
        <div className="mt-1 grid min-w-0 grid-cols-3">
          <div className="min-w-0 text-center">
            <div className="text-[24px] font-bold leading-7 tabular-nums">{tasksUnwired ? "—" : runN}</div>
            <div className="text-[12px] leading-4" style={{ color: "var(--dim)" }}>{tasksUnwired ? "任务未接通" : "正在执行的任务"}</div>
          </div>
          <button type="button" onClick={onNeed}
            aria-label={"等待决定 " + waiting + " 件，查看需要你处理的事"}
            className="ov-press min-h-[44px] min-w-0 text-center">
            <div className="text-[24px] font-bold leading-7 tabular-nums" style={{ color: waiting > 0 ? "var(--accent)" : "var(--text)" }}>{waitN}</div>
            <div className="text-[12px] font-medium leading-4" style={{ color: waiting > 0 ? "var(--accent)" : "var(--dim)" }}>等待决定</div>
          </button>
          <div className="min-w-0 text-center">
            <div className="text-[24px] font-bold leading-7 tabular-nums">{tasksUnwired ? "—" : doneN}</div>
            <div className="text-[12px] leading-4" style={{ color: "var(--dim)" }}>{tasksUnwired ? "完成数未接通" : `已经完成 · 共${total}件`}</div>
          </div>
        </div>
        {(tasksNote || runningPeople > 0) && (
          <p role="status" className="mt-1 break-words text-center text-[12px] leading-4" style={{ color: "var(--dim)" }}>
            {runningPeople} 人在干活（这是人数，不是任务件数）{tasksNote ? ` · ${tasksNote}` : ""}
          </p>
        )}
      </section>

      <details className="wx-overview-details">
        <summary className="wx-overview-summary ov-press"><span>工作情况与快捷指令</span><span className="compact-meta">{tasksUnwired ? "任务未接通" : `${done}/${total} 件`} · {needCount} 件待处理</span></summary>
        <div className="space-y-2 pt-2">
      {/* 2. 当前项目（施工01）：一行一个项目 名称|进度条|百分比，完成数同行 */}
      <section className="w-full min-w-0 rounded-[16px] px-4 py-2.5"
        style={{ background: "var(--surface)", border: "1px solid var(--border)" }}>
        {shownProjects.length === 0 ? (
          <p className="text-[13px]" style={{ color: "var(--dim)" }}>当前项目：还没有登记进度</p>
        ) : shownProjects.map((p, i) => (
          <div key={p.name + "-" + i} className="flex min-h-[32px] min-w-0 items-center gap-3">
            <span className="one-line w-[88px] shrink-0 text-[14px] font-medium" title={p.name}>{p.name}</span>
            <span className="min-w-0 flex-1"><ProgressBar pct={p.pct} label={p.name + " 进度 " + clampPct(p.pct) + "%"} /></span>
            <span className="shrink-0 text-[13px] font-semibold tabular-nums" style={{ color: "var(--accent)" }}>{clampPct(p.pct)}%</span>
            <span className="shrink-0 text-[12px] tabular-nums" style={{ color: "var(--dim)" }}>{p.done}/{p.total}件</span>
          </div>
        ))}
      </section>

      {/* 3. 需要你处理 */}
      {needCount > 0 ? (
        <button
          type="button"
          onClick={onNeed}
          aria-label={"需要你处理 " + needCount + " 件：" + needTitle + (needNote ? "。" + needNote : "")}
          className="ov-press ov-need-pulse flex min-h-[56px] w-full min-w-0 items-center gap-3 rounded-[16px] px-4 py-2.5 text-left"
          style={{ background: "var(--accent-soft)", border: "1px solid var(--accent)" }}
        >
          <div className="min-w-0 flex-1">
            <div className="one-line text-[15px] font-semibold" title={needTitle}>
              <span className="text-[12px] font-semibold" style={{ color: "var(--accent)" }}>需要你处理 {needCount} 件 · </span>
              {needTitle}
            </div>
            {needNote ? (
              <p className="one-line mt-0.5 text-[13px]" title={needNote} style={{ color: "var(--dim)" }}>{needNote}</p>
            ) : null}
          </div>
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" aria-hidden="true" className="shrink-0" style={{ color: "var(--accent)" }}>
            <path d="M9 6l6 6-6 6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </button>
      ) : (
        <button
          type="button"
          onClick={onNeed}
          aria-label="需要你处理：现在没有，统筹自己推进"
          className="ov-press flex min-h-[48px] w-full min-w-0 items-center rounded-[20px] px-4 py-2 text-left text-[13px]"
          style={{ background: "var(--surface)", border: "1px solid var(--border)", color: "var(--dim)" }}
        >
          需要你处理：现在没有，统筹自己推进
        </button>
      )}

      {/* 4. 快捷指令一行横滑；输入只留底部胶囊一个，不重复 */}
      <div className="micro-quickbar" role="group" aria-label="快捷指令">
        {QUICK_ASKS.map((q, i) => (
          <button key={q} type="button" aria-label={q} title={q} onClick={() => onAsk(q)} className={`micro-quickitem ${i === 3 ? "micro-quick-secondary" : ""}`}>
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              {i === 0 ? <><rect x="5" y="3" width="14" height="18" rx="2"/><path d="m8 12 2 2 5-5"/></> : i === 1 ? <><path d="M3 19h18M5 15l5-5 4 3 5-8"/><path d="M15 5h4v4"/></> : i === 2 ? <><circle cx="10.5" cy="10.5" r="5.5"/><path d="m15 15 5 5M10.5 8v3"/></> : <><path d="M5 12h14m-5-5 5 5-5 5"/></>}
            </svg>
            <span>{QUICK_LABELS[i]}</span>
          </button>
        ))}
        <button type="button" className="micro-quickitem micro-quick-overflow" aria-label="更多快捷指令" aria-haspopup="dialog" aria-expanded={quickMore} onClick={() => setQuickMore(true)}>
          <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/></svg><span>更多</span>
        </button>
      </div>
      <BottomSheet open={quickMore} title="快捷指令" onClose={() => setQuickMore(false)}>
        <button type="button" className="micro-sheet-row ov-press" onClick={() => {setQuickMore(false);onAsk(QUICK_ASKS[3]);}}>下一步做什么？<span aria-hidden="true">›</span></button>
      </BottomSheet>

      {/* 5. 实时研发动态 */}
      <details className="ov-details w-full min-w-0 rounded-[16px] px-4 py-1"
        style={{ background: "var(--surface)", border: "1px solid var(--border)" }}>
        <summary className="ov-press flex min-h-[48px] cursor-pointer items-center justify-between gap-3 text-left">
          <span className="one-line min-w-0 text-[13px]" style={{ color: "var(--dim)" }}>
            实时动态 · {liveRunning ? "运行中" : "没在跑"}{tasksUnwired ? " · 任务件数未接通" : ` · 并行${parallel.length}件 · 等验收${reviewCount}件 · 已交付${deliveredCount}件`}
          </span>
          <span aria-hidden="true" className="ov-chevron" style={{ color: "var(--faint)" }}>▾</span>
        </summary>
        <button
          type="button"
          onClick={onLive}
          aria-label={`实时研发动态：${liveRunning ? "运行中" : "现在没在跑"}`}
          className="ov-press flex min-h-[48px] w-full min-w-0 items-center justify-between gap-3 text-left"
        >
          <span className="min-w-0 text-[14px] font-semibold">实时研发动态</span>
          <span className="flex shrink-0 items-center gap-1.5 text-[12px]" style={{ color: liveRunning ? "var(--green)" : "var(--dim)" }}>
            {liveRunning ? (
              <>
                <span
                  aria-hidden="true"
                  className="live-dot inline-block h-2 w-2 rounded-full"
                  style={{ background: "var(--green)" }}
                />
                运行中
              </>
            ) : (
              "现在没在跑"
            )}
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true" style={{ color: "var(--dim)" }}>
              <path d="M9 6l6 6-6 6" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </span>
        </button>

        <div className="mt-2 space-y-4">
          {/* 步骤一：任务分解 */}
          <div className="flex min-w-0 items-start gap-2.5">
            <StepMarker text={parallel.length > 0 ? "✓" : "●"} active={parallel.length > 0} />
            <div className="min-w-0 flex-1">
              <p className="break-words text-[14px] font-medium">总指挥完成任务分解</p>
              <p className="mt-0.5 break-words text-[12px]" style={{ color: "var(--dim)" }}>
                {parallel.length > 0
                  ? "已拆成 " + parallel.length + " 件并行推进"
                  : "现在没有并行推进的事"}
              </p>
            </div>
          </div>

          {/* 步骤二：并行执行小卡 */}
          <div className="flex min-w-0 items-start gap-2.5">
            <StepMarker text={parallel.length > 0 ? "●" : "○"} active={false} />
            <div className="min-w-0 flex-1">
              <p className="break-words text-[14px] font-medium">并行执行</p>
              {shownParallel.length === 0 ? (
                <p className="mt-1 break-words text-[13px]" style={{ color: "var(--dim)" }}>
                  现在没有正在并行执行的事
                </p>
              ) : (
                <div className="mt-2 grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-3">
                  {shownParallel.map((item, i) => (
                    <button
                      key={item.title + "-" + i}
                      type="button"
                      onClick={item.onOpen}
                      aria-label={item.title + (item.owner ? "，" + item.owner : "") + (item.note ? "，" + item.note : "") + "，进度 " + clampPct(item.pct) + "%" + (item.barLabel ? "。" + item.barLabel : "")}
                      className="ov-parallel-card min-h-[48px] w-full min-w-0 rounded-[16px] p-3 text-left"
                      style={{ background: "var(--surface-alt)", border: "1px solid var(--border)" }}
                    >
                      <div className="flex min-w-0 items-start justify-between gap-2">
                        <span className="ov-break min-w-0 flex-1 break-words text-[14px] font-semibold">{item.title}</span>
                        <span className="shrink-0 text-[12px] font-semibold tabular-nums" style={{ color: "var(--accent)" }}>
                          {clampPct(item.pct)}%
                        </span>
                      </div>
                      <div className="mt-1 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 text-[12px]">
                        <span className="ov-break break-words" style={{ color: "var(--dim)" }}>{item.owner}</span>
                        {item.note ? (
                          <span className="ov-break break-words" style={{ color: "var(--faint)" }}>{item.note}</span>
                        ) : null}
                      </div>
                      <div className="mt-2">
                        <span aria-hidden="true" className="block"><ProgressBar pct={item.pct} label={item.title + " 进度 " + clampPct(item.pct) + "%"} /></span>
                      </div>
                      {item.barLabel ? (
                        <p className="ov-break mt-1.5 break-words text-[12px]" style={{ color: "var(--dim)" }}>{item.barLabel}</p>
                      ) : null}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* 步骤三：质量审查 */}
          <div className="flex min-w-0 items-start gap-2.5">
            <StepMarker text={reviewCount > 0 ? "●" : "✓"} active={reviewCount === 0} />
            <div className="min-w-0 flex-1">
              <p className="break-words text-[14px] font-medium">确定质量审查</p>
              <p className="mt-0.5 break-words text-[12px]" style={{ color: reviewCount > 0 ? "var(--amber)" : "var(--dim)" }}>
                {reviewCount > 0
                  ? reviewCount + " 件等验收，审完才算交"
                  : "现在没有等验收的"}
              </p>
            </div>
          </div>

          {/* 步骤四：最终成果交付 */}
          <div className="flex min-w-0 items-start gap-2.5">
            <StepMarker text={deliveredCount > 0 ? "✓" : "○"} active={deliveredCount > 0} />
            <div className="min-w-0 flex-1">
              <p className="break-words text-[14px] font-medium">最终成果交付</p>
              <p className="mt-0.5 break-words text-[12px]" style={{ color: deliveredCount > 0 ? "var(--green)" : "var(--dim)" }}>
                {deliveredCount > 0
                  ? "已经交付 " + deliveredCount + " 件"
                  : "还没有交付记录"}
              </p>
            </div>
          </div>
        </div>
      </details>
        </div>
      </details>
    </div>
  );
}
