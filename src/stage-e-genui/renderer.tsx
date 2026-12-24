// React 渲染引擎：把已解析树映射为通用原语组件。只做展示与局部交互；
// 正式行动一律回调给宿主裁决。未变化的节点保持对象引用，memo 跳过重渲染。
import { memo, useState, type ReactNode } from "react";
import type { Scalar } from "./protocol";
import type { ResolvedNode } from "./resolve";

export type LocalState = Record<string, Scalar>;

export type RenderEnv = {
  local: LocalState;
  setLocal(key: string, value: Scalar): void;
  /** 用户点击正式行动。 */
  onIntent(actionId: string, visible: boolean): void;
  busy: string | null;
};

const s = (v: Scalar | Scalar[] | undefined) => (v === undefined || v === null ? "" : Array.isArray(v) ? v.join("、") : String(v));
const gapPx = (g: unknown) => [0, 4, 8, 14, 22][typeof g === "number" ? Math.max(0, Math.min(4, g)) : 2];

export const GenNode = memo(function GenNode({ node, env }: { node: ResolvedNode; env: RenderEnv }) {
  const kids = node.children.map((c) => <GenNode key={c.key} node={c} env={env} />);
  const p = node.props;
  const id = node.key;
  switch (node.type) {
    case "Stack": return <div className="g-stack" data-node={id} style={{ gap: gapPx(p.gap) }}>{p.label ? <div className="g-label">{s(p.label)}</div> : null}{kids}</div>;
    case "Row": {
      const justify = p.justify === "between" ? "space-between" : p.justify === "end" ? "flex-end" : "flex-start";
      const align = p.align === "center" ? "center" : p.align === "end" ? "flex-end" : "flex-start";
      return <div className="g-row" data-node={id} style={{ gap: gapPx(p.gap), alignItems: align, justifyContent: justify }}>{kids}</div>;
    }
    case "Grid": {
      const cols = typeof p.columns === "number" ? Math.max(1, Math.min(4, p.columns)) : 2;
      return <div className="g-grid" data-node={id} data-cols={cols} style={{ gap: gapPx(p.gap), "--g-cols": String(cols) } as React.CSSProperties}>{kids}</div>;
    }
    case "Section": return <section className={"g-section g-tone-" + s(p.tone || "plain")} data-node={id}>{p.title ? <h2>{s(p.title)}</h2> : null}{kids}</section>;
    case "Callout": return <aside className={"g-callout g-callout-" + s(p.tone || "info")} data-node={id}>{p.title ? <div className="g-callout-title">{s(p.title)}</div> : null}<div className="g-stack" style={{ gap: 6 }}>{kids}</div></aside>;
    case "Tabs": return <GenTabs node={node} env={env} kids={kids} />;
    case "Disclosure": return <Disclosure node={node} env={env}>{kids}</Disclosure>;
    case "Heading": { const t = s(p.text); return p.level === 1 ? <h1 data-node={id}>{t}</h1> : p.level === 3 ? <h3 data-node={id}>{t}</h3> : <h2 data-node={id}>{t}</h2>; }
    case "Text": { const t = s(p.text); return t ? <p className={"g-text g-text-" + s(p.tone || "normal")} data-node={id}>{t}</p> : null; }
    case "Prose": return <ProseBlock id={id} text={s(p.text)} tone={s(p.tone || "normal")} copyable={p.copyable === true} />;
    case "Field": return <div className="g-field" data-node={id}><span className="g-label">{s(p.label)}</span><span className={p.value === "未读到" ? "g-missing" : "g-field-val"}>{s(p.value) || "未填写"}</span></div>;
    case "Metric": return <div className="g-metric" data-node={id}><span className="g-label">{s(p.label)}</span><span className={"g-metric-value" + (p.value === "未读到" || p.value === null ? " g-missing" : "")}>{p.value === null ? "未读到" : s(p.value)}{p.unit && p.value !== null && p.value !== "未读到" ? <small>{s(p.unit)}</small> : null}</span>{p.note ? <small className="g-muted">{s(p.note)}</small> : null}</div>;
    case "Status": return <span className={"g-status g-status-" + s(p.tone || "neutral")} data-node={id}>{s(p.text)}</span>;
    case "Progress": {
      const done = typeof p.done === "number" ? p.done : null, total = typeof p.total === "number" ? p.total : null;
      const known = done !== null && total !== null && total > 0;
      const pct = known ? Math.round((Math.min(done!, total!) / total!) * 100) : 0;
      return <div className="g-progress" data-node={id}><span className="g-label">{s(p.label)}</span>{known ? <><progress max={total!} value={Math.min(done!, total!)} aria-label={s(p.label)} aria-valuenow={Math.min(done!, total!)} aria-valuemax={total!} /><span className="g-progress-num">{done}/{total} ({pct}%)</span></> : <span className="g-missing">{done !== null && total === 0 ? "没有步骤" : "未读到"}</span>}</div>;
    }
    case "List": { const items = Array.isArray(p.items) ? p.items : []; return items.length ? <ul className="g-list" data-node={id}>{p.label ? <li className="g-label">{s(p.label)}</li> : null}{items.map((x, i) => <li key={i}>{s(x)}</li>)}</ul> : null; }
    case "Code": return <CodeBlock id={id} text={s(p.text)} label={s(p.label)} copyable={p.copyable === true} />;
    case "Notice": return <p role="status" className={"g-notice g-notice-" + s(p.tone || "info")} data-node={id}>{s(p.text)}</p>;
    case "Empty": return <p role="status" className="g-empty" data-node={id}>{s(p.text)}</p>;
    case "Divider": return <hr className="g-divider" data-node={id} />;
    case "GoalInput": return <GoalInput node={node} env={env} />;
    case "TextInput": return <TextInput node={node} env={env} />;
    case "Choice": return <Choice node={node} env={env} />;
    case "Button": return <ActionButton node={node} env={env} />;
    default: return <p role="alert" className="g-notice g-notice-bad">无法显示的原语：{node.type}</p>;
  }
});

function Disclosure({ node, env, children }: { node: ResolvedNode; env: RenderEnv; children: ReactNode }) {
  const key = "disclosure:" + node.key;
  const open = typeof env.local[key] === "boolean" ? Boolean(env.local[key]) : node.props.open === true;
  return <details className="g-disclosure" data-node={node.key} open={open} onToggle={(e) => { const v = (e.currentTarget as HTMLDetailsElement).open; if (v !== open) env.setLocal(key, v); }}><summary>{s(node.props.title)}</summary>{children}</details>;
}

function GoalInput({ node, env }: { node: ResolvedNode; env: RenderEnv }) {
  const draft = typeof env.local["draft.goal"] === "string" ? String(env.local["draft.goal"]) : "";
  const a = node.action;
  const disabled = !a || !a.enabled || env.busy !== null;
  return <div className="g-goal-input" data-node={node.key}>
    <label htmlFor={"g-" + node.key}>{s(node.props.label) || "目标"}</label>
    <textarea id={"g-" + node.key} rows={3} maxLength={4000} placeholder={s(node.props.placeholder)} value={draft} onChange={(e) => env.setLocal("draft.goal", e.currentTarget.value)} />
    <button type="button" className="g-btn g-btn-primary" disabled={disabled} title={a?.reason} onClick={() => a && env.onIntent(a.id, true)}>{env.busy === a?.id ? "正在提交…" : s(node.props.submitLabel) || "交给系统"}</button>
    {a && !a.enabled && a.reason ? <small className="g-muted">{a.reason}</small> : null}
  </div>;
}

function TextInput({ node, env }: { node: ResolvedNode; env: RenderEnv }) {
  const name = s(node.props.name);
  const v = typeof env.local[name] === "string" ? String(env.local[name]) : "";
  const id = "g-" + node.key.replace(/[^A-Za-z0-9_-]/g, "_");
  return <div className="g-input" data-node={node.key}><label htmlFor={id}>{s(node.props.label)}</label>
    {node.props.multiline === true ? <textarea id={id} rows={2} maxLength={2048} placeholder={s(node.props.placeholder)} value={v} onChange={(e) => env.setLocal(name, e.currentTarget.value)} />
      : <input id={id} maxLength={2048} placeholder={s(node.props.placeholder)} value={v} onChange={(e) => env.setLocal(name, e.currentTarget.value)} />}</div>;
}

function Choice({ node, env }: { node: ResolvedNode; env: RenderEnv }) {
  const name = s(node.props.name);
  const options = Array.isArray(node.props.options) ? node.props.options : s(node.props.options).split("、").filter(Boolean);
  return <fieldset className="g-choice" data-node={node.key}><legend>{s(node.props.label)}</legend>{options.map((o, i) => <label key={i}><input type="radio" name={name} checked={env.local[name] === o} onChange={() => env.setLocal(name, o)} />{s(o)}</label>)}</fieldset>;
}

function ActionButton({ node, env }: { node: ResolvedNode; env: RenderEnv }) {
  const a = node.action;
  const enabled = !!a && a.enabled && env.busy === null;
  return <span className="g-action" data-node={node.key}>
    <button type="button" className={"g-btn g-btn-" + s(node.props.tone || a?.tone || "secondary")} disabled={!enabled} onClick={() => a && env.onIntent(a.id, true)} title={a?.effect}>
      {env.busy !== null && env.busy === a?.id ? "处理中…" : s(node.props.label)}
    </button>
    {a && !a.enabled && a.reason ? <small className="g-muted">{a.reason}</small> : null}
    {!a ? <small className="g-muted">这个按钮没有绑定动作</small> : null}
  </span>;
}

export function useLocalState(): [LocalState, (k: string, v: Scalar) => void] {
  const [local, set] = useState<LocalState>({});
  return [local, (k, v) => set((prev) => (prev[k] === v ? prev : { ...prev, [k]: v }))];
}

function GenTabs({ node, env, kids }: { node: ResolvedNode; env: RenderEnv; kids: ReactNode[] }) {
  const rawLabels = s(node.props.labels);
  const labels = rawLabels.split(/[、,|]/).map((x) => x.trim()).filter(Boolean);
  const name = "tabs:" + (s(node.props.name) || node.key);
  const def = s(node.props.defaultTab);
  const current = typeof env.local[name] === "string" ? String(env.local[name]) : (def && labels.includes(def) ? def : labels[0] ?? "");
  const idx = Math.max(0, labels.indexOf(current));
  const safeId = node.key.replace(/[^A-Za-z0-9_-]/g, "_");
  if (!labels.length) return <div className="g-stack" data-node={node.key}>{kids}</div>;
  return (
    <div className="g-tabs" data-node={node.key}>
      <div className="g-tablist" role="tablist" aria-label={s(node.props.name) || "切换视图"}>
        {labels.map((label, i) => {
          const active = i === idx;
          return (
            <button
              key={label}
              type="button"
              role="tab"
              id={`tab-${safeId}-${i}`}
              aria-selected={active}
              aria-controls={`panel-${safeId}-${i}`}
              tabIndex={active ? 0 : -1}
              className={"g-tab" + (active ? " g-tab-active" : "")}
              onClick={() => env.setLocal(name, label)}
              onKeyDown={(e) => {
                if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
                  e.preventDefault();
                  const next = (i + (e.key === "ArrowRight" ? 1 : -1) + labels.length) % labels.length;
                  env.setLocal(name, labels[next]);
                  document.getElementById(`tab-${safeId}-${next}`)?.focus();
                }
              }}
            >
              {label}
            </button>
          );
        })}
      </div>
      <div
        role="tabpanel"
        id={`panel-${safeId}-${idx}`}
        aria-labelledby={`tab-${safeId}-${idx}`}
        className="g-tabpanel"
      >
        {kids[idx] ?? null}
      </div>
    </div>
  );
}

function CopyButton({ text }: { text: string }) {
  if (!text) return null;
  return (
    <button
      type="button"
      className="g-btn g-btn-ghost g-copy-btn"
      onClick={(e) => {
        const btn = e.currentTarget;
        navigator.clipboard?.writeText(text).then(() => {
          btn.textContent = "已复制";
          setTimeout(() => { btn.textContent = "复制"; }, 1800);
        }).catch(() => {});
      }}
    >
      复制
    </button>
  );
}

function CodeBlock({ id, text, label, copyable }: { id: string; text: string; label: string; copyable: boolean }) {
  return (
    <div className="g-code-wrap" data-node={id}>
      {label || copyable ? (
        <div className="g-code-head">
          <span className="g-label">{label || "内容"}</span>
          {copyable ? <CopyButton text={text} /> : null}
        </div>
      ) : null}
      <pre className="g-code" aria-label={label || undefined}>{text || "未读到"}</pre>
    </div>
  );
}

function renderInline(line: string): ReactNode[] {
  const parts: ReactNode[] = [];
  const re = /(`[^`]+`|\*\*[^*]+\*\*)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let k = 0;
  while ((m = re.exec(line)) !== null) {
    if (m.index > last) parts.push(line.slice(last, m.index));
    const tok = m[0];
    if (tok.startsWith("`")) parts.push(<code key={k++} className="g-inline-code">{tok.slice(1, -1)}</code>);
    else parts.push(<strong key={k++}>{tok.slice(2, -2)}</strong>);
    last = m.index + tok.length;
  }
  if (last < line.length) parts.push(line.slice(last));
  return parts;
}

function ProseBlock({ id, text, tone, copyable }: { id: string; text: string; tone: string; copyable: boolean }) {
  if (!text) return null;
  const blocks: ReactNode[] = [];
  const lines = text.split("\n");
  let i = 0;
  let key = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.startsWith("```")) {
      const buf: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) { buf.push(lines[i]); i++; }
      i++;
      blocks.push(<pre key={key++} className="g-code">{buf.join("\n")}</pre>);
      continue;
    }
    if (!line.trim()) { i++; continue; }
    const hm = line.match(/^(#{1,3})\s+(.+)$/);
    if (hm) {
      const lvl = hm[1].length;
      const content = renderInline(hm[2]);
      blocks.push(lvl === 1 ? <h2 key={key++} className="g-prose-h">{content}</h2> : lvl === 2 ? <h3 key={key++} className="g-prose-h">{content}</h3> : <h4 key={key++} className="g-prose-h">{content}</h4>);
      i++;
      continue;
    }
    if (/^[-*]\s+/.test(line)) {
      const items: ReactNode[] = [];
      while (i < lines.length && /^[-*]\s+/.test(lines[i])) {
        items.push(<li key={key++}>{renderInline(lines[i].replace(/^[-*]\s+/, ""))}</li>);
        i++;
      }
      blocks.push(<ul key={key++} className="g-list">{items}</ul>);
      continue;
    }
    if (line.startsWith("> ")) {
      const q: string[] = [];
      while (i < lines.length && lines[i].startsWith("> ")) { q.push(lines[i].slice(2)); i++; }
      blocks.push(<blockquote key={key++} className="g-quote">{renderInline(q.join(" "))}</blockquote>);
      continue;
    }
    const p: string[] = [];
    while (i < lines.length && lines[i].trim() && !/^(#{1,3}\s+|[-*]\s+|>\s+|```)/.test(lines[i])) { p.push(lines[i]); i++; }
    blocks.push(<p key={key++}>{renderInline(p.join("\n"))}</p>);
  }
  return (
    <div className={"g-prose g-prose-" + tone} data-node={id}>
      {copyable ? <div className="g-prose-bar"><CopyButton text={text} /></div> : null}
      {blocks}
    </div>
  );
}

