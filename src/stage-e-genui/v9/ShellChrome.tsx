import { useState } from "react";
import type { MuseV9Model } from "./shellModel";
import type { V9Density, V9Space, V9Theme } from "./types";
import { SPACE_LABELS } from "./shellLabels";
import { defaultV9Prefs } from "./storage";

export function ShellChrome({ m }: { m: MuseV9Model }) {
  const [connectKey, setConnectKey] = useState("");
  return (
    <>
      <header className="mv9-header" aria-hidden={m.isMainInert || undefined}>
        <div className="mv9-header-title-wrap">
          <h1 className="mv9-header-title">{SPACE_LABELS[m.space]}</h1>
          <span className="mv9-header-sub">
            {m.space === "decisions"
              ? `${m.pendingCount} 项待定`
              : m.space === "tasks"
                ? `${m.tasks.length} 项`
                : `${m.deliverables.length} 项`}
          </span>
        </div>
      </header>

      {/* Bottom floating dock */}
      {m.mode === "idle" ? (
        <nav className="mv9-dock" aria-label="快捷入口">
          <button
            type="button"
            className="mv9-dock-btn"
            aria-label="切换空间"
            onClick={() => m.setMode("wheel")}
          >
            ⊙
          </button>
          <button
            type="button"
            className="mv9-dock-input"
            onClick={() => m.setMode("input")}
          >
            + 记一件事…
          </button>
          <button
            type="button"
            className="mv9-dock-btn"
            aria-label="菜单与对话"
            onClick={() => m.setMode("drawer")}
            onContextMenu={(e) => {
              e.preventDefault();
              m.enterAiBook(m.space);
            }}
          >
            ≡
          </button>
        </nav>
      ) : null}

      {/* Radial Wheel */}
      {m.mode === "wheel" ? (
        <div className="mv9-scrim" onClick={() => m.setMode("idle")}>
          <div className="mv9-wheel" onClick={(e) => e.stopPropagation()}>
            {(["decisions", "tasks", "deliverables", "global"] as V9Space[]).map((sKey) => (
              <button
                key={sKey}
                type="button"
                className={`mv9-wheel-node${m.space === sKey ? " is-active" : ""}`}
                onClick={() => {
                  m.setSpace(sKey);
                  m.setExpandedId(null);
                  m.setMode("idle");
                }}
              >
                {SPACE_LABELS[sKey]}
              </button>
            ))}
          </div>
        </div>
      ) : null}

      {/* Quick Input Sheet */}
      {m.mode === "input" ? (
        <div className="mv9-scrim is-center" onClick={() => m.setMode("idle")}>
          <form
            className="mv9-ctx-preview"
            onClick={(e) => e.stopPropagation()}
            onSubmit={(e) => {
              e.preventDefault();
              m.submitQuickInput();
            }}
          >
            <input
              type="text"
              autoFocus
              className="mv9-search"
              placeholder="例如：明天下午 复核合同"
              value={m.quickText}
              onChange={(e) => m.setQuickText(e.currentTarget.value)}
            />
            <div className="mv9-card-actions" style={{ marginTop: 12 }}>
              <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => m.setMode("idle")}>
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
      {m.mode === "drawer" ? (
        <div className="mv9-scrim" onClick={() => m.setMode("idle")}>
          <aside className="mv9-drawer" onClick={(e) => e.stopPropagation()} aria-label="工具抽屉">
            <div className="mv9-compact-row">
              <strong>Muse</strong>
            </div>

            <button
              type="button"
              className="mv9-btn mv9-btn-primary"
              onClick={() => m.enterAiBook(m.space)}
            >
              打开对话 · 创作 · 脉络
            </button>

            <input
              type="search"
              className="mv9-search"
              placeholder="搜索卡片…"
              value={m.drawerQuery}
              onChange={(e) => m.setDrawerQuery(e.currentTarget.value)}
            />

            {m.normQuery ? (
              <div className="mv9-card-list">
                {m.searchMatches.length > 0 ? (
                  m.searchMatches.map((item) => (
                    <button
                      key={`${item.kind}-${item.id}`}
                      type="button"
                      className="mv9-ctx-item"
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
                    className={`mv9-seg-btn${m.prefs.theme === val ? " is-active" : ""}`}
                    onClick={() => m.setPrefs((p) => ({ ...p, theme: val }))}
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
                    className={`mv9-seg-btn${m.prefs.density === val ? " is-active" : ""}`}
                    onClick={() => m.setPrefs((p) => ({ ...p, density: val }))}
                  >
                    {lbl}
                  </button>
                ))}
              </div>
              <button
                type="button"
                className="mv9-btn mv9-btn-ghost"
                onClick={() => {
                  m.setPrefs(defaultV9Prefs());
                  m.showToast("已重置外观偏好");
                }}
              >
                重置布局
              </button>
              {m.adapted.isLiveBackend ? (
                m.onDisconnect ? (
                  <button type="button" className="mv9-btn mv9-btn-ghost" onClick={() => { void m.onDisconnect?.(); m.setMode("idle"); }}>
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
                    className="mv9-search"
                    placeholder="输入连接密钥"
                    value={connectKey}
                    onChange={(e) => setConnectKey(e.currentTarget.value)}
                  />
                  <button type="submit" className="mv9-btn mv9-btn-ghost">连接</button>
                </form>
              ) : null}
              {m.onExitV9 ? (
                <button type="button" className="mv9-btn mv9-btn-ghost" onClick={m.onExitV9}>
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
