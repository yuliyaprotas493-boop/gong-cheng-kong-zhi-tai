import type { MuseV9Model } from "./shellModel";
import type { V9Density, V9Space, V9Theme } from "./types";
import { SPACE_LABELS } from "./shellLabels";
import { defaultV9Prefs } from "./storage";

export function ShellChrome({ m }: { m: MuseV9Model }) {
  const { adapted, mode, setMode, space, setSpace, prefs, setPrefs, tasks, deliverables, setExpandedId, setDeckFrontId, drawerQuery, setDrawerQuery, quickText, setQuickText, showToast, submitQuickInput, pendingCount, normQuery, searchMatches, enterAiBook, onExitV9, isMainInert } = m;
  return (
    <>
      {/* Main Content Stack (inert when modal overlay is active) */}
      <header className="mv9-header" aria-hidden={isMainInert || undefined}>
        <div className="mv9-header-title-wrap">
          <h1 className="mv9-header-title">{SPACE_LABELS[space]}</h1>
          <span className="mv9-header-sub">
            {!adapted.isLiveBackend
              ? "未连接"
              : space === "home"
                ? `${pendingCount} 项待拍板`
                : space === "decisions"
                  ? `${pendingCount} 项待定`
                  : space === "tasks"
                    ? `${tasks.length} 项`
                    : space === "global"
                      ? adapted.connectionLabel
                      : `${deliverables.length} 项`}
          </span>
        </div>
        {onExitV9 ? (
          <button type="button" className="mv9-btn mv9-btn-ghost" onClick={onExitV9}>
            标准视图
          </button>
        ) : null}
      </header>


      {/* Bottom floating dock */}
      {mode === "idle" ? (
        <nav className="mv9-dock" aria-label="快捷入口">
          <button
            type="button"
            className="mv9-dock-btn"
            aria-label="切换空间"
            onClick={() => setMode("wheel")}
          >
            ⊙
          </button>
          <button
            type="button"
            className="mv9-dock-input"
            onClick={() => setMode("input")}
          >
            + 记一件事…
          </button>
          <button
            type="button"
            className="mv9-dock-btn"
            aria-label="菜单与对话"
            onClick={() => setMode("drawer")}
            onContextMenu={(e) => {
              e.preventDefault();
              enterAiBook(space);
            }}
          >
            ≡
          </button>
        </nav>
      ) : null}

      {/* Radial Wheel */}
      {mode === "wheel" ? (
        <div className="mv9-scrim" onClick={() => setMode("idle")}>
          <div className="mv9-wheel" onClick={(e) => e.stopPropagation()}>
            {(["home", "decisions", "tasks", "deliverables", "global"] as V9Space[]).map((sKey) => (
              <button
                key={sKey}
                type="button"
                className={`mv9-wheel-node${space === sKey ? " is-active" : ""}`}
                onClick={() => {
                  setSpace(sKey);
                  setExpandedId(null);
                  setMode("idle");
                }}
              >
                {SPACE_LABELS[sKey]}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {/* Quick Input Sheet */}
      {mode === "input" ? (
        <div className="mv9-scrim is-center" onClick={() => setMode("idle")}>
          <form
            className="mv9-ctx-preview"
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault();
              submitQuickInput();
            }}
          >
            <input
              type="text"
              autoFocus
              className="mv9-search"
              placeholder="记一件事（只存本机草稿）"
              value={quickText}
              onChange={(e) => setQuickText(e.currentTarget.value)}
            />
            <div className="mv9-card-actions" style={{ marginTop: 12 }}>
              <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => setMode("idle")}>
                取消
              </button>
              <button type="submit" className="mv9-btn mv9-btn-primary">
                记下
              </button>
            </div>
          </form>
        </div>
      ) : null}

      {/* Utility Drawer */}
      {mode === "drawer" ? (
        <div className="mv9-scrim" onClick={() => setMode("idle")}>
          <aside className="mv9-drawer" onClick={(e) => e.stopPropagation()} aria-label="工具抽屉">
            <div className="mv9-compact-row">
              <strong>Muse</strong>
              <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => setMode("idle")}>
                关闭
              </button>
            </div>

            <button
              type="button"
              className="mv9-btn mv9-btn-primary"
              onClick={() => enterAiBook(space)}
            >
              打开对话 · 创作 · 脉络
            </button>

            <input
              type="search"
              className="mv9-search"
              placeholder="搜索卡片…"
              value={drawerQuery}
              onChange={(e) => setDrawerQuery(e.currentTarget.value)}
            />

            {normQuery ? (
              <div className="mv9-card-list">
                {searchMatches.length > 0 ? (
                  searchMatches.map((m) => (
                    <button
                      key={`${m.kind}-${m.id}`}
                      type="button"
                      className="mv9-ctx-item"
                      onClick={() => {
                        setSpace(m.space);
                        if (m.kind === "decision") setDeckFrontId(m.id);
                        setExpandedId(m.id);
                        setMode("idle");
                      }}
                    >
                      <span>{m.title}</span>
                    </button>
                  ))
                ) : (
                  <p className="mv9-card-desc">无匹配项</p>
                )}
              </div>
            ) : null}

            <div style={{ marginTop: "auto", display: "flex", flexDirection: "column", gap: 10 }}>
              <div className="mv9-compact-meta">主题</div>
              <div className="mv9-seg">
                {([["light", "浅色"], ["dark", "深色"], ["paper", "暖纸"]] as [V9Theme, string][]).map(([val, lbl]) => (
                  <button
                    key={val}
                    type="button"
                    className={`mv9-seg-btn${prefs.theme === val ? " is-active" : ""}`}
                    onClick={() => setPrefs((p) => ({ ...p, theme: val }))}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
              <div className="mv9-compact-meta">密度</div>
              <div className="mv9-seg">
                {([["comfortable", "舒展"], ["compact", "紧凑"]] as [V9Density, string][]).map(([val, lbl]) => (
                  <button
                    key={val}
                    type="button"
                    className={`mv9-seg-btn${prefs.density === val ? " is-active" : ""}`}
                    onClick={() => setPrefs((p) => ({ ...p, density: val }))}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
              <button
                type="button"
                className="mv9-btn mv9-btn-ghost"
                onClick={() => {
                  setPrefs(defaultV9Prefs());
                  showToast("已重置外观偏好");
                }}
              >
                重置布局
              </button>
            </div>
          </aside>
        </div>
      ) : null}
    </>
  );
}
