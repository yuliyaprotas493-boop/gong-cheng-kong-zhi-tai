import type { MuseV9Model } from "./shellModel";
import type { V9Space } from "./types";
import { DecisionBody } from "./DecisionBody";

export function SpaceViews({ m }: { m: MuseV9Model }) {
  const { adapted, space, setSpace, localState, unknownIds, connectKey, setConnectKey, persistLocal, decisions, tasks, deliverables, expandedId, setExpandedId, bloomId, setDeckFrontId, showToast, orderedDecisions, frontIdx, pendingCount, scrollRef, setCardCtx, cancelPress, startCardLongPress, moveCardLongPress, handleCardTap, onIntent, onConnect, view, isMainInert } = m;
  return (
      <main className="mv9-scroll" ref={scrollRef} aria-hidden={isMainInert || undefined}>
        {!adapted.isLiveBackend ? (
          <article className="mv9-card">
            <h3 className="mv9-card-title">未连接</h3>
            <p className="mv9-card-desc">{adapted.connectionLabel}。下面没有数据，不会拿示例充数。输入连接密钥后看真实状态。</p>
            {onConnect ? (
              <form onSubmit={(e) => { e.preventDefault(); void onConnect(connectKey.trim()); setConnectKey(""); }}>
                <input type="password" autoComplete="off" className="mv9-search" placeholder="输入连接密钥" value={connectKey} onChange={(e) => setConnectKey(e.currentTarget.value)} />
                <div className="mv9-card-actions"><button type="submit" className="mv9-btn mv9-btn-primary">连接</button></div>
              </form>
            ) : null}
          </article>
        ) : null}

        {space === "home" ? (
          <div className="mv9-card-list">
            {([
              ["decisions", "待拍板", !adapted.isLiveBackend ? "未连接，暂无数据" : view ? `${pendingCount} 项等你定，点进去看过程再拍板` : "先在任务里打开一个现场"],
              ["tasks", "任务", adapted.isLiveBackend ? `${tasks.length} 项` : "未连接，暂无数据"],
              ["deliverables", "成果", adapted.isLiveBackend ? `${deliverables.length} 项` : "未连接，暂无数据"],
              ["global", "全局", adapted.isLiveBackend ? adapted.connectionLabel : "未连接"],
            ] as [V9Space, string, string][]).map(([target, title, sub]) => (
              <article key={target} className="mv9-card is-collapsed" onClick={() => { setSpace(target); setExpandedId(null); }}>
                <div className="mv9-compact-row">
                  <span className="mv9-compact-title">{title}</span>
                  <span className="mv9-compact-meta">{sub}</span>
                </div>
              </article>
            ))}
          </div>
        ) : null}

        {space === "decisions" ? (
          <>
            {decisions.length === 0 ? <p className="mv9-card-desc">{!adapted.isLiveBackend ? "未连接，暂无数据。" : view ? "暂无待拍板事项。" : "先在任务里打开一个现场。"}</p> : null}
            <div className="mv9-deck-meta">
              <span>轻点展开 · 双击全屏 · 长按引用</span>
              <span className="mv9-deck-pos">
                {decisions.length === 0 ? "0 / 0" : `${frontIdx + 1} / ${decisions.length}`}
              </span>
            </div>
            <div className={`mv9-card-list${decisions.length > 1 ? " is-deck" : ""}`}>
              {orderedDecisions.map((dec, idx) => {
                const isFront = idx === 0;
                const role = isFront ? "front" : idx === 1 ? "peek-1" : "peek-2";
                const isExpanded = isFront && expandedId === dec.id;
                const isBlooming = bloomId === dec.id;
                const statusLabel = dec.committed === "resolved" ? "已处理" : dec.committed ? "已定" : unknownIds.has(dec.id) ? "结果未知" : dec.held ? "本机搁置" : "待定";
                return (
                  <article
                    key={dec.id}
                    data-card-id={dec.id}
                    data-deck-role={decisions.length > 1 ? role : undefined}
                    className={`mv9-card${isExpanded ? "" : " is-collapsed"}${isBlooming ? " is-blooming" : ""}`}
                    onClick={() => {
                      if (!isFront) {
                        setDeckFrontId(dec.id);
                        setExpandedId(null);
                      } else {
                        handleCardTap("decision", dec.id);
                      }
                    }}
                    onTouchStart={(e) =>
                      startCardLongPress(e, {
                        kind: "decision",
                        id: dec.id,
                        title: dec.title,
                        sub: dec.summary,
                        inSheet: false,
                      })
                    }
                    onTouchMove={moveCardLongPress}
                    onTouchEnd={cancelPress}
                    onTouchCancel={cancelPress}
                    onContextMenu={(e) => {
                      e.preventDefault();
                      setCardCtx({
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
                        <span className="mv9-compact-meta">{statusLabel}</span>
                      </div>
                    )}
                  </article>
                );
              })}
            </div>
          </>
        ) : null}

        {space === "tasks" ? (
          <div className="mv9-card-list">
            {localState.quickNotes.length > 0 ? (
              <>
                <p className="mv9-card-desc">本机草稿 · 未同步后端（{localState.quickNotes.length} 条）</p>
                {localState.quickNotes.map((note) => (
                  <article key={note.id} className="mv9-card is-collapsed">
                    <div className="mv9-compact-row">
                      <span className="mv9-compact-title">{note.title}</span>
                      <span className="mv9-compact-meta">{note.timeBadge ?? "本机草稿"}</span>
                      <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => { const ok = persistLocal((prev) => ({ ...prev, quickNotes: prev.quickNotes.filter((n) => n.id !== note.id) })); if (!ok) showToast("本机存储不可用，删除没存住"); }}>删</button>
                    </div>
                  </article>
                ))}
              </>
            ) : null}
            {tasks.length === 0 ? <p className="mv9-card-desc">{adapted.isLiveBackend ? "暂无任务。" : "未连接，暂无数据。"}</p> : null}
            {tasks.map((task) => {
              const isExpanded = expandedId === task.id;
              return (
                <article
                  key={task.id}
                  data-card-id={task.id}
                  className={`mv9-card${isExpanded ? "" : " is-collapsed"}${bloomId === task.id ? " is-blooming" : ""}`}
                  onClick={() => handleCardTap("task", task.id)}
                  onTouchStart={(e) =>
                    startCardLongPress(e, { kind: "task", id: task.id, title: task.title, sub: task.summary, inSheet: false })
                  }
                  onTouchMove={moveCardLongPress}
                  onTouchEnd={cancelPress}
                  onTouchCancel={cancelPress}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setCardCtx({ kind: "task", id: task.id, title: task.title, sub: task.summary, inSheet: false });
                  }}
                >
                  {isExpanded ? (
                    <>
                      <div className="mv9-card-head">
                        <div>
                          <h3 className="mv9-card-title">{task.title}</h3>
                          <p className="mv9-card-desc">{task.summary}</p>
                        </div>
                        <span className={`mv9-status-chip${task.status === "done" ? " is-done" : ""}`}>
                          {task.progress !== undefined ? `${task.progress}%` : task.statusLabel ?? ""}
                        </span>
                      </div>
                      <div className="mv9-compact-meta">{task.due ?? "待排期"}</div>
                      {task.remoteId && onIntent ? (
                        <div className="mv9-card-actions" onClick={(e) => e.stopPropagation()}>
                          <button type="button" className="mv9-btn mv9-btn-primary" onClick={() => { void onIntent(`goal.open:${task.remoteId}`).then((r) => { showToast(r.message); if (r.status === "confirmed") setSpace("decisions"); }).catch(() => showToast("打开现场失败")); }}>打开现场</button>
                        </div>
                      ) : null}
                    </>
                  ) : (
                    <div className="mv9-compact-row">
                      <div className="mv9-compact-left">
                        <span className="mv9-dot is-task" aria-hidden="true" />
                        <span className="mv9-compact-title">{task.title}</span>
                      </div>
                      <span className="mv9-compact-meta">{task.progress !== undefined ? `${task.progress}%` : task.statusLabel ?? ""}</span>
                    </div>
                  )}
                </article>
              );
            })}
          </div>
        ) : null}

        {space === "global" ? (
          <div className="mv9-card-list">
            <article className="mv9-card">
              <h3 className="mv9-card-title">连接状态</h3>
              <p className="mv9-card-desc">{adapted.isLiveBackend ? adapted.connectionLabel : "未连接，暂无数据。"}</p>
              <p className="mv9-card-desc">待拍板 {adapted.isLiveBackend ? pendingCount : "—"} · 任务 {adapted.isLiveBackend ? tasks.length : "—"} · 成果 {adapted.isLiveBackend ? deliverables.length : "—"}</p>
              <div className="mv9-card-actions">
                <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => setSpace("decisions")}>待拍板</button>
                <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => setSpace("tasks")}>任务</button>
                <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => setSpace("deliverables")}>成果</button>
                {onIntent ? <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => { void onIntent("workspace.refresh").then((r) => showToast(r.message)).catch(() => showToast("刷新失败")); }}>刷新核对</button> : null}
              </div>
            </article>
          </div>
        ) : null}

        {space === "deliverables" ? (
          <div className="mv9-card-list">
            {deliverables.length === 0 ? <p className="mv9-card-desc">{adapted.isLiveBackend ? "暂无成果。先在任务里打开一个现场。" : "未连接，暂无数据。"}</p> : null}
            {deliverables.map((del) => {
              const isExpanded = expandedId === del.id;
              return (
                <article
                  key={del.id}
                  data-card-id={del.id}
                  className={`mv9-card${isExpanded ? "" : " is-collapsed"}${bloomId === del.id ? " is-blooming" : ""}`}
                  onClick={() => handleCardTap("deliverable", del.id)}
                  onTouchStart={(e) =>
                    startCardLongPress(e, { kind: "deliverable", id: del.id, title: del.title, sub: del.summary, inSheet: false })
                  }
                  onTouchMove={moveCardLongPress}
                  onTouchEnd={cancelPress}
                  onTouchCancel={cancelPress}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setCardCtx({ kind: "deliverable", id: del.id, title: del.title, sub: del.summary, inSheet: false });
                  }}
                >
                  {isExpanded ? (
                    <>
                      <div className="mv9-card-head">
                        <div>
                          <h3 className="mv9-card-title">{del.title}</h3>
                          {del.lines?.length ? null : <p className="mv9-card-desc">{del.summary}</p>}
                        </div>
                        <span className="mv9-status-chip is-done">{del.metric}</span>
                      </div>
                      {del.lines?.length ? (
                        <div className="mv9-process">
                          {del.lines.map((line) => <p key={line} className="mv9-card-desc">{line}</p>)}
                        </div>
                      ) : null}
                    </>
                  ) : (
                    <div className="mv9-compact-row">
                      <div className="mv9-compact-left">
                        <span className="mv9-dot is-deliverable" aria-hidden="true" />
                        <span className="mv9-compact-title">{del.title}</span>
                      </div>
                      <span className="mv9-compact-meta">{del.metric}</span>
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
