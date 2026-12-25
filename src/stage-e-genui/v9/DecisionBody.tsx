import { useState } from "react";
import type { MuseV9Model } from "./shellModel";
import type { V9Decision } from "./types";

export function DecisionBody({ m, dec, inSheet = false }: { m: MuseV9Model; dec: V9Decision; inSheet?: boolean }) {
    const [reply, setReply] = useState("");
    const activeOpt = dec.options.find((o) => o.key === dec.selected) ?? dec.options[0];
    const statusLabel = dec.committed ? "已定" : dec.held ? "搁置" : "待定";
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
              onClick={() =>
                m.setDecisions((prev) => prev.map((d) => (d.id === dec.id ? { ...d, selected: opt.key } : d)))
              }
            >
              {opt.key} {opt.label}
            </button>
          ))}
        </div>

        {activeOpt ? <div className="mv9-option-note">{activeOpt.note}</div> : null}

        <div className="mv9-clause-cluster" onClick={(e) => e.stopPropagation()}>
          {dec.clauses.map((c) => (
            <button
              key={c.id}
              type="button"
              className={`mv9-clause-pill${c.keep ? "" : " is-rejected"}`}
              aria-pressed={c.keep}
              onClick={() => m.toggleClause(dec.id, c.id)}
            >
              <span className="mv9-seal-dot" aria-hidden="true" />
              <span>{c.text}</span>
            </button>
          ))}
        </div>

        {dec.kind === "question" ? (
          <textarea
            className="mv9-search"
            rows={2}
            placeholder="写下你的回复"
            value={reply}
            onClick={(e) => e.stopPropagation()}
            onChange={(e) => setReply(e.currentTarget.value)}
          />
        ) : null}

        <div className="mv9-card-actions" onClick={(e) => e.stopPropagation()}>
          <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => m.holdDecision(dec)}>
            先放着
          </button>
          <button type="button" className="mv9-btn mv9-btn-primary" onClick={() => { void m.commitDecision(dec, reply); }}>
            {dec.committed ? "已定" : "定下来"}
          </button>
        </div>

        {inSheet ? null : null}
      </>
    );
}
