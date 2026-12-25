import type { MuseV9Model } from "./shellModel";
import { DecisionBody } from "./DecisionBody";
import type { V9Task } from "./types";

function taskSection(task: V9Task): "未完成" | "已完成" | "已结束" {
  const status = task.backendStatus ?? "";
  const label = task.statusLabel ?? "";
  if (status === "completed" || label === "已完成") return "已完成";
  if (["blocked", "rejected", "revoked_by_authority"].includes(status) || label.includes("停止") || label.includes("拒绝") || label.includes("失败")) return "已结束";
  return "未完成";
}

export function SpaceViews({ m }: { m: MuseV9Model }) {
  return (

      <main className="mv9-scroll" ref={m.scrollRef} aria-hidden={m.isMainInert || undefined}>
        {m.space === "decisions" ? (
          <>
            <div className="mv9-deck-meta">
              <span>轻点展开 · 双击全屏 · 长按引用</span>
              <span className="mv9-deck-pos">
                {m.frontIdx + 1} / {m.decisions.length}
              </span>
            </div>
            <div className={`mv9-card-list${m.decisions.length > 1 ? " is-deck" : ""}`}>
              {m.orderedDecisions.map((dec, idx) => {
                const isFront = idx === 0;
                const role = isFront ? "front" : idx === 1 ? "peek-1" : "peek-2";
                const isExpanded = isFront && m.expandedId === dec.id;
                const isBlooming = m.bloomId === dec.id;
                return (
                  <article
                    key={dec.id}
                    data-card-id={dec.id}
                    data-deck-role={m.decisions.length > 1 ? role : undefined}
                    className={`mv9-card${isExpanded ? "" : " is-collapsed"}${isBlooming ? " is-blooming" : ""}`}
                    onClick={() => {
                      if (!isFront) {
                        m.setDeckFrontId(dec.id);
                        m.setExpandedId(null);
                      } else {
                        m.handleCardTap("decision", dec.id);
                      }
                    }}
                    onTouchStart={(e) =>
                      m.startCardLongPress(e, {
                        kind: "decision",
                        id: dec.id,
                        title: dec.title,
                        sub: dec.summary,
                        inSheet: false,
                      })
                    }
                    onTouchMove={m.moveCardLongPress}
                    onTouchEnd={m.cancelPress}
                    onTouchCancel={m.cancelPress}
                    onContextMenu={(e) => {
                      e.preventDefault();
                      m.setCardCtx({
                        kind: "decision",
                        id: dec.id,
                        title: dec.title,
                        sub: dec.summary,
                        inSheet: false,
                      });
                    }}
                  >
                    {isExpanded ? (
                      <DecisionBody m={m} dec={dec} inSheet={false} />
                    ) : (
                      <div className="mv9-compact-row">
                        <div className="mv9-compact-left">
                          <span className="mv9-dot is-decision" aria-hidden="true" />
                          <span className="mv9-compact-title">{dec.title}</span>
                        </div>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          </>
        ) : null}

        {m.space === "tasks" ? (
          <div className="mv9-card-list">
            {([
              ["未完成", m.tasks.filter((task) => taskSection(task) === "未完成")],
              ["已完成", m.tasks.filter((task) => taskSection(task) === "已完成")],
              ["已结束", m.tasks.filter((task) => taskSection(task) === "已结束")],
            ] as [string, typeof m.tasks][]).map(([label, items]) =>
              items.length === 0 ? null : (
                <section key={label} className="mv9-task-section">
                  <h2 className="mv9-section-label">{label}</h2>
                  <div className="mv9-card-list">
                    {items.map((task) => {
                      const isExpanded = m.expandedId === task.id;
                      return (
                        <article
                          key={task.id}
                          data-card-id={task.id}
                          className={`mv9-card${isExpanded ? "" : " is-collapsed"}${m.bloomId === task.id ? " is-blooming" : ""}`}
                          onClick={() => {
                            m.handleCardTap("task", task.id);
                            if (task.remoteId) void m.openGoal(task.remoteId);
                          }}
                          onTouchStart={(e) =>
                            m.startCardLongPress(e, { kind: "task", id: task.id, title: task.title, sub: task.summary, inSheet: false })
                          }
                          onTouchMove={m.moveCardLongPress}
                          onTouchEnd={m.cancelPress}
                          onTouchCancel={m.cancelPress}
                          onContextMenu={(e) => {
                            e.preventDefault();
                            m.setCardCtx({ kind: "task", id: task.id, title: task.title, sub: task.summary, inSheet: false });
                          }}
                        >
                          {isExpanded ? (
                            <h3 className="mv9-card-title">{task.title}</h3>
                          ) : (
                            <div className="mv9-compact-row">
                              <div className="mv9-compact-left">
                                <span className="mv9-dot is-task" aria-hidden="true" />
                                <span className="mv9-compact-title">{task.title}</span>
                              </div>
                            </div>
                          )}
                        </article>
                      );
                    })}
                  </div>
                </section>
              ),
            )}
          </div>
        ) : null}

        {m.space === "deliverables" || m.space === "global" ? (
          <div className="mv9-card-list">
            {m.deliverables.map((del) => {
              const isExpanded = m.expandedId === del.id;
              return (
                <article
                  key={del.id}
                  data-card-id={del.id}
                  className={`mv9-card${isExpanded ? "" : " is-collapsed"}${m.bloomId === del.id ? " is-blooming" : ""}`}
                  onClick={() => m.handleCardTap("deliverable", del.id)}
                  onTouchStart={(e) =>
                    m.startCardLongPress(e, { kind: "deliverable", id: del.id, title: del.title, sub: del.summary, inSheet: false })
                  }
                  onTouchMove={m.moveCardLongPress}
                  onTouchEnd={m.cancelPress}
                  onTouchCancel={m.cancelPress}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    m.setCardCtx({ kind: "deliverable", id: del.id, title: del.title, sub: del.summary, inSheet: false });
                  }}
                >
                  {isExpanded ? (
                    <>
                      <div className="mv9-card-head">
                        <div>
                          <h3 className="mv9-card-title">{del.title}</h3>
                          {del.summary ? <p className="mv9-card-desc">{del.summary}</p> : null}
                        </div>
                      </div>
                    </>
                  ) : (
                    <div className="mv9-compact-row">
                      <div className="mv9-compact-left">
                        <span className="mv9-dot is-deliverable" aria-hidden="true" />
                        <span className="mv9-compact-title">{del.title}</span>
                      </div>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        ) : null}
      </main>

  );
}
