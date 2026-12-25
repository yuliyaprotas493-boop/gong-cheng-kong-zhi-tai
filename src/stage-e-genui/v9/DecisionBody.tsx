import type { MuseV9Model } from "./shellModel";
import type { V9Decision } from "./types";

export function DecisionBody({ m, dec, inSheet = false }: { m: MuseV9Model; dec: V9Decision; inSheet?: boolean }) {
  const { unknownIds, submittingIds, setDecisions, toggleClause, commitDecision, holdDecision } = m;
    const activeOpt = dec.options.find((o) => o.key === dec.selected) ?? dec.options[0];
    const statusLabel = dec.committed === "resolved" ? "已处理" : dec.committed ? "已定" : unknownIds.has(dec.id) ? "结果未知" : dec.held ? "本机搁置" : "待定";
    return (
      <>
        <div className="mv9-card-head">
          <div>
            <h3 className="mv9-card-title">{dec.title}</h3>
            <p className="mv9-card-desc">{dec.summary}</p>
          </div>
          <span className={`mv9-status-chip${dec.committed ? " is-done" : dec.held ? " is-hold" : ""}`}>
            {statusLabel}
          </span>
        </div>

        <div className="mv9-seg" onClick={(e) => e.stopPropagation()}>
          {dec.options.map((opt) => (
            <button
              key={opt.key}
              type="button"
              className={`mv9-seg-btn${dec.selected === opt.key ? " is-active" : ""}`}
              disabled={Boolean(dec.committed) || unknownIds.has(dec.id) || submittingIds.has(dec.id)}
              onClick={() =>
                setDecisions((prev) => prev.map((d) => (d.id === dec.id ? { ...d, selected: opt.key } : d)))
              }
            >
              {opt.key} {opt.label}
            </button>
          ))}
        </div>

        {activeOpt ? <div className="mv9-option-note">{activeOpt.note}</div> : null}

        {dec.clauses.length > 0 ? (
        <div className="mv9-clause-cluster" onClick={(e) => e.stopPropagation()}>
          {dec.clauses.map((c) => (
            <button
              key={c.id}
              type="button"
              className={`mv9-clause-pill${c.keep ? "" : " is-rejected"}`}
              aria-pressed={c.keep}
              onClick={() => toggleClause(dec.id, c.id)}
            >
              <span className="mv9-seal-dot" aria-hidden="true" />
              <span>{c.text}</span>
            </button>
          ))}
        </div>
        ) : null}

        {inSheet ? (
          <div className="mv9-process" onClick={(e) => e.stopPropagation()}>
            <div className="mv9-compact-meta">过程</div>
            <p className="mv9-card-desc">谁提出：{dec.process?.proposer ?? "暂无（后端未提供）"}</p>
            <p className="mv9-card-desc">谁反对：{dec.process?.opponents ?? "暂无（后端未提供）"}</p>
            <p className="mv9-card-desc">为什么：{dec.process?.reason ?? "暂无（后端未提供）"}</p>
            <p className="mv9-card-desc">证据：{dec.process?.evidence ?? "暂无（后端未提供）"}</p>
          </div>
        ) : null}

        <div className="mv9-card-actions" onClick={(e) => e.stopPropagation()}>
          <button type="button" className="mv9-btn mv9-btn-ghost" disabled={submittingIds.has(dec.id) || Boolean(dec.committed) || unknownIds.has(dec.id)} onClick={() => holdDecision(dec)}>
            先放着
          </button>
          <button type="button" className="mv9-btn mv9-btn-primary" disabled={submittingIds.has(dec.id) || Boolean(dec.committed) || unknownIds.has(dec.id)} onClick={() => void commitDecision(dec)}>
            {dec.committed === "resolved" ? "已处理" : dec.committed ? "已定" : unknownIds.has(dec.id) ? "结果未知 · 请刷新核对" : submittingIds.has(dec.id) ? "发送中…" : dec.selected === "A" && dec.kind === "approval" ? "定下来" : "本机搁置"}
          </button>
        </div>

        {inSheet ? null : null}
      </>
    );
}
