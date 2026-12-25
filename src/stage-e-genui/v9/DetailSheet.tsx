import { useRef } from "react";
import type { MuseV9Model } from "./shellModel";
import { DecisionBody } from "./DecisionBody";

export function DetailSheet({ m }: { m: MuseV9Model }) {
  const gestureRef = useRef<{ x: number; y: number; top: number } | null>(null);
  const closeSheet = () => {
    m.setMode("idle");
    m.setSheetTarget(null);
  };
  return (
    <>
      {/* Full-Screen Sheet (Stage 3) */}
      {m.mode === "sheet" && m.sheetTarget ? (
        <section
          className="mv9-sheet"
          role="dialog"
          aria-modal="true"
          aria-label="详情"
          onTouchStart={(e) => {
            const t0 = e.touches[0];
            const body = e.currentTarget.querySelector(".mv9-sheet-body");
            gestureRef.current = { x: t0.clientX, y: t0.clientY, top: body?.scrollTop ?? 0 };
          }}
          onTouchEnd={(e) => {
            const start = gestureRef.current;
            gestureRef.current = null;
            if (!start) return;
            const t0 = e.changedTouches[0];
            const dx = t0.clientX - start.x;
            const dy = t0.clientY - start.y;
            if (dx > 70 && dx > Math.abs(dy)) closeSheet();
            else if (start.top === 0 && dy > 80 && dy > Math.abs(dx)) closeSheet();
          }}
        >
          <div className="mv9-sheet-bar" style={{ justifyContent: "center" }}>
            <span className="mv9-compact-meta">
              {m.activeSheetDecision ? "裁决详情" : m.activeSheetTask ? "任务详情" : "成果详情"}
            </span>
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
                {m.activeSheetDecision.clauses.length > 0 ? (
                  <div className="mv9-kpi">
                    <div className="mv9-kpi-val">
                      保留 {m.activeSheetDecision.clauses.filter((c) => c.keep).length}/{m.activeSheetDecision.clauses.length}
                    </div>
                    <div className="mv9-kpi-lbl">条款</div>
                  </div>
                ) : null}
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
              </article>
            ) : null}

            {m.activeSheetDel ? (
              <>
                <article className="mv9-card">
                  <h3 className="mv9-card-title">{m.activeSheetDel.title}</h3>
                  <p className="mv9-card-desc">{m.activeSheetDel.summary}</p>
                </article>
                {(m.activeSheetDel.sections ?? []).map((section) => (
                  <article key={section.title} className="mv9-card">
                    <h3 className="mv9-card-title">{section.title}</h3>
                    {section.lines.map((line) => (
                      <p key={line} className="mv9-card-desc">{line}</p>
                    ))}
                  </article>
                ))}
              </>
            ) : null}
          </div>
        </section>
      ) : null}

    </>
  );
}
