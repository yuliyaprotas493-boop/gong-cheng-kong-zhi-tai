// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 9795–10148 行。
import { ApprovedTabs, Avatar, type Bot, cleanRecordText, clockText, FIELDS, HomePageRow, HomeSubpage, ListMoreFooter, plainTaskTitle, type Snapshot, STATUS_LABEL, type Task, taskStale, TOP_CARD_INITIAL, useListLimit, usePrefsCtx } from "./index";
import { api, BottomSheet, useQuery, useQueryClient, useState } from "./externals";

// ---------- 处置卡 / 互发 / 事件流 / 记忆审计 / 截屏 / 远程 ----------
// 审美沿用现行 grp/胶囊样式，不新增视觉令牌；头像用现有 Avatar。
export function DispositionCards({ snap, bots, chiefCn }: { snap: Snapshot; bots: Bot[]; chiefCn: string }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const roomsQ = useQuery({ queryKey: ["rooms"], queryFn: () => api.getRooms({}) });
  const logQ = useQuery({ queryKey: ["dispositions"], queryFn: () => api.getDispositions({}) });
  const leads = (roomsQ.data?.rooms ?? [])
    .filter((r) => r.kind !== "single" && r.leadCn && r.leadCn !== chiefCn)
    .map((r) => r.leadCn);
  const actors: string[] = ["我", chiefCn, ...[...new Set<string>(leads)]];
  const [section,setSection]=useState("stuck"); const [selected,setSelected]=useState(""); const [pending,setPending]=useState<"resume"|"reassign"|"cancel"|null>(null); const [note,setNote]=useState("");
  const [actor, setActor] = useState(chiefCn); // 默认统筹处置, 不默认推给绽
  const [reassignTo, setReassignTo] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const nowMs = Date.now();
  const stuck = snap.tasks.filter(
    (t) =>
      t.status === "FAILED" ||
      t.status === "停滞/待输入" ||
      t.status === "BLOCKED" ||
      taskStale(t, nowMs),
  );
  // 加速前端31：处置区卡住件真数据近400件（BLOCKED为主）原全量渲染，
  // 桌面任务页+手机背景区共用本组件，照顶部卡口径 initial=10 限量；
  // 先按状态筛选再限量，标题「N 件卡住」全量不变，页脚可展开全部。
  const stuckList = useListLimit(stuck.length, TOP_CARD_INITIAL);
  // 加速前端36：处置历史原全量渲染（logQ dispositions），照卡住件同口径
  // initial=10 限量；先取全量数组同源 total 再 slice，页脚可展开全部，
  // 空态判定仍全量，标题「N 件卡住」不受影响。
  const dispositions = logQ.data?.dispositions ?? [];
  const logList = useListLimit(dispositions.length, TOP_CARD_INITIAL);
  const act = async (t: Task, op: "resume" | "reassign" | "cancel") => {
    const toKey = reassignTo[t.id] ?? "";
    if (op === "reassign" && !toKey) { setError("改派先选接手的人。"); return; }
    setBusy(`${t.id}-${op}`); setError(""); setDone("");
    try {
      const out = await api.disposeTask({
        taskId: t.id, op, actor,
        toOwner: op === "reassign" ? toKey : "",
        toOwnerCn: op === "reassign" ? displayName(toKey) : "",
        ownerCn: t.owner ? displayName(t.owner) : "",
        note: note.trim(),
      });
      setDone(`已处置：影响 ${out.affected.length} 条，指令${out.queueStatus === "queued" ? "已入队等投递" : out.queueStatus}。`);
      await queryClient.invalidateQueries({ queryKey: ["live"] });
      await queryClient.invalidateQueries({ queryKey: ["dispositions"] });
      await queryClient.invalidateQueries({ queryKey: ["queue-board"] });
    } catch (e) {
      // 乐观更新失败回滚：界面没先改状态，失败明说，卡原样保留。
      setError(`处置没成，已回滚：${e instanceof Error ? e.message : "服务异常"}。卡还在，可以重试。`);
    } finally { setBusy(""); }
  };
  const taskById = new Map<string, Task>(snap.tasks.map((x) => [x.id, x]));
  const waitsOf = (t: Task): string => {
    const deps = t.dependsOn
      .map((id) => taskById.get(id))
      .filter((d): d is Task => !!d && d.status !== "DONE");
    if (deps.length > 0)
      return `等 ${deps.map((d) => `${displayName(d.owner) || "没主人"} 的「${plainTaskTitle(d)}」`).join("、")}`;
    const ownerBot = bots.find((b) => b.name === t.owner);
    if (ownerBot?.running) return `${displayName(t.owner)} 正在忙别的`;
    return "等谁未知（数据源没给）";
  };
  return (
    <section aria-label="任务处置区" className="grp mb-3 px-4 py-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-[17px] font-bold text-[var(--text)]">处置区</h3>
        <span className="text-[13px] text-[var(--dim)]">
          {stuck.length > 0 ? `${stuck.length} 件卡住, 统筹在处置，不用你管` : "没有卡住的任务"}
        </span>
        <span className="ml-auto flex flex-wrap gap-1.5" role="group" aria-label="谁来处置">
          {actors.map((a) => (
            <button key={a} type="button" aria-label={`谁来处置：${a === "我" ? "我自己" : a === chiefCn ? `统筹 ${a}` : `负责人 ${a}`}`} aria-pressed={actor === a} onClick={() => setActor(a)}
              className={`min-h-[48px] rounded-full px-3 text-[13px] font-medium ${actor === a ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"}`}>
              {a === "我" ? "我自己" : a === chiefCn ? `统筹 ${a}` : `负责人 ${a}`}
            </button>
          ))}
        </span>
      </div>
      {stuck.length === 0 && (
        <p className="mt-1 text-[14px] leading-5 text-[var(--dim)]">
          没有卡住的活。真卡住了统筹先处置, 不推给你; 你想插手再点开看。
        </p>
      )}
      {stuck.length > 0 && (
        <p className="mt-1 text-[14px] leading-5 text-[var(--dim)]">
          起因：这几件没走通或久没动静。现在：统筹按续跑、改派、取消处置。你要决定：不用管, 处置完报结果。
        </p>
      )}
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {done && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{done}</p>}
<ApprovedTabs label="异常处置" items={[{"id": "stuck", "label": "当前异常"}, {"id": "log", "label": "处置历史"}]} value={section} onChange={(v) => { setSection(v); stuckList.reset(); logList.reset(); }}/><div hidden={section!=="stuck"}>
      <div className="grp-divide mt-1">
        {stuck.slice(0, stuckList.limit).map((t) => (
          <div key={t.id} id={`disposition-${t.id}`} className="py-3">
            <button className="flex min-h-[48px] w-full items-center justify-between gap-2 text-left" onClick={()=>{setSelected(t.id);setPending(null);setNote("")}}><span className="min-w-0 break-words font-medium">{plainTaskTitle(t)}</span><span className="text-xs text-[var(--dim)]">{STATUS_LABEL[t.status]} ›</span></button>{selected===t.id&&<BottomSheet open={selected===t.id} title="异常任务处置" onClose={()=>{setSelected("");setPending(null)}}><div className="space-y-3 py-3"><strong>{plainTaskTitle(t)}</strong><div className="space-y-2">{t.dependsOn.map(id=>{const d=taskById.get(id);return d&&d.status!=="DONE"?<div key={id} className="rounded-lg border border-[var(--border)] p-2 text-center text-sm">{plainTaskTitle(d)} · {STATUS_LABEL[d.status]}<div aria-hidden="true">↓</div></div>:null})}<div className="rounded-lg border border-[var(--border)] p-2 text-center text-sm">{plainTaskTitle(t)}</div></div>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              主人 {t.owner ? displayName(t.owner) : "没登记"} · {STATUS_LABEL[t.status]}
              {t.lastActivityAt ? ` · 最后动静 ${clockText(t.lastActivityAt)}` : " · 最后动静未知"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              原指令：{t.acceptance ? cleanRecordText(t.acceptance) : "数据源没给原指令，未知"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
              卡住原因：{t.statusNote ? cleanRecordText(t.statusNote) : "暂无说明"}
            </p>
            <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">{waitsOf(t)}</p>
            <div className="mt-2 flex flex-wrap items-center gap-2">
              <button type="button" disabled={!!busy} onClick={() => setPending("resume")}
                className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)] disabled:opacity-50">
                {busy === `${t.id}-resume` ? "续跑中…" : "续跑"}
              </button>
              <select aria-label={`改派给谁：${plainTaskTitle(t)}`} value={reassignTo[t.id] ?? ""}
                onChange={(e) => setReassignTo((cur) => ({ ...cur, [t.id]: e.target.value }))}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
                <option value="">改派给…</option>
                {bots.filter((b) => b.name !== t.owner).map((b) => (
                  <option key={b.name} value={b.name}>{displayName(b.name)}</option>
                ))}
              </select>
              <button type="button" disabled={!!busy} onClick={() => setPending("reassign")}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--text)] disabled:opacity-50">
                {busy === `${t.id}-reassign` ? "改派中…" : "改派"}
              </button>
              <button type="button" disabled={!!busy} onClick={() => setPending("cancel")}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--red)] disabled:opacity-50">
                {busy === `${t.id}-cancel` ? "取消中…" : "取消整支"}
              </button>
            </div>{pending&&<div className="space-y-2"><p className="font-medium">核对：{pending==="resume"?"续跑":pending==="reassign"?"改派":"取消整支"}</p><textarea aria-label="处置原因" value={note} onChange={e=>setNote(e.target.value)} className="w-full rounded-lg bg-[var(--surface-alt)] p-2" placeholder="说明原因（可选）"/><button disabled={!!busy||(pending==="reassign"&&!reassignTo[t.id])} className="min-h-[48px] w-full rounded-lg bg-[var(--accent)] text-[var(--on-accent)]" onClick={()=>{if(pending){void act(t,pending);setPending(null)}}}>确认处置</button></div>}{error&&<p role="alert">{error}</p>}{done&&<p role="status">{done}</p>}</div></BottomSheet>}
          </div>
        ))}
      </div>
      <ListMoreFooter label="卡住任务" total={stuck.length} list={stuckList} />
      </div>
      {dispositions.length > 0 && (
        <div hidden={section!=="log"}>
          <div className="grp-divide">
            {dispositions.slice(0, logList.limit).map((d) => {
              const task = snap.tasks.find((t) => t.id === d.taskId);
              return (
                <p key={d.id} className="py-2 text-[13px] leading-5 text-[var(--dim)]">
                  {clockText(d.createdAt)} · {d.actor} {d.op === "resume" ? "续跑" : d.op === "reassign" ? `改派给 ${displayName(d.toOwner)}` : "取消整支"}
                  「{task ? plainTaskTitle(task) : "一条活"}」
                  {task && (task.status === "DONE" || task.status === "CANCELLED") ? " · 已终局，不能再处置" : ""}
                  {d.note ? ` · ${d.note}` : ""}
                </p>
              );
            })}
          </div>
          <ListMoreFooter label="处置历史" total={dispositions.length} list={logList} />
        </div>
      )}
    </section>
  );
}

export function AgentMsgSection({ bots }: { bots: Bot[] }) {
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const discQ = useQuery({ queryKey: ["member-discovery"], queryFn: () => api.getMemberDiscovery({}) });
  const queueQ = useQuery({
    queryKey: ["agent-msg-queue"],
    queryFn: () => api.getQueue({ status: "", limit: 200 }),
    refetchInterval: 20000,
  });
  const [action,setAction]=useState(""); const [discover,setDiscover]=useState(false);
  const [fromCn, setFromCn] = useState("");
  const [toCn, setToCn] = useState("");
  const [text, setText] = useState("");
  const [channel, setChannel] = useState<"free" | "subscription" | "metered">("subscription");
  const [allowMetered, setAllowMetered] = useState(false);
  const [replyTo, setReplyTo] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const names = bots.map((b) => displayName(b.name));
  const send = async () => {
    if (!fromCn || !toCn || !text.trim()) { setError("选好发件人、收件人，写一句话再发。"); return; }
    setError(""); setNotice("");
    try {
      const out = await api.sendAgentMessage({
        id: `am-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
        fromCn, toCn, text: text.trim(), replyTo, channel, allowMetered,
      });
      setNotice(out.gated ? `闸门拦下：${out.gated}` : `已入队：${fromCn} → ${toCn}，等投递。`);
      setText(""); setReplyTo("");
      await queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] });
      await queryClient.invalidateQueries({ queryKey: ["queue-board"] });
      await queryClient.invalidateQueries({ queryKey: ["member-discovery"] });
    } catch (e) {
      setError(`没发出去：${e instanceof Error ? e.message : "服务异常"}`);
    }
  };
  const entries = (queueQ.data?.entries ?? []).filter(
    (e) => names.includes(e.from) || names.includes(e.to),
  );
  const repliedIds = new Set(entries.map((e) => e.replyTo).filter(Boolean));
  const receiptOf = (e: (typeof entries)[number]): string =>
    e.status === "cancelled" ? "已取消"
    : e.status === "paused" ? `待我定放行${e.error ? `：${e.error}` : ""}`
    : e.status === "failed" ? `失败${e.error ? `：${e.error}` : ""}`
    : repliedIds.has(e.id) ? "已回复"
    : e.readAt ? `已读 ${clockText(e.readAt)}`
    : e.status === "delivered" ? "已送达，等回复"
    : "排队中，等投递";
  return (
    <section aria-label="队员互发" className="grp mb-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">队员互发</h3>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        成员互发记录。单日 {discQ.data?.dailyLimit ?? 20} 条、单链 {discQ.data?.chainLimit ?? 5} 层上限，超限进待我定。
      </p>
      <HomePageRow title="成员发现" value={`${discQ.data?.members.length??0} 人`} onClick={()=>setDiscover(true)}/>{discover&&<HomeSubpage title="成员发现" onClose={()=>setDiscover(false)} nested>
        <div className="grp-divide">
          {(discQ.data?.members ?? []).map((m) => (
            <div key={m.key} className="flex flex-wrap items-center gap-2 py-2">
              <Avatar name={m.key} size={36} />
              <span className="min-w-0 flex-1 text-[14px] leading-5 text-[var(--text)]">
                {displayName(m.key)}
                <span className="block text-[13px] text-[var(--dim)]">
                  {m.duty ? cleanRecordText(m.duty).slice(0, 60) : "职责未登记"} · {m.busy} · 今日已发 {m.sentToday} · {m.gate}
                </span>
              </span>
              <button type="button" onClick={() => {setToCn(displayName(m.key));setDiscover(false);}}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                发给他
              </button>
            </div>
          ))}
          {(discQ.data?.members.length ?? 0) === 0 && (
            <p className="py-2 text-[14px] text-[var(--dim)]">暂无成员名单。</p>
          )}
        </div>
      </HomeSubpage>}
      <div className="mt-2 flex flex-wrap gap-2">
        <select aria-label="发件队员" value={fromCn} onChange={(e) => {setFromCn(e.target.value);setReplyTo("");setAllowMetered(false);}}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">谁发…</option>
          {names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <select aria-label="收件队员" value={toCn} onChange={(e) => {setToCn(e.target.value);setReplyTo("");setAllowMetered(false);}}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="">发给谁…</option>
          {names.map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
        <select aria-label="渠道" value={channel} onChange={(e) => setChannel(e.target.value as typeof channel)}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[14px] text-[var(--text)]">
          <option value="free">免费</option>
          <option value="subscription">订阅</option>
          <option value="metered">非免费（按量）</option>
        </select>
      </div>
      {channel === "metered" && (
        <label className="mt-2 flex min-h-[48px] items-center gap-2 text-[14px] text-[var(--text)]">
          <input type="checkbox" checked={allowMetered} onChange={(e) => setAllowMetered(e.target.checked)} />
          显式放行非免费渠道（不勾就进待我定）
        </label>
      )}
      {replyTo && <p className="mt-1 text-[13px] text-[var(--dim)]">正在回复一条消息，线程串联。</p>}
      <div className="mt-2 flex gap-2">
        <input aria-label="互发内容" value={text} onChange={(e) => setText(e.target.value)}
          placeholder="派个小活或问一句" {...FIELDS.sendAgentMessage.text}
          className="min-h-[48px] min-w-0 flex-1 rounded-full bg-[var(--surface-alt)] px-4 text-[15px] text-[var(--text)] outline-none" />
        <button type="button" onClick={() => void send()}
          className="min-h-[48px] shrink-0 rounded-full bg-[var(--accent)] px-5 text-[15px] font-medium text-[var(--on-accent)]">
          发送
        </button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-[var(--red)]">{error}</p>}
      {notice && <p role="status" className="mt-2 text-sm text-[var(--dim)]">{notice}</p>}
      <div className="grp-divide mt-2">
        {entries.filter(e=>!fromCn||!toCn||(e.from===fromCn&&e.to===toCn)||(e.from===toCn&&e.to===fromCn)).slice().reverse().map((e) => (
          <div key={e.id} style={{display:"flex",flexDirection:"column",alignItems:e.from===fromCn?"flex-end":"flex-start",padding:"10px 0"}}>
            <p className="text-[14px] leading-5 text-[var(--text)]">
              {e.replyTo ? "↳ " : ""}{e.from} → {e.to}
            </p>
            <p style={{maxWidth:"90%",padding:"10px 12px",borderRadius:8,background:"var(--surface-alt)",whiteSpace:"pre-wrap",overflowWrap:"anywhere"}}>{e.text}</p>
            <p className="mt-0.5 text-[13px] text-[var(--dim)]">
              {clockText(e.createdAt)} · 状态：{receiptOf(e)}
            </p>
            <button type="button" className="min-h-[44px] text-sm" aria-label={`消息操作 ${e.id}`} onClick={()=>setAction(e.id)}>•••</button>{action===e.id&&<HomeSubpage title="消息操作" onClose={()=>setAction("")} nested><div className="space-y-2">
              {!e.readAt && e.status !== "cancelled" && (
                <button type="button" aria-label={`标已读：${e.from}发给${e.to}`}
                  onClick={() => void api.markAgentMsgRead({ id: e.id }).then(() => queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] }))}
                  className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                  标已读
                </button>
              )}
              <button type="button" aria-label={`回复：${e.from}发给${e.to}`}
                onClick={() => { setFromCn(e.to); setToCn(e.from); setReplyTo(e.id); setAction(""); setAllowMetered(false); }}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                回复
              </button>
              {e.status === "failed" && (
                <button type="button" aria-label={`重新发送：${e.from}发给${e.to}`}
                  onClick={() => void api.retryQueue({ id: e.id }).then(() => queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] })).catch((err: unknown) => setError(`重发没成：${err instanceof Error ? err.message : "服务异常"}`))}
                  className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-3 text-[13px] font-medium text-[var(--text)]">
                  重新发送
                </button>
              )}
            </div></HomeSubpage>}
          </div>
        ))}
        {entries.filter(e=>!fromCn||!toCn||(e.from===fromCn&&e.to===toCn)||(e.from===toCn&&e.to===fromCn)).length === 0 && (
          <p className="py-2 text-[14px] text-[var(--dim)]">还没有队员互发记录。</p>
        )}
      </div>
    </section>
  );
}

export function OverLimitCards() {
  const queryClient = useQueryClient();
  const queueQ = useQuery({
    queryKey: ["queue-board"],
    queryFn: () => api.getQueue({ status: "", limit: 200 }),
    refetchInterval: 20000,
  });
  const [error, setError] = useState(""); const [pending,setPending]=useState<{id:string;kind:"resume"|"cancel"}|null>(null); const [busy,setBusy]=useState(false); const [notice,setNotice]=useState("");
  const gated = (queueQ.data?.entries ?? []).filter(
    (e) => e.status === "paused" && e.error.includes("待我定"),
  );
  if (gated.length === 0 && !notice) return null;
  const op = async (id: string, kind: "resume" | "cancel") => {
    setError(""); setNotice("");setBusy(true);
    try {
      await api.queueOp({ id, op: kind });
      await queryClient.invalidateQueries({ queryKey: ["queue-board"] });
      await queryClient.invalidateQueries({ queryKey: ["agent-msg-queue"] });setNotice("操作已由服务确认");setPending(null);
    } catch (e) {
      setError(`没处理成：${e instanceof Error ? e.message : "服务异常"}`);
    } finally {setBusy(false);}
  };
  return (
    <section aria-label="互发超限待我定" className="grp mb-3 px-4 py-3.5">
      <h3 className="text-[17px] font-bold text-[var(--text)]">互发超限，等你放行</h3>
      {error && <p role="alert" className="mt-1 text-sm text-[var(--red)]">{error}</p>}
      <div className="grp-divide mt-1">
        {gated.map((e) => (
          <div key={e.id} className="py-3">
            <p className="text-[14px] leading-5 text-[var(--text)]">{e.from} → {e.to}：{cleanRecordText(e.text)}</p>
            <p className="mt-0.5 text-[13px] text-[var(--dim)]">{e.error}</p>
            <div className="mt-2 flex gap-2">
              <button type="button" onClick={()=>setPending({id:e.id,kind:"resume"})}
                className="min-h-[48px] rounded-full bg-[var(--accent)] px-4 text-[14px] font-medium text-[var(--on-accent)]">放行发送</button>
              <button type="button" onClick={()=>setPending({id:e.id,kind:"cancel"})}
                className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 text-[14px] font-medium text-[var(--red)]">丢弃</button>
            </div>
          </div>
        ))}
      </div>
      {notice&&<p role="status">{notice}</p>}<BottomSheet open={!!pending} title="核对消息处置" onClose={()=>{if(!busy)setPending(null)}}>{pending&&<div className="space-y-3"><p>{pending.kind==="resume"?"放行本条消息":"丢弃本条消息"}</p><p className="whitespace-pre-wrap break-words">{gated.find(e=>e.id===pending.id)?.text||"记录已变化，请重新核对"}</p>{error&&<p role="alert">{error}</p>}<button type="button" className="row-btn" disabled={busy||!gated.some(e=>e.id===pending.id)} onClick={()=>void op(pending.id,pending.kind)}>{busy?"处理中…":"确认处置"}</button></div>}</BottomSheet>
    </section>
  );
}