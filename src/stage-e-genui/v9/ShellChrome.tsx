import { useState } from "react";
import type { MuseV9Model } from "./shellModel";
import type { V9Density, V9Space, V9Theme } from "./types";
import { SPACE_LABELS } from "./shellLabels";
import { defaultV9Prefs } from "./storage";

export function ShellChrome({ m }: { m: MuseV9Model }) {
  const [connectKey, setConnectKey] = useState("");
  return (
    <>
      <header className="app-header" aria-hidden={m.isMainInert || undefined}>
        <div className="header-left">
          <h1 className="header-title">{SPACE_LABELS[m.space]}</h1>
          <span className="header-sub">
            {m.space === "decisions"
              ? `${m.pendingCount} 项待定`
              : m.space === "tasks"
                ? `${m.tasks.length} 项`
                : `${m.deliverables.length} 项`}
          </span>
        </div>
      </header>

      {/* Bottom dock: direct children so the left trigger can rise above the scrim */}
      {m.mode === "idle" || m.mode === "wheel" ? (
        <>
          <button
            type="button"
            className="dock-item dock-left"
            aria-label="打开快捷轮盘"
            aria-expanded={m.mode === "wheel"}
            onClick={() => m.setMode(m.mode === "wheel" ? "idle" : "wheel")}
          >
            <span className="dock-left-icon">
              {m.mode === "wheel" ? (
                <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><path d="M6 6l12 12" /><path d="M18 6L6 18" /></svg>
              ) : (
                <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round">
                  <circle cx="12" cy="12" r="8" /><circle cx="12" cy="12" r="2.2" fill="currentColor" stroke="none" />
                </svg>
              )}
            </span>
            <span className="dock-left-badge" aria-hidden="true" />
          </button>
          <button type="button" className="dock-item dock-center" aria-label="记一件事" onClick={() => m.setMode("input")}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.1" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14" /><path d="M5 12h14" /></svg>
            <span>记一件事…</span>
          </button>
          <button
            type="button"
            className="dock-item dock-right"
            aria-label="菜单与对话"
            onClick={() => m.setMode("drawer")}
            onContextMenu={(e) => {
              e.preventDefault();
              m.enterAiBook(m.space);
            }}
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round"><path d="M4 7h16" /><path d="M4 12h12" /><path d="M4 17h16" /></svg>
          </button>
        </>
      ) : null}

      {/* Bottom-left 1/4 circle wheel */}
      {m.mode === "wheel" ? (
        <>
          <div className="scrim" onClick={() => m.setMode("idle")} />
          <div className="wheel-layer" role="dialog" aria-modal="true" aria-label="快捷导航轮盘">
            <div className="wheel-arc" />
            {([
              ["decisions", 0],
              ["tasks", 1],
              ["deliverables", 2],
              ["global", 3],
            ] as [V9Space, number][]).map(([sKey, idx]) => (
              <button
                key={sKey}
                type="button"
                className={`wheel-node${m.space === sKey ? " is-current" : ""}`}
                data-idx={idx}
                onClick={() => {
                  m.setSpace(sKey);
                  m.setExpandedId(null);
                  m.setMode("idle");
                }}
              >
                {sKey === "decisions" ? (
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 3v18" /><path d="m5 8 7-5 7 5" /><path d="M4 14l3-6 3 6a3 3 0 0 1-6 0Z" /><path d="M14 14l3-6 3 6a3 3 0 0 1-6 0Z" /></svg>
                ) : sKey === "tasks" ? (
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><rect x="4" y="4" width="16" height="16" rx="4" /><path d="m9 12 2 2 4-4" /></svg>
                ) : sKey === "deliverables" ? (
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8Z" /><path d="M14 3v5h5" /><path d="M9 13h6" /><path d="M9 17h4" /></svg>
                ) : (
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="9" /><path d="M3 12h18" /><path d="M12 3a14 14 0 0 1 0 18" /><path d="M12 3a14 14 0 0 0 0 18" /></svg>
                )}
                <span>{SPACE_LABELS[sKey]}</span>
              </button>
            ))}
          </div>
        </>
      ) : null}

      {/* Quick Input Sheet */}
      {m.mode === "input" ? (
        <>
        <div className="scrim" onClick={() => m.setMode("idle")} />
          <form
            className="input-sheet"
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault();
              m.submitQuickInput();
            }}
          >
            <input
              type="text"
              autoFocus
              className="drawer-search"
              placeholder="例如：明天下午 复核合同"
              value={m.quickText}
              onChange={(e) => m.setQuickText(e.currentTarget.value)}
            />
            <div className="card-actions" style={{ marginTop: 12 }}>
              <button type="button" className="btn-touch btn-ghost" onClick={() => m.setMode("idle")}>
                取消
              </button>
              <button type="submit" className="btn-touch btn-primary">
                记下
              </button>
            </div>
          </form>
        </>
      ) : null}

      {/* Utility Drawer */}
      {m.mode === "drawer" ? (
        <div className="scrim" onClick={() => m.setMode("idle")}>
          <aside className="drawer" onClick={(e) => e.stopPropagation()} aria-label="工具抽屉">
            <div className="drawer-head">
              <span className="drawer-brand">Muse 工作台</span>
            </div>

            <div className="drawer-search-wrap">
              <svg className="drawer-search-icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round"><circle cx="11" cy="11" r="7" /><path d="m20 20-3.5-3.5" /></svg>
              <input
                type="search"
                className="drawer-search"
                placeholder="搜索裁决、任务、成果…"
                value={m.drawerQuery}
                onChange={(e) => m.setDrawerQuery(e.currentTarget.value)}
              />
            </div>

            <button
              type="button"
              className="btn-primary is-blue"
              style={{ width: "100%", minHeight: 42 }}
              onClick={() => m.enterAiBook(m.space)}
            >
              打开对话 · 创作 · 脉络
            </button>

            {m.normQuery ? (
              <div className="view-panel is-active">
                {m.searchMatches.length > 0 ? (
                  m.searchMatches.map((item) => (
                    <button
                      key={`${item.kind}-${item.id}`}
                      type="button"
                      className="card-ctx-item"
                      onClick={() => {
                        m.setSpace(item.space);
                        m.setExpandedId(item.id);
                        m.setMode("idle");
                      }}
                    >
                      <span>{item.title}</span>
                    </button>
                  ))
                ) : (
                  <p className="card-desc">无匹配项</p>
                )}
              </div>
            ) : null}

            <div className="v9-drawer-prefs" style={{ marginTop: "auto" }}>
              <div className="v9-pref-row">
              <span className="v9-pref-label">主题</span>
              <div className="v9-pref-pills">
                {([["light", "浅色"], ["dark", "深色"], ["paper", "暖纸"]] as [V9Theme, string][]).map(([val, lbl]) => (
                  <button
                    key={val}
                    type="button"
                    className={`v9-pref-btn${m.prefs.theme === val ? " is-active" : ""}`}
                    onClick={() => m.setPrefs((p) => ({ ...p, theme: val }))}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
              </div>
              <div className="v9-pref-row">
              <span className="v9-pref-label">密度</span>
              <div className="v9-pref-pills">
                {([["comfortable", "舒展"], ["compact", "紧凑"]] as [V9Density, string][]).map(([val, lbl]) => (
                  <button
                    key={val}
                    type="button"
                    className={`v9-pref-btn${m.prefs.density === val ? " is-active" : ""}`}
                    onClick={() => m.setPrefs((p) => ({ ...p, density: val }))}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
              </div>
              </div>
              <div className="drawer-footer">
              <button
                type="button"
                className="v9-drawer-reset"
                onClick={() => {
                  m.setPrefs(defaultV9Prefs());
                  m.showToast("已重置外观偏好");
                }}
              >
                重置布局
              </button>
              {m.adapted.isLiveBackend ? (
                m.onDisconnect ? (
                  <button type="button" className="btn-touch btn-ghost" onClick={() => { void m.onDisconnect?.(); m.setMode("idle"); }}>
                    断开连接
                  </button>
                ) : null
              ) : m.onConnect ? (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const key = connectKey.trim();
                    setConnectKey("");
                    if (key) void m.onConnect?.(key);
                  }}
                >
                  <input
                    type="password"
                    autoComplete="off"
                    className="drawer-search"
                    placeholder="输入连接密钥"
                    value={connectKey}
                    onChange={(e) => setConnectKey(e.currentTarget.value)}
                  />
                  <button type="submit" className="btn-touch btn-ghost">连接</button>
                </form>
              ) : null}
              {m.onExitV9 ? (
                <button type="button" className="btn-touch btn-ghost" onClick={m.onExitV9}>
                  标准视图
                </button>
              ) : null}
              </div>
          </aside>
        </div>
      ) : null}

    </>
  );
}
