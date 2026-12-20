// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 6759–7037 行。
import { ageText, ApprovedTabs, chatTimeLabel, contextApprovalPending, DecidedRow, type DecisionEntry, infraDecisionKey, ListMoreFooter, openGates, orcaGateDecided, parseTime, quotaAlertWindows, quotaWindowDecided, type Snapshot, TOP_CARD_INITIAL, useDecisionsCtx, useListLimit, useNow } from "./index";
import { useState } from "./externals";

// 待我定共用口径：infra 里等拍板且还没定的待办数。
export function infraWaiting(snap: Snapshot, hidden: ReadonlySet<string>): number {
  return snap.infra.todos.filter(
    (t) => t.dispatchTo === "等拍板" && !hidden.has(infraDecisionKey(t.title)),
  ).length;
}

// 待我定全站同一口径：任务拍板 + 等拍板待办 + 额度告警 + Orca 决策门，
// 已定的全部扣掉。底栏/侧栏角标、待我定页首句、任务页汇总都用这个数，
// 选一张少一张。
export function waitingDecisionCount(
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
export const EVO_KIND: Record<string, string> = {
  idea: "想法",
  verify: "验证",
  mistake: "犯错",
  correct: "纠错",
};

export function InfraFresh({ snap }: { snap: Snapshot }) {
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
export function InfraTodoSection({ snap, onGoDecision }: { snap: Snapshot; onGoDecision: () => void }) {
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
export function InfraDecisionCard({ snap }: { snap: Snapshot }) {
  const { cardHidden } = useDecisionsCtx();
  const waiting = snap.infra.todos.filter(
    (t) =>
      t.dispatchTo === "等拍板" && !cardHidden.has(infraDecisionKey(t.title)),
  );
  const list = useListLimit(waiting.length, TOP_CARD_INITIAL);
  if (waiting.length === 0) return null;
  return (
    <>
      {waiting.slice(0, list.limit).map((t) => (
        <InfraDecisionItem key={t.title} title={t.title} />
      ))}
      <ListMoreFooter label="基础设施待定" total={waiting.length} list={list} />
    </>
  );
}

export function InfraDecisionItem({ title }: { title: string }) {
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
export function EvolutionSection({ snap }: { snap: Snapshot }) {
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