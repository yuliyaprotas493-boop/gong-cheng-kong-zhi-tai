// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 10609–10993 行。
import { type ApprovalCard, ApprovedTabs, DetailLine, FIELDS, ListMoreFooter, listTimeLabel, MarkdownText, sessionAgentLabel, type Snapshot, TOP_CARD_INITIAL, useDecisionsCtx, useListLimit, usePrefsCtx } from "./index";
import { api, BottomSheet, plainApproval, type ReactNode, useEffect, useMutation, useQuery, useQueryClient, useState } from "./externals";

export function ApprovalCards({ snap, chiefCn: chiefKey }: { snap: Snapshot; chiefCn: string }) {
  const { displayName } = usePrefsCtx();
  const chiefCn = displayName(chiefKey);
  const queryClient = useQueryClient();
  const { hidden: decidedHidden, decide: decideCard } = useDecisionsCtx();
  const [approverMode, setApproverMode] = useState<"me" | "lead">("me");
  const [error, setError] = useState(""); const [category,setCategory]=useState("all"); const [pending,setPending]=useState<Parameters<typeof api.decideApproval>[0]|null>(null);
  const [notice, setNotice] = useState("");
  const [answers, setAnswers] = useState<Record<string, Record<string, { selected: string[]; custom: string }>>>({});
  // 后果预览：碰到/聚焦处置按钮先展开「点了会怎样」，点选流程不变。
  const [preview, setPreview] = useState<Record<string, string>>({});
  const showPreview = (id: string, text: string) => setPreview((cur) => ({ ...cur, [id]: text }));
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const approvalsQ = useQuery({
    queryKey: ["approvals"],
    queryFn: () => api.getApprovals({}),
    refetchInterval: 10000,
    refetchIntervalInBackground: false,
  });
  const roomsQ = useQuery({
    queryKey: ["rooms"],
    queryFn: () => api.getRooms({}),
    refetchInterval: 20000,
    refetchIntervalInBackground: false,
  });
  const leads = (roomsQ.data?.rooms ?? [])
    .filter((r) => r.kind !== "single" && r.leadCn && r.leadCn !== chiefCn)
    .map((r) => ({ room: r.title, leadCn: r.leadCn }));
  const leadCn = leads[0]?.leadCn ?? chiefCn;
  const approver = approverMode === "me" ? "我" : leadCn;
  const decide = useMutation({
    mutationFn: (args: Parameters<typeof api.decideApproval>[0]) => api.decideApproval(args),
    onSuccess: (_r, args) => {
      setError("");
      setNotice(
        `已${args.kind === "allow" || args.kind === "approve_plan" ? "批准" : args.kind === "deny" ? "拒绝" : args.kind === "answer" ? "答题" : "退回继续规划"}（${args.approver}），结果已回写执行者。`,
      );
      queryClient.invalidateQueries({ queryKey: ["approvals"] });
      queryClient.invalidateQueries({ queryKey: ["live"] });
      queryClient.invalidateQueries({ queryKey: ["decisions"] });
    },
    onError: (e) => {
      setNotice("");
      setError(`没批成：${e instanceof Error ? e.message : "服务异常"}。请重试。`);
    },
  });
  const hookCards = approvalsQ.data?.cards ?? [];
  const hookKeys = new Set(hookCards.map((c) => `${c.agent}|${c.summary}`));
  const sessionCards = snap.sessionsLive.waitingForYou.filter((w, i, arr) => {
    if (decidedHidden.has(`approval:${w.id}`)) return false;
    if (hookKeys.has(`${w.agent}|${w.text}`)) return false;
    // 同一个人同一件事只留一张, 不重复上屏
    return arr.findIndex((x) => x.agent === w.agent && x.text === w.text) === i;
  });
  const history = approvalsQ.data?.history ?? [];
  const kindWord = (k: string) =>
    k === "question" ? "提问" : k === "plan" ? "计划审批" : "权限审批";
  const primaryBtn =
    "approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50";
  const plainBtn =
    "approve-act flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50";
  const cardShell = (key: string, head: ReactNode, body: ReactNode) => (
    <li key={key} className="approve-card py-3">
      {head}
      {body}
    </li>
  );
  const renderHookCard = (c: ApprovalCard) => {
    const myAnswers = answers[c.id] ?? {};
    const reason = reasons[c.id] ?? "";
    const setAnswer = (q: string, patch: Partial<{ selected: string[]; custom: string }>) =>
      setAnswers((cur) => ({
        ...cur,
        [c.id]: {
          ...(cur[c.id] ?? {}),
          [q]: { selected: [], custom: "", ...(cur[c.id]?.[q] ?? {}), ...patch },
        },
      }));
    return cardShell(
      c.id,
      <p className="flex flex-wrap items-baseline gap-x-2 text-[15px] leading-6">
        <span className="shrink-0 font-semibold text-[var(--text)]">{sessionAgentLabel(c.agent)}</span>
        <span className="shrink-0 rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--accent)]">
          {kindWord(c.kind)}
        </span>
        <span className="text-[13px] text-[var(--dim)]">归口：{leadCn}（统筹/负责人）· 你也能批</span>
        {c.createdAtMs > 0 && (
          <span className="shrink-0 tabular-nums text-[12px] text-[var(--faint)]">
            {listTimeLabel(new Date(c.createdAtMs).toISOString())}
          </span>
        )}
      </p>,
      <>
        {(() => {
          const plain = plainApproval({ agent: sessionAgentLabel(c.agent), kind: c.kind, toolName: c.toolName, text: c.summary, leadCn });
          return (
            <>
              <p className="mt-1 text-[16px] font-semibold leading-6 text-[var(--text)]">{plain.title}</p>
              <p className="mt-0.5 text-[15px] leading-6 text-[var(--text)]">{plain.what}</p>
              <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{plain.why}</p>
            </>
          );
        })()}
        {c.detail && (
          <pre className="mt-1.5 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-[13px] leading-5 text-[var(--text)]">
            {c.detail}
          </pre>
        )}
        {c.cwd && <p className="mt-1 break-all text-[13px] leading-5 text-[var(--dim)]">目录：{c.cwd}</p>}
        {c.plan && (
          <div className="mt-1.5 max-h-56 overflow-auto rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5">
            <MarkdownText text={c.plan} />
          </div>
        )}
        {c.partial && (
          <p role="alert" className="mt-1.5 text-[14px] font-medium leading-6 text-[var(--red)]">
            这张卡原文不全，不能批准。只能拒绝，或跳回原会话看全文。
          </p>
        )}
        {c.kind === "question" && c.questions.map((q) => (
          <div key={q.question} className="mt-2.5">
            <p className="text-[15px] font-medium leading-6 text-[var(--text)]">{q.question}</p>
            <div className="mt-1.5 flex flex-wrap gap-2">
              {q.options.map((o) => {
                const on = (myAnswers[q.question]?.selected ?? []).includes(o);
                return (
                  <button
                    key={o}
                    type="button"
                    aria-pressed={on}
                    aria-label={`选「${o}」回答：${q.question}`}
                    onClick={() =>
                      setAnswer(q.question, {
                        selected: on
                          ? (myAnswers[q.question]?.selected ?? []).filter((x) => x !== o)
                          : [...(myAnswers[q.question]?.selected ?? []), o],
                      })
                    }
                    className={`approve-chip flex min-h-[48px] items-center rounded-full px-4 py-2 text-[14px] font-semibold ${
                      on ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
                    }`}
                  >
                    {o}
                  </button>
                );
              })}
            </div>
            <input
              type="text"
              aria-label={`补充回答：${q.question}`}
              placeholder="补充一句（可选）"
              value={myAnswers[q.question]?.custom ?? ""}
              onChange={(e) => setAnswer(q.question, { custom: e.target.value })}
              className="mt-2 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
            />
          </div>
        ))}
        {(c.kind !== "question" || c.partial) && (
          <input
            {...FIELDS.decideApproval.message}
            type="text"
            aria-label="拒绝或退回的理由（可选）"
            placeholder="拒绝/退回理由（可选，会带给执行者）"
            value={reason}
            onChange={(e) => setReasons((cur) => ({ ...cur, [c.id]: e.target.value }))}
            className="mt-2.5 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
          />
        )}
        <div className="mt-2.5 flex flex-wrap gap-2">
          {c.kind === "permission" && !c.partial && (
            <button type="button" aria-label={`批准${sessionAgentLabel(c.agent)}的权限申请`} disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后立刻放行，他接着干。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后立刻放行，他接着干。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后立刻放行，他接着干。")}
              onClick={() => setPending({ cardId: c.id, kind: "allow", approver, message: "", answers: {}, partial: c.partial })}
              className={primaryBtn}>批准</button>
          )}
          {c.kind === "plan" && !c.partial && (
            <button type="button" aria-label="批准这个计划" disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后他按这个计划开工。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后他按这个计划开工。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后他按这个计划开工。")}
              onClick={() => setPending({ cardId: c.id, kind: "approve_plan", approver, message: "", answers: {}, partial: c.partial })}
              className={primaryBtn}>批准计划</button>
          )}
          {c.kind === "question" && !c.partial && (
            <button type="button" aria-label="提交答案" disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后答案回写给他，他按答案接着干。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后答案回写给他，他按答案接着干。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后答案回写给他，他按答案接着干。")}
              onClick={() => {
                const filled = Object.fromEntries(
                  c.questions.map((q) => [q.question, myAnswers[q.question] ?? { selected: [], custom: "" }]),
                );
                if (c.questions.some((q) => {
                  const a = filled[q.question];
                  return !a || (a.selected.length === 0 && !a.custom.trim());
                })) {
                  setError("每道题先选一个或补一句，再提交。");
                  return;
                }
                setPending({ cardId: c.id, kind: "answer", approver, message: "", answers: filled, partial: c.partial });
              }}
              className={primaryBtn}>提交答案</button>
          )}
          {c.kind === "plan" ? (
            <button type="button" aria-label="退回继续规划" disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后计划退回，他改完再交。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后计划退回，他改完再交。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后计划退回，他改完再交。")}
              onClick={() => setPending({ cardId: c.id, kind: "keep_planning", approver, message: reason, answers: {}, partial: c.partial })}
              className={plainBtn}>继续规划</button>
          ) : (
            <button type="button" aria-label={`拒绝${sessionAgentLabel(c.agent)}的申请`} disabled={decide.isPending}
              onFocus={() => showPreview(c.id, "点了会怎样：先核对一次，确认后不放行，他换办法或等指示。")}
              onMouseEnter={() => showPreview(c.id, "点了会怎样：先核对一次，确认后不放行，他换办法或等指示。")}
              onTouchStart={() => showPreview(c.id, "点了会怎样：先核对一次，确认后不放行，他换办法或等指示。")}
              onClick={() => setPending({ cardId: c.id, kind: "deny", approver, message: reason, answers: {}, partial: c.partial })}
              className={plainBtn}>拒绝</button>
          )}
        </div>
        <div className={`approve-consequence ${preview[c.id] ? "open" : ""}`} aria-live="polite">
          <div className="approve-consequence-inner">
            <p className="text-[13px] leading-5 text-[var(--dim)]">{preview[c.id] ?? ""}</p>
          </div>
        </div>
      </>,
    );
  };
  const total = hookCards.length + sessionCards.length; const matches=(k:string)=>category==="all"||category===k;
  // 顶部卡限量（加速前端25）：筛选后 hook+session 合并口径限量，
  // 标题/分类「全部」仍全量；切分类复位展开态防计数错位（免费池意见亲核采）。
  const hookShownAll = hookCards.filter(c=>matches(c.kind));
  const sessionShownAll = sessionCards.filter(w=>matches(w.kind));
  const filteredTotal = hookShownAll.length + sessionShownAll.length;
  const list = useListLimit(filteredTotal, TOP_CARD_INITIAL);
  const historyList = useListLimit(history.length, TOP_CARD_INITIAL);
  useEffect(() => { list.reset(); }, [category]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <section aria-label="审批与提问" className="grp px-5 py-4">
      <p className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-[17px] font-bold leading-6 text-[var(--text)]">
          {total > 0 ? `${total} 件等批准/回答` : "没有等批准的"}
        </span>
        <span className="text-[13px] text-[var(--dim)]">
          你点一个选项就行 · 也可以交给{leadCn}定
        </span>
      </p>
      {leads.length > 0 && (
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          频道负责人：{leads.map((l) => `${l.room} ${l.leadCn}`).join(" · ")}
        </p>
      )}
      {approvalsQ.data?.hookInstalled === false && (
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          有些申请在这里还批不了, 卡上会写清交给谁, 不用你去别处找。
        </p>
      )}
      {total > 0 && (
        <div className="mt-2 flex gap-2" role="group" aria-label="谁来批">
          {([["me", "我自己批"], ["lead", `${leadCn}批`]] as const).map(([mode, label]) => (
            <button
              key={mode}
              type="button"
              aria-pressed={approverMode === mode}
              aria-label={`以${label}的名义处置`}
              onClick={() => setApproverMode(mode)}
              className={`approve-chip flex min-h-[48px] flex-1 items-center justify-center rounded-full px-4 py-2 text-[14px] font-semibold ${
                approverMode === mode ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
      )}
      {notice && <p role="status" className="mt-2 text-[14px] font-medium text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="mt-2 text-[14px] text-[var(--red)]">{error}</p>}
      {approvalsQ.data?.error && (
        <p className="mt-1 text-[13px] leading-5 text-[var(--amber)]">{approvalsQ.data.error}</p>
      )}
      <ApprovedTabs label="审批分类" value={category} onChange={setCategory} items={[{id:"all",label:`全部 ${total}`},...[["permission","权限"],["plan","计划"],["question","提问"],["history","历史"]].map(([id,label])=>({id,label}))]}/>
      {category==="history"?null:total === 0 ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          现在没有会话等你批准或回答。有人申请权限、提问或交计划，这里会出现卡，你或{leadCn}都能批；超时没人批就交回原客户端，不擅自放行。
        </p>
      ) : (
        <ul className="grp-divide mt-1 border-t border-[var(--border)]">
          {hookShownAll.slice(0, list.limit).map(renderHookCard)}
          {sessionShownAll.slice(0, Math.max(0, list.limit - hookShownAll.length)).map((w, i) => {
            const plain = plainApproval({
              agent: sessionAgentLabel(w.agent),
              kind: w.kind,
              text: `${w.title} ${w.text}`,
              leadCn,
            });
            return cardShell(
              w.id || `session-${i}`,
              <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
                {plain.title}
              </p>,
              <>
                <p className="mt-1 text-[15px] leading-6 text-[var(--text)]">{plain.what}</p>
                <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{plain.why}</p>
                {w.questions.map((q) => (
                  <p key={q.question} className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
                    他问的是：{q.question}
                    {q.options.length > 0 ? `（备选：${q.options.join(" / ")}）` : ""}
                  </p>
                ))}
                <div className="mt-2.5 flex flex-col gap-2">
                  {plain.options.map((o, oi) => (
                    <button
                      key={o.label}
                      type="button"
                      aria-label={`${o.label}：${o.effect}`}
                      onClick={() =>
                        void decideCard({
                          key: `approval:${w.id}`,
                          title: plain.title,
                          option: o.label,
                          messageText: `审批处置：${plain.title}。我选「${o.label}」（${o.effect}）。请按这个处置并回写执行者；原文：${w.text || w.title}`,
                        }).catch((e: unknown) =>
                          setError(`没记上：${e instanceof Error ? e.message : "服务异常"}。卡还在。`),
                        )
                      }
                      className={`approve-opt flex min-h-[52px] flex-col items-start justify-center rounded-2xl px-4 py-2 text-left ${oi === 0 ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"}`}
                    >
                      <span className="text-[15px] font-semibold leading-5">{o.label}</span>
                      <span className={`approve-effect text-[13px] leading-5 ${oi === 0 ? "opacity-80" : "text-[var(--dim)]"}`}>{o.effect}</span>
                    </button>
                  ))}
                </div>
                <details className="approve-raw mt-2">
                  <summary className="flex min-h-[48px] cursor-pointer items-center text-[14px] font-medium text-[var(--dim)]">
                    看原文（不用看也能批）
                  </summary>
                  <div className="rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-[13px] leading-5 text-[var(--text)]">
                    {(w.text || w.title) && <p className="break-all">{w.text || w.title}</p>}
                    {w.plan && <MarkdownText text={w.plan} />}
                    {w.answerHow && <p className="mt-1 break-all text-[var(--dim)]">{w.answerHow}</p>}
                    {w.jumpCommand && <p className="mt-1 break-all text-[var(--dim)]">跳回原会话：{w.jumpCommand}{w.cwd ? `（目录 ${w.cwd}）` : ""}</p>}
                  </div>
                </details>
              </>,
            );
          })}
        </ul>
      )}
      {category!=="history"&&total > 0 && (
        <ListMoreFooter label="审批与提问" total={filteredTotal} list={list} />
      )}
      {(category==="history"||category==="all")&&history.length > 0 && (
        <div className="mt-2 border-t border-[var(--border)] pt-2">
          <p className="text-[14px] font-semibold text-[var(--text)]">最近批过的</p>
          <ul className="mt-1 space-y-1">
            {history.slice(0, historyList.limit).map((h) => (
              <li key={h.id} className="flex flex-wrap gap-x-2 text-[13px] leading-5 text-[var(--dim)]">
                <span className="font-medium text-[var(--text)]">{sessionAgentLabel(h.agent)}</span>
                <span className="min-w-0 flex-1">{h.summary || kindWord(h.kind)}</span>
                <span>
                  {h.decisionKind === "allow" || h.decisionKind === "approve_plan"
                    ? "已批准"
                    : h.decisionKind === "deny"
                      ? "已拒绝"
                      : h.decisionKind === "answer"
                        ? "已答题"
                        : h.decisionKind === "keep_planning"
                          ? "退回规划"
                          : h.decisionKind
                            ? h.decisionKind
                            : "超时交回原客户端"}
                  {h.approver ? ` · ${h.approver}批` : ""}
                  {h.settledAtMs > 0 ? ` · ${listTimeLabel(new Date(h.settledAtMs).toISOString())}` : ""}
                </span>
              </li>
            ))}
          </ul>
          <ListMoreFooter label="最近批过的" total={history.length} list={historyList} />
        </div>
      )}
      <BottomSheet open={!!pending} title="核对审批决定" onClose={()=>{if(!decide.isPending)setPending(null)}}>{pending&&<div className="space-y-3"><DetailLine label="审批人" value={pending.approver}/><DetailLine label="操作" value={pending.kind}/><p className="whitespace-pre-wrap break-words">{hookCards.find(c=>c.id===pending.cardId)?.summary||"原申请已变化"}</p>{hookCards.find(c=>c.id===pending.cardId)?.detail&&<pre className="whitespace-pre-wrap break-all text-sm">{hookCards.find(c=>c.id===pending.cardId)?.detail}</pre>}{hookCards.find(c=>c.id===pending.cardId)?.plan&&<MarkdownText text={hookCards.find(c=>c.id===pending.cardId)!.plan}/>} {pending.message&&<p>{pending.message}</p>}{Object.entries<{selected:string[];custom:string}>(pending.answers||{}).map(([q,v])=><div key={q}><p>{q}</p><p className="text-sm">{v.selected.join("、")} {v.custom}</p></div>)}<button type="button" className={primaryBtn} disabled={decide.isPending||!hookCards.some(c=>c.id===pending.cardId&&(!c.partial||!["allow","approve_plan","answer"].includes(pending.kind)))} onClick={()=>{const args=pending;setPending(null);decide.mutate(args)}}>确认审批</button></div>}</BottomSheet>
    </section>
  );
}