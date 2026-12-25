import type { MuseV9Model } from "./shellModel";
import { DecisionBody } from "./DecisionBody";

export function DetailSheet({ m }: { m: MuseV9Model }) {
  return (
    <>
      {/* Full-Screen Sheet (Stage 3) */}
      {m.mode === "sheet" && m.sheetTarget ? (
        <section className="mv9-sheet" role="dialog" aria-modal="true" aria-label="详情">
          <div className="mv9-sheet-bar">
            <button
              type="button"
              className="mv9-btn mv9-btn-ghost"
              onClick={() => {
                m.setMode("idle");
                m.setSheetTarget(null);
              }}
            >
              ‹ 返回
            </button>
            <span className="mv9-compact-meta">
              {m.activeSheetDecision ? "裁决详情" : m.activeSheetTask ? "任务详情" : "成果详情"}
            </span>
            <span style={{ width: 56 }} />
          </div>

          <div
            className="mv9-sheet-body"
            onDoubleClick={() => {
              m.setMode("idle");
              m.setSheetTarget(null);
            }}
          >
            {m.activeSheetDecision ? (
              <>
                <div className="mv9-kpi-row">
                  <div className="mv9-kpi">
                    <div className="mv9-kpi-val">{m.activeSheetDecision.selected}</div>
                    <div className="mv9-kpi-lbl">当前倾向</div>
                  </div>
                  <div className="mv9-kpi">
                    <div className="mv9-kpi-val">
                      保留 {m.activeSheetDecision.clauses.filter((c) => c.keep).length}/{m.activeSheetDecision.clauses.length}
                    </div>
                    <div className="mv9-kpi-lbl">条款</div>
                  </div>
                  <div className="mv9-kpi">
                    <div className="mv9-kpi-val">
                      {m.activeSheetDecision.committed ? "已定" : m.activeSheetDecision.held ? "搁置" : "待定"}
                    </div>
                    <div className="mv9-kpi-lbl">状态</div>
                  </div>
                </div>
                <article
                  className="mv9-card"
                  onContextMenu={(e) => {
                    e.preventDefault();
                    m.setCardCtx({
                      kind: "decision",
                      id: m.activeSheetDecision.id,
                      title: m.activeSheetDecision.title,
                      sub: m.activeSheetDecision.summary,
                      inSheet: true,
                    });
                  }}
                >
                  {<DecisionBody m={m} dec={m.activeSheetDecision} inSheet={true} />}
                </article>
              </>
            ) : null}

            {m.activeSheetTask ? (
              <article className="mv9-card">
                <h3 className="mv9-card-title">{m.activeSheetTask.title}</h3>
                <p className="mv9-card-desc">{m.activeSheetTask.summary}</p>
              </article>
            ) : null}

            {m.activeSheetDel ? (
              <article className="mv9-card">
                <h3 className="mv9-card-title">{m.activeSheetDel.title}</h3>
                <p className="mv9-card-desc">{m.activeSheetDel.summary}</p>
              </article>
            ) : null}
          </div>
        </section>
      ) : null}

    </>
  );
}
