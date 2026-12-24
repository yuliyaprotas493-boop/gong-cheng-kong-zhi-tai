// 生成式工作环境入口组件：连接 → 读取真实目标状态 → 生成界面 → 操作回流 → 重新读取。
// 不保存第二份业务状态；界面每次都由最近一次服务端读取的事实重新生成。
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { projectFacts, type ConnectionState, type RawDetail, type RawList, type WorkFacts } from "./facts";
import { buildSurface, type EngineResult } from "./engine";
import { decideIntent, interpretResponse, type Outcome } from "./actions";
import { createControlClient, type ControlClient } from "./transport";
import { GenNode, useLocalState } from "./renderer";
import type { ResolvedNode } from "./resolve";
import "./genui.css";

export type GenerativeWorkspaceProps = {
  /** 可注入客户端（测试或集成时替换）；默认走同源 /api/goal-control。 */
  client?: ControlClient;
  /** 模型生成的界面声明（来自第 1 路内核）；被拒绝时回退为状态投影并说明。 */
  modelDeclaration?: unknown;
  /** 轮询间隔；0 表示不轮询。SSE 接入由集成方触发 refresh。 */
  pollMs?: number;
};

export function GenerativeWorkspace({ client, modelDeclaration, pollMs = 0 }: GenerativeWorkspaceProps) {
  const token = useRef("");
  const api = useMemo(() => client ?? createControlClient(() => token.current), [client]);
  const [connection, setConnection] = useState<ConnectionState>("disconnected");
  const [note, setNote] = useState("");
  const [list, setList] = useState<RawList | null>(null);
  const [goalId, setGoalId] = useState<string | null>(null);
  const [detail, setDetail] = useState<RawDetail | null>(null);
  const [readAt, setReadAt] = useState<number | null>(null);
  const [keyDraft, setKeyDraft] = useState("");
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [local, setLocal] = useLocalState();
  const previous = useRef<ResolvedNode | null>(null);
  const inFlight = useRef(false);

  const refresh = useCallback(async (id: string | null = goalId) => {
    if (!token.current && !client) return;
    const l = await api.call({ action: "list" });
    if (l.status !== 200) {
      setConnection(l.status === null ? "unreachable" : "rejected");
      setNote(l.status === null ? "请检查本机控制服务是否在运行。" : "连接密钥不匹配或来源不被接受。");
      return;
    }
    setConnection("connected"); setNote(""); setList(l.body as RawList);
    if (id) {
      const d = await api.call({ action: "detail", id });
      setDetail(d.status === 200 ? (d.body as RawDetail) : null);
    } else setDetail(null);
    setReadAt(Date.now());
  }, [api, client, goalId]);

  useEffect(() => {
    if (!pollMs || connection !== "connected") return;
    const t = setInterval(() => { if (!document.hidden && !inFlight.current) void refresh(); }, pollMs);
    return () => clearInterval(t);
  }, [pollMs, connection, refresh]);

  const facts: WorkFacts = useMemo(() => projectFacts({ connection, note, list, goalId, detail, readAt }), [connection, note, list, goalId, detail, readAt]);
  const result: EngineResult = useMemo(() => {
    const r = buildSurface(facts, modelDeclaration, previous.current, local);
    previous.current = r.tree;
    return r;
  }, [facts, modelDeclaration, local]);

  const onIntent = useCallback(async (actionId: string) => {
    if (inFlight.current) return;
    const inputs: Record<string, string> = {};
    for (const [k, v] of Object.entries(local)) if (typeof v === "string") inputs[k] = v;
    let decision = decideIntent(facts, { actionId, userInitiated: true, visible: true, inputs });
    if (decision.kind === "needs-confirm") {
      const ok = typeof window !== "undefined" && window.confirm(decision.message);
      if (!ok) { setOutcome({ state: "refused", message: "你取消了，未执行。" }); return; }
      decision = decideIntent(facts, { actionId, userInitiated: true, visible: true, inputs, confirmed: true });
    }
    if (decision.kind === "reject") { setOutcome({ state: "refused", message: decision.message }); return; }
    if (decision.kind === "local") { if (actionId === "goal.close") { setGoalId(null); setDetail(null); void refresh(null); } return; }
    if (decision.kind === "read") {
      if (decision.goalId) { setGoalId(decision.goalId); await refresh(decision.goalId); }
      else await refresh();
      return;
    }
    if (decision.kind !== "request") return;
    const req = decision;
    inFlight.current = true; setBusy(actionId);
    try {
      const r = await api.call(req.body);
      const o = interpretResponse(req.label, r.status, r.body);
      setOutcome(o);
      if (o.state === "confirmed" && actionId === "goal.submit") {
        const body = r.body as { state?: string; id?: string } | null;
        if (body?.id) setGoalId(body.id);
        setLocal("draft.goal", "");
      }
      await refresh(req.body.id && typeof req.body.id === "string" ? req.body.id : goalId);
    } finally { inFlight.current = false; setBusy(null); }
  }, [api, facts, goalId, local, refresh, setLocal]);

  const connect = async () => {
    token.current = keyDraft.trim(); setKeyDraft("");
    await refresh(null);
  };

  return <main className="genui-workspace" data-connection={connection} data-surface-source={result.source}>
    <header className="g-top"><strong>生成式工作环境</strong><span className="g-muted">E 阶段候选 · 界面由真实工作状态生成</span></header>
    {connection !== "connected" && !client ? <form className="g-connect" onSubmit={(e) => { e.preventDefault(); void connect(); }}>
      <label htmlFor="g-key">本机连接密钥</label>
      <input id="g-key" type="password" autoComplete="off" value={keyDraft} onChange={(e) => setKeyDraft(e.currentTarget.value)} />
      <button type="submit" className="g-btn g-btn-secondary">连接</button>
    </form> : null}
    {result.rejected.length ? <div role="alert" className="g-notice g-notice-warn">模型给出的界面声明没有通过校验，已改用按真实状态生成的界面。原因：{result.rejected.slice(0, 3).map((i) => i.message).join("；")}</div> : null}
    {result.warnings.length ? <p role="status" className="g-notice g-notice-info">{result.warnings.map((w) => w.message).join("；")}</p> : null}
    {outcome ? <p role="status" className={"g-outcome g-outcome-" + outcome.state}>{outcome.message}</p> : null}
    {result.tree ? <GenNode node={result.tree} env={{ local, setLocal, onIntent: (id) => void onIntent(id), busy }} /> : <p role="alert">界面生成失败，未显示任何推测内容。</p>}
    {readAt ? <footer className="g-muted g-foot">最近读取：{new Date(readAt).toLocaleTimeString("zh-CN", { hour12: false })} · 状态版本 {facts.revision}</footer> : null}
  </main>;
}

export default GenerativeWorkspace;
