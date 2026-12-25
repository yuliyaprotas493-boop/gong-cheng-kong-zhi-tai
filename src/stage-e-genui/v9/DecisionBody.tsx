import { useState } from "react";
import type { MuseV9Model } from "./shellModel";
import type { V9Decision } from "./types";

export function DecisionBody({ m, dec, inSheet = false }: { m: MuseV9Model; dec: V9Decision; inSheet?: boolean }) {
    const [reply, setReply] = useState("");
    const activeOpt = dec.options.find((o) => o.key === dec.selected) ?? dec.options[0];
    return (
      <>
        <div className="card-head">
          <div>
            <h3 className="card-title">{dec.title}</h3>
            <p className="card-desc">{dec.summary}</p>
          </div>
        </div>

        <div className="seg-control" onClick={(e) => e.stopPropagation()}>
          {dec.options.map((opt) => (
            <button
              key={opt.key}
              type="button"
              className={`seg-btn${dec.selected === opt.key ? " is-active" : ""}`}
              onClick={() =>
                m.setDecisions((prev) => prev.map((d) => (d.id === dec.id ? { ...d, selected: opt.key } : d)))
              }
            >
              {opt.key} {opt.label}
            </button>
          ))}
        </div>

        {activeOpt ? <div className="option-note">{activeOpt.note}</div> : null}

        <div className="clause-list" onClick={(e) => e.stopPropagation()}>
          {dec.clauses.map((c) => (
            <button
              key={c.id}
              type="button"
              className={`clause-row${c.keep ? "" : " is-rejected"}`}
              aria-pressed={c.keep}
              onClick={() => m.toggleClause(dec.id, c.id)}
            >
              <span className="clause-mark" aria-hidden="true" />
              <span>{c.text}</span>
            </button>
          ))}
        </div>

        {dec.kind === "question" ? (
          <textarea
            className="drawer-search"
            rows={2}
            placeholder="写下你的回复"
            value={reply}
            onClick={(e) => e.stopPropagation()}
            onChange={(e) => setReply(e.currentTarget.value)}
          />
        ) : null}

        <div className="card-actions" onClick={(e) => e.stopPropagation()}>
          <button type="button" className="btn-touch btn-ghost" onClick={() => m.holdDecision(dec)}>
            先放着
          </button>
          <button type="button" className="btn-touch btn-primary" onClick={() => { void m.commitDecision(dec, reply); }}>
            {dec.committed ? "已定" : "定下来"}
          </button>
        </div>

        {inSheet ? null : null}
      </>
    );
}
