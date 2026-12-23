import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import type { GoalRuntime, GoalPhase, StepState } from "../goalRuntimePolicy";

export const phaseLabel: Record<GoalPhase, string> = {
  ready:"有就绪步骤", waiting:"等待条件", blocked:"受阻", deadline_reached:"期限已到",
  waiting_user_acceptance:"待用户验收", user_accepted:"用户已验收", completed:"已完成",
  cancelled:"已取消", failed:"失败", paused:"已暂停", authorization_changed:"授权已变化",
};
export const stepLabel: Record<StepState, string> = {
  ready:"待执行", ready_finalize:"待提交审查成果", ready_recover:"待核对",
  accepted:"文本成果已接受", review_required:"待独立审查", review_rejected:"审查未通过",
  requires_recheck:"需核对资料范围", reconciliation_required:"需核对", approval_or_ancestor:"待审批或上级解除阻塞",
  resource_backoff:"资源等待", goal_expired:"期限已到", goal_dispatch_limit:"调用上限",
  goal_not_active:"目标未激活", goal_or_dependency_unverified:"等待条件",
  failed:"失败", paused:"暂停", cancelled:"取消",
};
const unavailable = {unconfigured:"未配置",missing:"暂无目标数据",invalid:"目标数据未通过校验",unknown:"暂无目标状态",stale:"目标数据已过期"};
export function GoalRuntimePanel({runtime}: {runtime?: GoalRuntime}) {
  const data = runtime ?? {state:"unknown" as const,goals:[]};
  const qc = useQueryClient();
  const [retrying,setRetrying] = useState(false);
  const retry = async () => { setRetrying(true); try { await qc.refetchQueries({queryKey:["live"]}); } finally { setRetrying(false); } };
  return <div className="mt-3 border-t border-[var(--border)] pt-3 text-[13px] leading-6 text-[var(--dim)] [overflow-wrap:anywhere]" aria-busy={retrying}>
    <p className="font-semibold text-[var(--text)]">自主目标与工程成果</p>
    {data.state !== "loaded" ? <p role="status">{unavailable[data.state]}{data.state==="stale" ? "，下面的目标数不显示，免得拿旧数当现状。" : " · 状态未知（不是没有目标）。"}
      <button type="button" disabled={retrying} aria-busy={retrying} aria-label="重试读取目标状态"
        className="ml-2 min-h-[44px] px-3 font-semibold text-[var(--accent)]" onClick={()=>void retry()}>{retrying?"正在重试…":"重试"}</button></p> :
      data.goals.length === 0 ? <p role="status">暂无目标。</p> : <>
        <p>登记目标 {data.goals.length} 个 · </p>
        {data.goals.map((g,i) => <details key={g.id} className="wx4-disclosure">
          <summary aria-label={`目标 ${i+1}，${phaseLabel[g.phase]}，共 ${g.steps.length} 步`}>目标 {i+1} · {phaseLabel[g.phase]}<span aria-hidden="true">›</span></summary>
          {g.dispatchCount !== null && <p className="wx4-detail" aria-label={`执行领取 ${g.dispatchCount}/${g.maxDispatches} 次，已接受 ${g.steps.filter(s=>s.state==="accepted").length}/${g.steps.length} 步，完成 ${g.steps.length?Math.round(g.steps.filter(s=>s.state==="accepted").length/g.steps.length*100):0}%`}>执行领取 {g.dispatchCount}/{g.maxDispatches} · 已接受 {g.steps.filter(s=>s.state==="accepted").length}/{g.steps.length} 步（{g.steps.length?Math.round(g.steps.filter(s=>s.state==="accepted").length/g.steps.length*100):0}%）</p>}
          {g.steps.map((s,j)=><p key={s.id} className="wx4-detail break-words">步骤 {j+1} · {seatName(s.seat)} · {stepLabel[s.state]}{s.deliveryRecorded?" · 已登记补丁应用验证（未复核磁盘及项目测试）":""}</p>)}
        </details>)}
      </>}
  </div>;
}

export function seatName(seat:string){
  const [name,number]=seat.split(".");
  const names:Record<string,string>={muse:"Muse",prince:"太子",zhongshu:"中书",menxia:"门下",shangshu:"尚书",li_personnel:"吏部",hu:"户部",li_ritual:"礼部",bing:"兵部",xing:"刑部",gong:"工部"};
  return (names[name]||"待核对席位")+(number?" · "+number+" 席":"")
}
