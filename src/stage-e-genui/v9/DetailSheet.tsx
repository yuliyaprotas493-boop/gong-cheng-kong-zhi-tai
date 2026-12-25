import type { MuseV9Model } from "./shellModel";
import { DecisionBody } from "./DecisionBody";

export function DetailSheet({ m }: { m: MuseV9Model }) {
  const { mode, setMode, setSpace, unknownIds, sheetTarget, setSheetTarget, showToast, activeSheetDecision, activeSheetTask, activeSheetDel, setCardCtx, onIntent } = m;
  return (
    <>
      {mode === "sheet" && sheetTarget ? (
        <section className="mv9-sheet" role="dialog" aria-modal="true" aria-label="详情">
          <div className="mv9-sheet-bar">
            <button
              type="button"
              className="mv9-btn mv9-btn-ghost"
              onClick={() => {
                setMode("idle");
                setSheetTarget(null);
              }}
            >
              ‹ 返回
            </button>
            <span className="mv9-compact-meta">
              {activeSheetDecision ? "裁决详情" : activeSheetTask ? "任务详情" : "成果详情"}
            </span>
            <span style={{ width: 56 }} />
          </div>

          <div
            className="mv9-sheet-body"
            onDoubleClick={() => {
              setMode("idle");
              setSheetTarget(null);
            }}
          >
            {activeSheetDecision ? (
              <>
                <div className="mv9-kpi-row">
                  <div className="mv9-kpi">
                    <div className="mv9-kpi-val">{activeSheetDecision.selected}</div>
                    <div className="mv9-kpi-lbl">当前倾向</div>
                  </div>
                  <div className="mv9-kpi">
                    <div className="mv9-kpi-val">{activeSheetDecision.kind === "approval" ? "审批" : "提问"}</div>
                    <div className="mv9-kpi-lbl">类型</div>
                  </div>
                  <div className="mv9-kpi">
                    <div className="mv9-kpi-val">
                      {activeSheetDecision.committed === "resolved" ? "已处理" : activeSheetDecision.committed ? "已定" : unknownIds.has(activeSheetDecision.id) ? "结果未知" : activeSheetDecision.held ? "本机搁置" : "待定"}
                    </div>
                    <div className="mv9-kpi-lbl">状态</div>
                  </div>
                </div>
                <article
                  className="mv9-card"
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setCardCtx({
                      kind: "decision",
                      id: activeSheetDecision.id,
                      title: activeSheetDecision.title,
                      sub: activeSheetDecision.summary,
                      inSheet: true,
                    });
                  }}
                >
                  <DecisionBody m={m} dec={activeSheetDecision} inSheet />
                </article>
              </>
            ) : null}

            {activeSheetTask ? (
              <article className="mv9-card">
                <h3 className="mv9-card-title">{activeSheetTask.title}</h3>
                <p className="mv9-card-desc">{activeSheetTask.summary}</p>
                {activeSheetTask.remoteId && onIntent ? (
                  <div className="mv9-card-actions">
                    <button type="button" className="mv9-btn mv9-btn-primary" onClick={() => { void onIntent(`goal.open:${activeSheetTask.remoteId}`).then((r) => { showToast(r.message); if (r.status === "confirmed") { setMode("idle"); setSheetTarget(null); setSpace("decisions"); } }).catch(() => showToast("打开现场失败")); }}>打开现场</button>
                  </div>
                ) : null}
              </article>
            ) : null}

            {activeSheetDel ? (
              <article className="mv9-card">
                <h3 className="mv9-card-title">{activeSheetDel.title}</h3>
                <p className="mv9-card-desc">{activeSheetDel.summary}</p>
              </article>
            ) : null}
          </div>
        </section>
      ) : null}
    </>
  );
}
