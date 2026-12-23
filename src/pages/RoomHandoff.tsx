import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api";
import type { RoomDeps } from "./RoomPanels";

// Independent-session handoff (CrewVela design, MIT): implementer ->
// reviewer card with goal/done/files/open questions/evidence/next step,
// sent through the real message queue, recorded with accept/return/
// revoke status; review findings can be sent back the same way.
type HandoffProps = Pick<RoomDeps, "BottomSheet" | "clockText" | "newRoomMsgId"> & {
  roomId: string;
  members: { cn: string }[];
  chiefCn: string;
};

export function RoomHandoff({
  roomId,
  members,
  chiefCn,
  BottomSheet,
  clockText,
  newRoomMsgId,
}: HandoffProps) {
  const queryClient = useQueryClient();
  const [section,setSection]=useState("history");
  const [fromCn, setFromCn] = useState("");
  const [toCn, setToCn] = useState("");
  const [goal, setGoal] = useState("");
  const [done, setDone] = useState("");
  const [files, setFiles] = useState("");
  const [openQ, setOpenQ] = useState("");
  const [evidence, setEvidence] = useState("");
  const [nextStep, setNextStep] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const handoffsQ = useQuery({
    queryKey: ["handoffs", roomId],
    queryFn: () => api.listHandoffs({ roomId, limit: 40 }),
  });
  const handoffs = handoffsQ.data?.handoffs ?? [];
  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["handoffs", roomId] });
    queryClient.invalidateQueries({ queryKey: ["queue"] });
  };
  const create = useMutation({
    mutationFn: (kind: "handoff" | "review-return") =>
      api.createHandoff({
        id: `ho-${newRoomMsgId()}`,
        roomId,
        fromCn: kind === "review-return" ? toCn : fromCn,
        toCn: kind === "review-return" ? fromCn : toCn,
        goal: goal.trim(),
        done: done.trim(),
        files: files.trim(),
        openQuestions: openQ.trim(),
        evidence: evidence.trim(),
        nextStep: nextStep.trim(),
        kind,
      }),
    onSuccess: (_r, kind) => {
      setError("");
      setNotice(
        kind === "review-return"
          ? "审查发现已发回实现的人（进消息队列，投递状态在下面记录里看）。"
          : "交接卡已发送（进消息队列等投递），记录在下面，接手/退回/撤销都能点。",
      );
      invalidate();
    },
    onError: (e) => setError(e instanceof Error ? e.message : "交接卡没发出去，再试一次。"),
  });
  const setStatus = useMutation({
    mutationFn: (args: { id: string; status: "accepted" | "returned" | "revoked" }) =>
      api.updateHandoffStatus(args),
    onSuccess: invalidate,
    onError: (e) => setError(e instanceof Error ? e.message : "状态没改成，再试一次。"),
  });
  const field = (
    label: string,
    value: string,
    set: (v: string) => void,
    placeholder: string,
  ) => (
    <label className="block text-sm text-[var(--dim)]">
      {label}
      <textarea
        aria-label={`交接卡${label}`}
        placeholder={placeholder}
        rows={2}
        value={value}
        onChange={(e) => set(e.target.value)}
        className="mt-1 w-full rounded-xl bg-[var(--chat-bg)] px-3.5 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
      />
    </label>
  );
  const personSelect = (
    label: string,
    value: string,
    set: (v: string) => void,
  ) => (
    <label className="min-w-0 flex-1 text-sm text-[var(--dim)]">
      {label}
      <select
        aria-label={`交接：${label}`}
        value={value}
        onChange={(e) => set(e.target.value)}
        className="mt-1 min-h-[52px] w-full rounded-xl bg-[var(--chat-bg)] px-3 py-2.5 text-base text-[var(--text)] outline-none"
      >
        <option value="">选人</option>
        {[chiefCn, ...members.map((m) => m.cn)]
          .filter((v, i, arr) => arr.indexOf(v) === i)
          .map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
      </select>
    </label>
  );
  const statusLabel = (st: string) =>
    st === "sent"
      ? "已发送，等接手"
      : st === "accepted"
        ? "已接手"
        : st === "returned"
          ? "已退回"
          : "已撤销发送";
  return (
    <div className="obs-panel mt-2 space-y-2.5 rounded-[24px] bg-[var(--bubble-other)] p-3">
      <p className="text-sm leading-6 text-[var(--dim)]">
        独立会话交接：实现的人把资料卡发给审查的人，审查发现再发回。换人先看卡再接手；发送走消息队列，记录可撤销。
      </p>
      <div className="flex items-center justify-between gap-2"><span className="font-medium">交接记录 {handoffsQ.isPending ? "读取中…" : handoffsQ.isError && !handoffsQ.data ? "读取失败" : `${handoffs.length} 条`}</span><button type="button" aria-haspopup="dialog" className="min-h-[44px] px-1 text-[var(--accent)]" onClick={()=>setSection("edit")}>新建交接 ›</button></div>
      {handoffsQ.isError && !handoffsQ.data && <p role="alert" className="flex flex-wrap items-center gap-2 text-sm text-[var(--red)]">交接记录读取失败，不是没有记录。<button type="button" onClick={()=>handoffsQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button></p>}
      {handoffsQ.isError && handoffsQ.data && <p role="alert" className="flex flex-wrap items-center gap-2 text-sm text-[var(--red)]">交接记录刷新失败，下面是上次读到的。<button type="button" onClick={()=>handoffsQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button></p>}
      <BottomSheet open={section==="edit"||section==="preview"} title={section==="preview"?"核对交接资料":"编辑交接资料"} onClose={()=>setSection("history")}>
      <div className="space-y-3">
      <div className="flex items-center gap-2 text-sm"><span className="flex-1 break-all">{fromCn||"待选交出人"}</span><span aria-hidden="true">→</span><span className="flex-1 text-right break-all">{toCn||"待选接手人"}</span></div>
      <div className="flex items-center gap-2 text-sm"><span>已填写 {[goal,done,files,openQ,evidence,nextStep].filter(v=>v.trim()).length}/6</span><div className="h-2 flex-1 overflow-hidden rounded-full bg-[var(--surface-alt)]"><div className="h-full bg-[var(--accent)]" style={{width:`${[goal,done,files,openQ,evidence,nextStep].filter(v=>v.trim()).length/6*100}%`,transition:"width 200ms"}}/></div></div>
      <div hidden={section!=="edit"} className="space-y-2">
      <div className="flex gap-1.5">
        {personSelect("交出的人（实现）", fromCn, setFromCn)}
        {personSelect("接手的人（审查）", toCn, setToCn)}
      </div>
      {field("目标", goal, setGoal, "这件事要做成什么样")}
      {field("已做", done, setDone, "已经做到哪了")}
      {field("改动文件", files, setFiles, "改了哪些文件/产物")}
      {field("未决问题", openQ, setOpenQ, "还没定的、卡住的")}
      {field("证据", evidence, setEvidence, "证据链接/测试结果")}
      {field("下一位要做的事", nextStep, setNextStep, "接手后先做什么")}
      <button type="button" className="min-h-[48px] w-full text-[var(--accent)]" onClick={()=>setSection("preview")}>核对交接资料 ›</button></div>
      <div hidden={section!=="preview"} className="space-y-3"><button type="button" className="min-h-[44px] px-1 text-[var(--accent)]" onClick={()=>setSection("edit")}>‹ 返回编辑</button>
      <div className="rounded-2xl bg-[var(--chat-bg)] px-4 py-3 text-[14px] leading-6 text-[var(--dim)] [overflow-wrap:anywhere]">
        <p className="font-semibold text-[var(--text)]">交接资料卡（预览）</p>
        <p>{fromCn || "（交出的人）"} → {toCn || "（接手的人）"}</p>
        {goal && <p>目标：{goal}</p>}
        {done && <p>已做：{done}</p>}
        {files && <p>改动文件：{files}</p>}
        {openQ && <p>未决问题：{openQ}</p>}
        {evidence && <p>证据：{evidence}</p>}
        {nextStep && <p>下一位要做的事：{nextStep}</p>}
      </div>
      <div className="flex gap-1.5">
        <button
          type="button"
          aria-label="发送交接卡"
          disabled={create.isPending || !fromCn || !toCn || fromCn === toCn}
          onClick={() => create.mutate("handoff")}
          className="flex min-h-[56px] flex-1 items-center justify-center rounded-2xl bg-[var(--accent)] px-4 py-3 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
        >
          发送交接卡
        </button>
        <button
          type="button"
          aria-label="审查发现发回实现的人"
          disabled={create.isPending || !fromCn || !toCn || fromCn === toCn}
          onClick={() => create.mutate("review-return")}
          className="flex min-h-[56px] flex-1 items-center justify-center rounded-2xl bg-[var(--chat-bg)] px-4 py-3 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50"
        >
          审查发现发回
        </button>
      </div>
      {notice && <p role="status" className="text-sm font-medium text-[var(--text)]">{notice}</p>}
      </div>{error && <p role="alert" className="text-sm text-[var(--red)] [overflow-wrap:anywhere]">{error}</p>}</div></BottomSheet>
      {handoffs.length > 0 && (
        <div className="space-y-2 border-t border-[var(--border)] pt-2.5">
          <p className="text-sm font-semibold text-[var(--text)]">交接记录</p>
          {handoffs.map((h) => (
            <div key={h.id} className="rounded-2xl bg-[var(--chat-bg)] px-4 py-3">
              <p className="flex flex-wrap items-baseline gap-x-2 text-[14px] leading-6">
                <span className="font-semibold text-[var(--text)]">
                  {h.kind === "review-return" ? "审查发回" : "交接"} · {h.fromCn} → {h.toCn}
                </span>
                <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--dim)]">
                  {statusLabel(h.status)}
                </span>
                <span className="tabular-nums text-[13px] text-[var(--faint)]">
                  {clockText(h.createdAt)}
                </span>
              </p>
              {(h.goal || h.nextStep) && (
                <p className="mt-0.5 break-words text-[14px] leading-6 text-[var(--dim)]">
                  {h.goal && `目标：${h.goal} `}
                  {h.nextStep && `下一位：${h.nextStep}`}
                </p>
              )}
              {h.status === "sent" && (
                <div className="mt-2 flex flex-wrap gap-1.5">
                  <button
                    type="button"
                    aria-label={`接手交接卡：${h.fromCn}给${h.toCn}`}
                    disabled={setStatus.isPending}
                    onClick={() => setStatus.mutate({ id: h.id, status: "accepted" })}
                    className="flex min-h-[48px] items-center rounded-full bg-[var(--accent)] px-4 py-2 text-[14px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
                  >
                    接手
                  </button>
                  <button
                    type="button"
                    aria-label={`退回交接卡：${h.fromCn}给${h.toCn}`}
                    disabled={setStatus.isPending}
                    onClick={() => setStatus.mutate({ id: h.id, status: "returned" })}
                    className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-medium text-[var(--text)] disabled:opacity-50"
                  >
                    退回
                  </button>
                  <button
                    type="button"
                    aria-label={`撤销发送交接卡：${h.fromCn}给${h.toCn}`}
                    disabled={setStatus.isPending}
                    onClick={() => setStatus.mutate({ id: h.id, status: "revoked" })}
                    className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-medium text-[var(--red)] disabled:opacity-50"
                  >
                    撤销发送
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
