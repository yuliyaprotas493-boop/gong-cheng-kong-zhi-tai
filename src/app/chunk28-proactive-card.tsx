// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 8525–8841 行。
import { activityText, ageText, ApprovedTabs, cleanRecordText, CopyPathRow, DecidedRow, DetailLine, FreshLine, Icon, ICON, INDEX_DECISION_KEY, infraDecisionKey, ListMoreFooter, openGates, type Panel, parseTime, plainTaskTitle, type ProactiveItem, quotaAlertWindows, quotaAltKey, quotaDecisionKey, quotaWindowDecided, shortModel, type Snapshot, type Task, taskGroup, TOP_CARD_INITIAL, useDecisionsCtx, useListLimit, useNow, usePrefsCtx, waitingDecisionCount } from "./index";
import { returnFocusFromCollapse, useState } from "./externals";

export function ProactiveCard({
  snap,
  now,
  decidedHidden,
  onGoDecision,
  onGoTasks,
  onGoPanel,
  onQuickAsk,
  standalone = false,
}: {
  snap: Snapshot;
  now: number;
  decidedHidden: ReadonlySet<string>;
  onGoDecision: () => void;
  onGoTasks: () => void;
  onGoPanel: (panel: Panel) => void;
  onQuickAsk: (text: string) => void;
  standalone?: boolean;
}) {
  const [open, setOpen] = useState(false); const [category,setCategory]=useState("all");
  const { decided } = useDecisionsCtx();
  const gates = openGates(snap.tasks, decidedHidden);
  const waiting = waitingDecisionCount(snap, decidedHidden, decided, now);
  const stuck = snap.tasks.filter((t) => taskGroup(t, now) === "stuck");
  const alerts = quotaAlertWindows(snap).filter(
    (w) => !quotaWindowDecided(w, decided, now),
  );
  const infra = snap.infra;
  const items: ProactiveItem[] = [
    ...infra.todos
      .filter(
        (t) =>
          t.dispatchTo === "等拍板" &&
          !decidedHidden.has(infraDecisionKey(t.title)),
      )
      .map((t) => ({
        key: `infra-decide-${t.title}`,
        label: `等你定：${t.title}`,
        detail: "点开去待我定选。",
        run: onGoDecision,
      })),
    ...(infra.freeCount > 0
      ? [
          {
            key: "infra-free",
            label: `免费可派 ${infra.freeCount} 件`,
            detail: `${infra.todos.filter((t) => t.free).map((t) => t.title).join("；")}。${infra.freeNote}。`,
            run: onGoTasks,
          },
        ]
      : []),
    ...(gates.length > 0
      ? [
          {
            key: "gates",
            label: `${gates.length} 件等你定`,
            detail: gates.map((t) => plainTaskTitle(t)).join("；"),
            run: onGoDecision,
          },
        ]
      : []),
    ...(stuck.length > 0
      ? [
          {
            key: "stuck",
            label: `${stuck.length} 件可能卡住`,
            detail: stuck
              .map(
                (t) =>
                  `${plainTaskTitle(t)}（${activityText(t, now)}）`,
              )
              .join("；"),
            run: onGoTasks,
          },
        ]
      : []),
    ...alerts.map((w) => ({
      key: `quota-${w.key}`,
      label: `额度告警：${w.providerLabel} ${w.windowLabel}只剩 ${w.remainPct}%`,
      detail: "剩不到四成，去待我定选怎么省，或看费用页明细。",
      run: onGoDecision,
    })),
    ...infra.reminder.quotaAlerts
      .filter((a) => a.includes("未连接"))
      .map((a) => ({
        key: `infra-quota-${a}`,
        label: `额度未连接：${a.replace(" 额度未连接", "")}`,
        detail: "未连接。",
        run: () => onGoPanel("budget"),
      })),
    ...snap.opportunities.slice(0, 3).map((o, i) => ({
      key: `opp-${i}`,
      label: `机会：${cleanRecordText(o)}`,
      detail: "点开让总指挥展开说值不值得做。",
      run: () => onQuickAsk(`这个机会展开说说，值不值得做：${o}`),
    })),
  ];
  const groupOf=(item:ProactiveItem)=>item.key.startsWith("opp-")||item.key==="infra-free"?"opportunity":item.key==="stuck"?"error":item.key.includes("quota-")?"resource":"decision";
  const uniqueItems=items.filter((x,i)=>items.findIndex(y=>y.key===x.key)===i);
  const shownItems=uniqueItems.filter(x=>category==="all"||groupOf(x)===category);
  const dataMs =
    parseTime(infra.generatedAt) ?? parseTime(snap.heartbeat) ?? parseTime(snap.updated);
  const dataAge = dataMs !== null ? now - dataMs : null;
  const expired = dataAge !== null && dataAge > 30 * 60 * 1000;
  const headline =
    [
      ...(waiting > 0 ? [`${waiting} 件等你定`] : []),
      ...(stuck.length > 0 ? [`${stuck.length} 件可能卡住`] : []),
    ].join(" · ") ||
    (items.length === 0 ? "现在没有要你操心的事" : "点开看今天要盯的事");
  return (
    <section
      aria-label="主动提醒"
      className="notice-card"
    >
      {standalone ? <div className="px-1 py-2 text-[15px] font-semibold text-[var(--text)]">{headline}{expired && dataAge !== null && <p className="text-sm font-normal text-[var(--dim)]">数据 {ageText(dataAge)}，可能不准</p>}</div> : <button
        type="button"
        aria-expanded={open}
        aria-label={open ? "收起主动提醒" : `主动提醒：${headline}，点开逐条看`}
        onClick={(e) => {
          if (open) returnFocusFromCollapse(e.currentTarget);
          setOpen((v) => !v);
        }}
        className="flex min-h-[56px] w-full items-center gap-2.5 py-2 text-left"
      >
        <span
          aria-hidden="true"
          className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-[var(--surface-alt)] text-[var(--text)]"
        >
          <Icon d={ICON.bell} size={18} />
        </span>
        <span className="min-w-0 flex-1">
          <span className="notice-headline text-[15px] font-semibold leading-6 text-[var(--text)]">
            {headline}
          </span>
          {expired && dataAge !== null && (
            <span className="ml-2 text-[13px] leading-5 tabular-nums text-[var(--amber)]">
              {`数据 ${ageText(dataAge)}，可能不准`}
            </span>
          )}
        </span>
        <span
          aria-hidden="true"
          className={`chevron shrink-0 text-[var(--faint)] ${open ? "open" : ""}`}
        >
          <Icon d={ICON.chevDown} size={18} />
        </span>
      </button>}
      {(open || standalone) && (
        <div data-collapse-panel className="obs-item space-y-2 border-t border-[var(--border)] pb-4 pt-3">
          <ApprovedTabs label="主动提醒分类" value={category} onChange={setCategory} items={[{id:"all",label:`全部 ${uniqueItems.length}`},...[["decision","决策"],["error","异常"],["resource","资源"],["opportunity","机会"]].map(([id,label])=>({id,label:`${label} ${uniqueItems.filter(x=>groupOf(x)===id).length}`}))]}/>
          {shownItems.length === 0 ? (
            <p className="text-[15px] leading-6 text-[var(--dim)]">
              本分类暂无提醒。
            </p>
          ) : (
            shownItems.map((item) => (
              <button
                key={item.key}
                type="button"
                aria-label={`${item.label}，点开处理`}
                onClick={item.run}
                className="block min-h-[56px] w-full border-b border-[var(--border)] px-3 py-3 text-left hover:bg-[var(--hover)]"
              >
                <span className="block text-[15px] font-semibold leading-6 text-[var(--text)]">
                  {item.label}
                </span>
                {standalone && <span className="mt-1 block text-sm text-[var(--dim)]">{item.detail}</span>}
              </button>
            ))
          )}
        </div>
      )}
    </section>
  );
}

// 待我定里的额度告警卡：剩不到四成，给可点选项。选择服务端落盘
// （key = quota:provider-窗口），选完卡消失；窗口重置后若还告警
// 可以再出现（quotaDecisionActive）。
export function QuotaAlertCards({ snap }: { snap: Snapshot }) {
  const { decided, justDecided } = useDecisionsCtx();
  const now = useNow(30000);
  const alerts = quotaAlertWindows(snap);
  const visible = alerts.filter(
    (w) =>
      justDecided[quotaDecisionKey(w)] || !quotaWindowDecided(w, decided, now),
  );
  const list = useListLimit(visible.length, TOP_CARD_INITIAL);
  if (visible.length === 0) return null;
  const remaining = visible.filter(
    (w) => !quotaWindowDecided(w, decided, now),
  ).length;
  return (
    <section aria-label="额度告警" className="space-y-3">
      <h2 className="px-1 sec-title">
        额度告警{remaining > 0 ? `（${remaining}）` : ""}
      </h2>
      {visible.slice(0, list.limit).map((w) => (
        <QuotaAlertItem key={w.key} w={w} />
      ))}
      <ListMoreFooter label="额度告警" total={visible.length} list={list} />
      <FreshLine iso={snap.quota.fetchedAt} label="额度抓取时间" />
    </section>
  );
}

export function QuotaAlertItem({
  w,
}: {
  w: ReturnType<typeof quotaAlertWindows>[number];
}) {
  const { justDecided, decide, undo } = useDecisionsCtx();
  const key = quotaDecisionKey(w);
  const [picked, setPicked] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const chosen = justDecided[key] ?? "";
  const options = [
    "省着用：杂活先派免费模型",
    "照常派，我心里有数",
    "先停这条线，等额度重置",
  ];
  const send = async () => {
    if (!picked || sending || chosen) return;
    setSending(true);
    setError("");
    try {
      await decide({
        key,
        title: `${w.providerLabel} ${w.windowLabel}额度`,
        option: picked,
        messageText: `额度决定：${w.providerLabel} ${w.windowLabel}只剩 ${w.remainPct}%，${picked}。按这个调度。`,
      });
    } catch (e) {
      setError(
        `没存上：${e instanceof Error ? e.message : "网络或服务异常"}。卡还在，再点一次。`,
      );
    } finally {
      setSending(false);
    }
  };
  return (
    <div className="grp px-5 py-4">
      <p className="text-[16px] font-semibold leading-6 text-[var(--text)]">
        {w.providerLabel} {w.windowLabel}只剩 {w.remainPct}%
      </p>
      <div role="img" aria-label={`剩余额度 ${w.remainPct}%`} style={{height:10,background:"var(--surface-alt)",borderRadius:6,overflow:"hidden",marginTop:10}}><div style={{height:"100%",width:`${Math.max(0,Math.min(100,w.remainPct??0))}%`,background:"var(--amber)",transition:"width .2s"}}/></div>
      <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
        {w.detail}。剩不到四成，你定怎么用：
      </p>
      {chosen ? (
        <DecidedRow
          option={chosen}
          onUndo={() =>
            undo({
              key,
              altKeys: [quotaAltKey(w.providerLabel, w.windowLabel)],
              title: `${w.providerLabel} ${w.windowLabel}额度`,
              option: chosen,
              messageText: `额度决定作废：${w.providerLabel} ${w.windowLabel}刚才点的「${chosen}」作废，我撤销了，等我重新定。`,
            })
          }
        />
      ) : (
        <>
          <div className="mt-3 space-y-2" role="group" aria-label={`${w.providerLabel}额度怎么用`}>
            {options.map(o=><label key={o} className="flex min-h-[44px] items-center gap-3 border-b border-[var(--border)] text-sm"><input type="radio" name={key} checked={picked===o} disabled={sending} onChange={()=>setPicked(o)}/>{o}</label>)}
          </div>
          <button
            type="button"
            disabled={!picked || sending}
            aria-label={`把额度决定发给总指挥：${w.providerLabel}`}
            onClick={() => void send()}
            className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)] disabled:opacity-40"
          >
            {sending ? "保存中…" : picked ? "就这么定，发给总指挥" : "先选一个"}
          </button>
        </>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-[var(--red)]">
          {error}
        </p>
      )}
    </div>
  );
}

// 索引条数对不上提醒（日志标题 519 / 实际 528），进待我定。选择同样
// 服务端落盘，选完消失不复活。
export function IndexReminderCard() {
  const { hidden, justDecided, decide, undo } = useDecisionsCtx();
  const chosen=justDecided[INDEX_DECISION_KEY]??"";
  return <section aria-label="索引条数提醒" className="grp px-4 py-3"><h3 className="font-semibold">索引核对</h3><p className="wx3-meta">暂无核对结果。</p><DetailLine label="当前记录数量" value="未知"/><DetailLine label="实际索引数量" value="未知"/><p className="wx3-meta">历史登记及其决定继续保留在日志中。</p>{chosen&&<DecidedRow option={chosen} onUndo={()=>undo({key:INDEX_DECISION_KEY,title:"索引条数提醒",option:chosen,messageText:`历史索引提醒决定撤销：${chosen}`})}/>}<CopyPathRow path="work/agents/index.json" label="索引原始文件"/></section>;

}

// 派活路由一行：派给谁 + 建议回退链 + 被规矩滤掉的（litellm 式）。
export function RouteLine({ snap, t }: { snap: Snapshot; t: Task }) {
  const { displayName } = usePrefsCtx();
  const agent = snap.agents.find((a) => a.legion === t.owner);
  const who = t.owner ? displayName(t.owner) : "还没定负责人";
  const model = agent ? shortModel(agent.model) : "";
  return (
    <div className="rounded-2xl bg-[var(--surface-alt)] px-4 py-3">
      <p className="text-[14px] leading-6 text-[var(--text)]">
        派给谁：<span className="font-semibold">{who}</span>
        {model && model !== "模型未记录" ? ` · ${model}` : ""}
      </p>
      <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
        建议回退链（按规矩算，不是已经派了）：免费模型小弟 → 订阅快档 →
        最强模型定架构。被滤掉的模型与平台按接入方自设的价格上限、预算比例和平台规矩算，页面不写死数字。
      </p>
    </div>
  );
}