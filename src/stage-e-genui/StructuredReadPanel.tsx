// Stage F 只读结果：结构化视图（表格/变更/进度）、交付物与只读产物内容、判定标签、费用口径、执行器只读状态。
// 只发 GET；不提交执行、不继续执行、不修改任何后端状态。
// V9 形态：作为「成果」空间里的一张原生卡片（默认收起成一行，轻点展开），沿用 mv9 卡片/按钮/输入框样式与 --mv9-* 变量。
// 标准形态：沿用 genui 的卡片、按钮与代码块样式（--g-* 变量）。
import { useEffect, useMemo, useState } from "react";
import { readExecutorRun, readStageEArtifact, type ArtifactRead } from "./stageEClient";
import { CHANGE_LABELS, cellText, readCost, readDeliverable, readStructuredViews, readVerdictLabel, type SvItem } from "./structuredRead";
import "./structured-read.css";

export interface StructuredReadPanelProps {
  goalId: string | null;
  view: unknown;
  getToken: () => string;
  variant?: "v9" | "standard";
}

function StructuredItem({ item }: { item: SvItem }) {
  if (item.type === "Table") {
    return (
      <div className="sr-block">
        <div className="sr-label">{item.title || "任务步骤"}</div>
        {item.rows.length === 0 ? <p className="sr-muted">暂无步骤。</p> : (
          <table className="sr-table">
            <thead><tr>{item.columns.map((c) => <th key={c.key}>{c.label || c.key}</th>)}</tr></thead>
            <tbody>
              {item.rows.map((row, i) => (
                <tr key={cellText(row.id) || String(i)}>{item.columns.map((c) => <td key={c.key}>{cellText(row[c.key])}</td>)}</tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    );
  }
  if (item.type === "Diff") {
    return (
      <div className="sr-block">
        <div className="sr-label">{item.title || "成果文件变更"}</div>
        <p className="sr-muted">新增 {item.summary.created} · 修改 {item.summary.modified} · 删除 {item.summary.deleted}</p>
        {item.rows.length > 0 ? (
          <ul className="sr-list">
            {item.rows.map((r, i) => <li key={r.path + i}><span className="sr-tag">{CHANGE_LABELS[r.change] ?? r.change}</span> {r.path}</li>)}
          </ul>
        ) : null}
      </div>
    );
  }
  const max = Math.max(1, ...item.series.map((p) => Math.abs(p.value)));
  return (
    <div className="sr-block">
      <div className="sr-label">{item.title || "完成进度"}</div>
      <ul className="sr-chart" data-kind={item.chartKind}>
        {item.series.map((p, i) => (
          <li key={p.label + i}>
            <span className="sr-chart-label">{p.label}</span>
            <span className="sr-chart-track" aria-hidden="true">
              <span className="sr-chart-bar" style={{ width: `${Math.round((Math.abs(p.value) / max) * 100)}%` }} />
            </span>
            <span className="sr-chart-val">{p.value}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ArtifactView({ result }: { result: ArtifactRead | null }) {
  if (!result) return null;
  if (result.ok === false) return <p role="alert" className="sr-muted">产物没读到：{result.message}</p>;
  return (
    <div className="sr-block">
      <p className="sr-muted">{result.path} · {result.sizeBytes} 字节{result.truncated ? " · 只显示前 256 KiB" : ""}</p>
      <pre className="sr-pre">{result.content}</pre>
    </div>
  );
}

export function StructuredReadPanel({ goalId, view, getToken, variant = "standard" }: StructuredReadPanelProps) {
  const sv = useMemo(() => readStructuredViews(view), [view]);
  const del = useMemo(() => readDeliverable(view), [view]);
  const cost = useMemo(() => readCost(view), [view]);
  const verdict = useMemo(() => readVerdictLabel(view), [view]);
  const [artifact, setArtifact] = useState<ArtifactRead | null>(null);
  const [artifactPath, setArtifactPath] = useState("");
  const [runId, setRunId] = useState("");
  const [runText, setRunText] = useState("");
  // V9：默认收起成一行，和成果卡片的「轻点展开」一致，不挤占主画面。
  const [open, setOpen] = useState(variant !== "v9");

  useEffect(() => { setArtifact(null); setArtifactPath(""); setRunText(""); }, [goalId]);

  if (!goalId || !view) return null;

  const openArtifact = async (path: string) => {
    const p = path.trim();
    if (!p) return;
    setArtifact(await readStageEArtifact(goalId, p, getToken()));
  };

  const lookupRun = async () => {
    const id = runId.trim();
    if (!id) return;
    const r = await readExecutorRun(id, getToken());
    if (r.ok === false) { setRunText("没读到：" + r.message); return; }
    const c = readCost(r.run);
    const d = readDeliverable(r.run);
    setRunText([
      "状态：" + cellText(r.run.status),
      "判定：" + (readVerdictLabel(r.run) || "后端未提供"),
      "交付物：" + (d.present ? d.path : "暂无"),
      "费用：" + c.label + (c.amount ? " · " + c.amount : ""),
    ].join("\n"));
  };

  const v9 = variant === "v9";
  const btn = v9 ? "mv9-btn mv9-btn-ghost" : "g-btn g-btn-ghost";
  const summary = del.present ? "有交付物" : verdict || "只读";

  const body = (
    <>
      <div className="sr-facts">
        <div className="sr-fact"><span className="sr-label">判定</span><span data-verdict-label={verdict || undefined}>{verdict || "后端未提供"}</span></div>
        <div className="sr-fact"><span className="sr-label">费用</span><span data-cost-basis={cost.basis || undefined}>{cost.label}{cost.amount ? " · " + cost.amount : ""}</span></div>
      </div>

      <div className="sr-block">
        <div className="sr-label">交付物</div>
        {!del.provided ? <p className="sr-muted">后端未提供交付物字段。</p>
          : !del.present ? <p className="sr-muted">暂无交付物。</p>
          : (
            <>
              <p className="sr-path">{del.path}{del.sizeBytes !== null ? ` · ${del.sizeBytes} 字节` : ""}</p>
              {del.review ? <p className="sr-muted">{del.review}</p> : null}
              <div className="sr-actions"><button type="button" className={btn} onClick={() => void openArtifact(del.path)}>查看完整内容</button></div>
            </>
          )}
      </div>

      {sv.present ? sv.items.map((item) => <StructuredItem key={item.type + item.id} item={item} />)
        : <p className="sr-muted">后端未提供结构化视图。</p>}
      {sv.skipped > 0 ? <p className="sr-muted">有 {sv.skipped} 项结构化内容类型未知，未显示。</p> : null}

      <details className="sr-more">
        <summary>按路径查看产物</summary>
        <form className="sr-row" onSubmit={(e) => { e.preventDefault(); void openArtifact(artifactPath); }}>
          <input className="sr-input" value={artifactPath} onChange={(e) => setArtifactPath(e.currentTarget.value)} placeholder="例如 work/…/报告.md" aria-label="产物相对路径" />
          <button type="submit" className={btn}>查看</button>
        </form>
      </details>
      <ArtifactView result={artifact} />

      <details className="sr-more">
        <summary>查看执行器运行状态</summary>
        <form className="sr-row" onSubmit={(e) => { e.preventDefault(); void lookupRun(); }}>
          <input className="sr-input" value={runId} onChange={(e) => setRunId(e.currentTarget.value)} placeholder="执行编号" aria-label="执行编号" />
          <button type="submit" className={btn}>查看状态</button>
        </form>
        {runText ? <pre className="sr-pre">{runText}</pre> : null}
      </details>
    </>
  );

  if (v9) {
    return (
      <article
        className={`mv9-card sr-panel is-v9${open ? "" : " is-collapsed"}`}
        aria-label="成果明细（只读）"
        data-testid="stage-e-structured-read"
        data-open={open ? "true" : "false"}
      >
        <button type="button" className="sr-toggle" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          <span className="mv9-compact-left">
            <span className="mv9-dot is-deliverable" aria-hidden="true" />
            <span className="mv9-compact-title">成果明细</span>
          </span>
          <span className="mv9-compact-meta">{open ? "收起" : summary}</span>
        </button>
        {open ? <div className="sr-body">{body}</div> : null}
      </article>
    );
  }

  return (
    <section className="sr-panel is-standard" aria-label="成果明细（只读）" data-testid="stage-e-structured-read">
      <h3 className="sr-title">成果明细</h3>
      {body}
    </section>
  );
}
