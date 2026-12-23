import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { api, type ApiResponse } from "../api";
import type { MiscDeps } from "./MiscPanels";

// 按压反馈全局已有（refine.css button:active transform .97/.98），不再叠 Tailwind 独立 scale（会叠乘）。
// 已有 CSS 独立 scale 的元素用 PRESS_ONCE 取消全局 transform，只留一层缩放。
const PRESS_ONCE = "active:transform-none!";
const FOCUS = "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]";

// ACP 统一接入面：逐家入口实测（--version 探针），协议本身未通明标，
// 现行 argv 适配继续用，不推倒。未接入本控制台的平台停用不测。
const ACP_PROVIDERS: { id: string; name: string; note: string }[] = [
  { id: "claude-code", name: "Claude Code", note: "现行 argv 适配在用" },
  { id: "codex", name: "Codex CLI", note: "现行 argv 适配在用" },
  { id: "opencode", name: "OpenCode", note: "现行 argv 适配在用" },
  { id: "qoder", name: "Qoder 国际版", note: "现行 argv 适配在用" },
  { id: "qoder-cn", name: "Qoder CN", note: "现行 argv 适配在用" },
  { id: "zcode", name: "ZCode", note: "现行 argv 适配在用" },
  { id: "minimax", name: "MiniMax Code", note: "现行 argv 适配在用" },
  { id: "gemini", name: "Gemini CLI", note: "现行 argv 适配在用" },
  { id: "muse", name: "Muse", note: "总指挥本机，无本地 CLI 入口探针" },
  { id: "deepseek", name: "DeepSeek", note: "经 OpenCode 用，无独立入口" },
  { id: "glm", name: "GLM API", note: "API 接入，无本地入口" },
  { id: "today", name: "Today", note: "网页/App，无 CLI/API" },
  { id: "orca", name: "Orca", note: "编排服务，按需启停" },
  { id: "antigravity", name: "谷歌反重力", note: "未启用" },
];
type AcpPanelProps = {
  deps: MiscDeps;
  snap: { sessionsLive: { byAgent: ReadonlyArray<{ agent: string; count: number }> } };
};

export function AcpPanel({ deps, snap }: AcpPanelProps) {
  const {ApprovedDetail,ApprovedTabs,HomeSubpage,DetailLine,clockText,listTimeLabel}=deps;
  const [tab,setTab]=useState("status"); const [selected,setSelected]=useState(""); const [tested,setTested]=useState(false);
  const [prompt, setPrompt] = useState("");
  const [reply, setReply] = useState("");
  const [acpError, setAcpError] = useState("");
  const [lastSent, setLastSent] = useState("");
  const session = useMutation({
    mutationFn: (text: string) => api.acpSession({ prompt: text }),
    onSuccess: (r) => {
      setTested(r.ok);
      if (r.ok) {
        setAcpError("");
        setReply(
          r.streamedText +
            (r.permissionCards > 0
              ? `\n（${r.permissionCards} 张权限卡进了待我定，批了才继续）`
              : ""),
        );
      } else {
        setReply(r.streamedText);
        setAcpError(r.error || "ACP 会话没完成。");
      }
    },
    onError: (e) => {setTested(false);setAcpError(`没发成：${e instanceof Error ? e.message : "服务异常"}。`);},
  });
  const sendAcp = (text: string) => { setLastSent(text); session.mutate(text); };
  const probeQ = useQuery({
    queryKey: ["acp-probe"],
    queryFn: () => api.acpProbe({}),
    staleTime: 60000,
  });
  const probed = new Map<string, ApiResponse<typeof api, "acpProbe">["providers"][number]>((probeQ.data?.providers ?? []).map((p) => [p.id, p]));
  const sessionsByAgent = new Map<string, number>(snap.sessionsLive.byAgent.map((b) => [b.agent, b.count]));
  return (
    <div className="space-y-3"><ApprovedTabs label="ACP 接入视图" value={tab} onChange={setTab} items={[{id:"status",label:"接入状态"},{id:"test",label:"会话测试"}]}/>
      <section aria-label="ACP 接入状态" className="grp px-5 py-4">
        <p className="text-[17px] font-semibold text-[var(--text)]">ACP 统一接入</p>
        <p className="mt-1 text-[13px] tabular-nums text-[var(--dim)]">
          {probeQ.isPending
            ? "正在检测…"
            : probeQ.isError
              ? probeQ.data ? "没读到最新，下面是上次检测结果。" : "暂无结果。"
              : `检测于 ${probeQ.data?.probedAt ? listTimeLabel(probeQ.data.probedAt) : "刚刚"}`}
        </p>
        {tab==="test"&&<><label className="mt-3 block text-[13px] text-[var(--dim)]">
          发一句给 OpenCode（ACP 真会话）
          <input
            aria-label="ACP 会话输入"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="比如：只回两个字：收到"
            className={`mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)] ${FOCUS}`}
          />
        </label>
        <button type="button" aria-label="发送 ACP 会话" disabled={session.isPending || !prompt.trim()}
          onClick={() => sendAcp(prompt.trim())}
          className={`mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2 text-[14px] font-semibold text-[var(--on-accent)] disabled:opacity-50 ${PRESS_ONCE}`}>
          {session.isPending ? "会话进行中…（权限卡去待我定批）" : "发送"}
        </button>
        {reply && (
          <p className="mt-2 whitespace-pre-wrap [overflow-wrap:anywhere] rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[14px] leading-6 text-[var(--text)]">
            {reply}
          </p>
        )}
        {acpError && <div className="mt-2"><p role="alert" className="text-[14px] text-[var(--red)] [overflow-wrap:anywhere]">{acpError}</p>{lastSent && <button type="button" disabled={session.isPending} onClick={() => sendAcp(lastSent)} className={`mt-1 flex min-h-[44px] min-w-[44px] items-center text-[14px] font-medium text-[var(--accent)] disabled:opacity-50 ${PRESS_ONCE}`}>{session.isPending ? "正在重发…" : "重新发送这一句"}</button>}</div>}
        </>}{tab==="status"&&<><button type="button" aria-label="重新检测" disabled={probeQ.isFetching}
          onClick={() => void probeQ.refetch()}
          className={`mt-2 flex min-h-[48px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50 ${PRESS_ONCE}`}>
          {probeQ.isFetching ? "检测中…" : "重新检测"}
        </button>
        <details className="wx4-disclosure"><summary>接入方式与限制<span aria-hidden="true">›</span></summary><div className="wx4-detail">        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          OpenCode 已连接；其余各家状态如下。
        </p>
</div></details></>}
      </section>
      {tab==="status"&&<section aria-label="各家入口" className="grp px-4 py-3"><div style={{display:"grid",gridTemplateColumns:"minmax(0,1fr) 80px 74px",gap:8,alignItems:"center"}}><b>平台</b><small>入口</small><small>协议</small>{ACP_PROVIDERS.map(p=>{const probe=probed.get(p.id);return <button key={p.id} type="button" aria-haspopup="dialog" aria-expanded={selected===p.id} className={PRESS_ONCE} onClick={()=>setSelected(p.id)} style={{gridColumn:"1 / -1",display:"grid",gridTemplateColumns:"minmax(0,1fr) 80px 74px",gap:8,textAlign:"left",minHeight:48,alignItems:"center",borderTop:"1px solid var(--border)"}}><span className="min-w-0 [overflow-wrap:anywhere]">{p.name}</span><small>{p.id==="antigravity"?"停用":probe?probe.found?"已发现":"未发现":"未测"}</small><small>{p.id==="opencode"&&tested?"本次成功":p.id==="antigravity"?"停用":p.id==="opencode"?"未连接":"未连接"}</small></button>;})}</div>{ACP_PROVIDERS.filter(p=>p.id===selected).map(p=><HomeSubpage key={p.id} title={p.name} onClose={()=>setSelected("")} nested><section className="grp px-4 py-3"><p className="[overflow-wrap:anywhere]">{p.note}</p><DetailLine label="入口版本" value={probed.get(p.id)?.version||"未知"}/><DetailLine label="会话数" value={String(sessionsByAgent.get(p.id)??"未记录")}/><DetailLine label="协议" value={p.id==="opencode"&&tested?"本次测试成功":p.id==="opencode"?"未连接":"未连接"}/></section></HomeSubpage>)}</section>}

    </div>
  );
}

// 技能落盘区（技能库页顶）：页面状态以文件为准，装/卸/启停真写文件，
// 变更留记录可回滚，刷新不回弹。不做市场、不外网自动装。
