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
    case "Row": return <div className="g-row" data-node={id} style={{ gap: gapPx(p.gap), alignItems: p.align === "center" ? "center" : p.align === "end" ? "flex-end" : "flex-start" }}>{kids}</div>;
    case "Grid": return <div className="g-grid" data-node={id} style={{ gap: gapPx(p.gap), gridTemplateColumns: "repeat(" + (typeof p.columns === "number" ? p.columns : 2) + ", minmax(0, 1fr))" }}>{kids}</div>;
    case "Section": return <section className={"g-section g-tone-" + s(p.tone || "plain")} data-node={id}>{p.title ? <h2>{s(p.title)}</h2> : null}{kids}</section>;
    case "Disclosure": return <Disclosure node={node} env={env}>{kids}</Disclosure>;
    case "Heading": { const t = s(p.text); return p.level === 1 ? <h1 data-node={id}>{t}</h1> : p.level === 3 ? <h3 data-node={id}>{t}</h3> : <h2 data-node={id}>{t}</h2>; }
    case "Text": { const t = s(p.text); return t ? <p className={"g-text g-text-" + s(p.tone || "normal")} data-node={id}>{t}</p> : null; }
    case "Field": return <div className="g-field" data-node={id}><span className="g-label">{s(p.label)}</span><span className={p.value === "未读到" ? "g-missing" : ""}>{s(p.value) || "未填写"}</span></div>;
    case "Metric": return <div className="g-metric" data-node={id}><span className="g-label">{s(p.label)}</span><span className={"g-metric-value" + (p.value === "未读到" || p.value === null ? " g-missing" : "")}>{p.value === null ? "未读到" : s(p.value)}{p.unit && p.value !== null && p.value !== "未读到" ? <small>{s(p.unit)}</small> : null}</span>{p.note ? <small className="g-muted">{s(p.note)}</small> : null}</div>;
    case "Status": return <span className={"g-status g-status-" + s(p.tone || "neutral")} data-node={id}>{s(p.text)}</span>;
    case "Progress": {
      const done = typeof p.done === "number" ? p.done : null, total = typeof p.total === "number" ? p.total : null;
      const known = done !== null && total !== null && total > 0;
      return <div className="g-progress" data-node={id}><span className="g-label">{s(p.label)}</span>{known ? <><progress max={total!} value={Math.min(done!, total!)} /><span>{done}/{total}</span></> : <span className="g-missing">{done !== null && total === 0 ? "没有步骤" : "未读到"}</span>}</div>;
    }
    case "List": { const items = Array.isArray(p.items) ? p.items : []; return items.length ? <ul className="g-list" data-node={id}>{p.label ? <li className="g-label">{s(p.label)}</li> : null}{items.map((x, i) => <li key={i}>{s(x)}</li>)}</ul> : null; }
    case "Code": return <pre className="g-code" data-node={id} aria-label={s(p.label) || undefined}>{s(p.text)}</pre>;
    case "Notice": return <p role="status" className={"g-notice g-notice-" + s(p.tone || "info")} data-node={id}>{s(p.text)}</p>;
    case "Empty": return <p role="status" className="g-empty" data-node={id}>{s(p.text)}</p>;
    case "Divider": return <hr data-node={id} />;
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
