// 按页懒拆（2026-12-18 工部大规模25）：队员档案 ProfilePage、定时
// 例程、技能库 SkillsPanel 与装新技能从 App.tsx 抽出，点开才下载本
// chunk，首屏总览主包不背。共享小件由 App 注入 deps（context 传给
// 内部组件），面板逻辑与 UI 原样，未改文案与样式。
import { createContext, useContext, useState, type ComponentType } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, FIELDS, type ApiResponse } from "../api";
import { MedalCoin, grantMedalOf } from "../honorsShared";
type Bot = any;
type Snapshot = any;
type Task = any;
type Award = any;
type HonorRow = any;
export type ProfileDeps = {
  ApprovedTabs: ComponentType<any>;
  Avatar: ComponentType<any>;
  ContextWaterLine: ComponentType<any>;
  HomePageRow: ComponentType<any>;
  HomeSubpage: ComponentType<any>;
  Icon: ComponentType<any>;
  StatusDot: ComponentType<any>;
  STATUS_LABEL: any;
  TierTag: ComponentType<any>;
  WaterLine: ComponentType<any>;
  cleanRecordText: any;
  effortText: any;
  fnLabel: any;
  listTimeLabel: any;
  modelText: any;
  parseTime: any;
  plainTaskTitle: any;
  platformOf: any;
  platformTag: any;
  sessionAgentLabel: any;
  usePrefsCtx: any;
};
const DepsCtx = createContext<ProfileDeps>(null as unknown as ProfileDeps);
const useDeps = () => useContext(DepsCtx);

// 记忆时间线（graphiti 双时态 + hindsight 出处）：新说法在上，旧说法
// 灰字带已作废；现行说法带出处；对不上的进待我定。
// 技能库（anthropics skills 格式 + hermes curator 生命周期）：25 个真实
// 技能，5 个缺说明头黄点，1 组重名红点；只归档可恢复，永不删除。
type SkillItem = {
  id: string;
  cn: string;
  line: string;
  health: "ok" | "nofm" | "dup";
};
const SKILLS: SkillItem[] = [
  { id: "agent_dispatch_integrity", cn: "派活交接把关", line: "派活前核对交接和进度", health: "nofm" },
  { id: "cangjie-skill", cn: "蒸书成技能", line: "把一本书拆成可执行的技能包", health: "ok" },
  { id: "daily-life-skills", cn: "日常生活", line: "邮件、日历、快递、账单等日常事", health: "nofm" },
  { id: "animate", cn: "做动画", line: "从零做一个动画", health: "ok" },
  { id: "animation-performance", cn: "动画性能", line: "让动画不卡帧", health: "ok" },
  { id: "animation-vocabulary", cn: "动效词汇", line: "动效说法对照表", health: "dup" },
  { id: "apple-design", cn: "苹果式设计", line: "苹果界面的设计手感", health: "ok" },
  { id: "break-ui", cn: "找界面毛病", line: "拿极端数据试界面会不会崩", health: "ok" },
  { id: "choreograph", cn: "动效编排", line: "多个动效排先后顺序", health: "ok" },
  { id: "emil-design-eng", cn: "设计工程", line: "Emil 的设计工程做法", health: "ok" },
  { id: "find-animation-opportunities", cn: "找动效机会", line: "找哪里加动效划算", health: "ok" },
  { id: "gestures", cn: "手势", line: "拖拽滑动跟手", health: "ok" },
  { id: "improve-animations", cn: "改好动画", line: "审一遍动画并改好", health: "ok" },
  { id: "mobile-native", cn: "手机原生感", line: "手机端的小修小补", health: "ok" },
  { id: "remove-animations", cn: "删动画", line: "删掉没用的动画", health: "ok" },
  { id: "review-animations", cn: "审动画", line: "按高标准审动画", health: "ok" },
  { id: "find-skills", cn: "找技能", line: "找现成技能来装", health: "ok" },
  { id: "live_change_verification", cn: "改动验证", line: "改完验证一遍", health: "nofm" },
  { id: "model_cost_routing_preflight", cn: "花钱预检", line: "派活前查钱和上限", health: "nofm" },
  { id: "motion-vocab", cn: "动效词汇（另一份）", line: "和动效词汇重名，建议留一份", health: "dup" },
  { id: "muse-active-learning", cn: "主动学习", line: "卡住时自己找办法", health: "ok" },
  { id: "product-review", cn: "产品评审", line: "当产品把应用审一遍", health: "ok" },
  { id: "main-project", cn: "主线项目", line: "主线项目的长期管理", health: "nofm" },
  { id: "serial-novel", cn: "长篇小说", line: "百万字连载写作", health: "ok" },
  { id: "shadcn-layouts", cn: "布局排版", line: "把页面布局排对", health: "ok" },
];
const SKILL_STATE_KEY = "u05-skill-state";

// 技能登记读数（加速学习7-B）：真读 skill-registry-live.json（后端只读
// 重放技能账本 skills.jsonl 计数）。三态分开：读取中 / 读不到（供给未
// 发布或账本损坏，带重试）/ 读到了再分未登记·真空·有数，未登记不显 0。
// 读侧 degraded（加速学习24）：ok/empty 时 degraded===true 显示降级
// 警告行（reasons 点名、计数不背书），degraded 缺失/null（旧供给）
// 显示「降级状态未知」不假绿，===false 不显示警告；原格局只增一行。
const REGISTRY_STATUSES = ["候选", "试用", "正式", "观察", "归档"];
function registryTimeLabel(iso: string): string {
  const t = Date.parse(iso || "");
  if (!Number.isFinite(t)) return "";
  const d = new Date(t);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}
function SkillRegistrySectionInner() {
  const q = useQuery({
    queryKey: ["skill-registry"],
    queryFn: () => api.getSkillRegistry(),
    refetchInterval: 30000,
    refetchIntervalInBackground: false,
  });
  const d: any = q.data;
  const retry = (
    <button type="button" aria-label="重新读取技能登记读数" onClick={() => q.refetch()}
      className="flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-5 text-sm font-medium text-[var(--text)]">
      {q.isFetching ? "读取中…" : "重试"}
    </button>
  );
  let body: any;
  if (q.isPending) {
    body = <p className="text-sm text-[var(--dim)]">读取登记读数中…</p>;
  } else if (!d?.wired || d.state === "error") {
    body = (
      <div className="space-y-2">
        <p className="text-sm leading-6 text-[var(--dim)] [overflow-wrap:anywhere]">
          {d?.state === "error"
            ? `技能账本读不到：${d.reason || "账本损坏"}。计数不可信，先修账本。`
            : (d?.readError || "技能登记读数读不到。")}
        </p>
        {retry}
      </div>
    );
  } else if (d.state === "unregistered") {
    body = <p className="text-sm leading-6 text-[var(--dim)]">还没登记过技能（技能账本未建），登记后这里显示总数与各状态数。</p>;
  } else {
    const staleMin = d.generatedAt
      ? Math.floor((Date.now() - Date.parse(d.generatedAt)) / 60000) : null;
    body = (
      <div className="space-y-2">
        {d.degraded === true ? (
          <p className="text-sm leading-6 text-[var(--amber)] [overflow-wrap:anywhere]" role="alert">
            降级兼容读（degraded，不背书）：{Array.isArray(d.degradedReasons) && d.degradedReasons.length > 0 ? d.degradedReasons.join("、") : "账本有残余"}。计数照常显示，但证据残余未清。
          </p>
        ) : d.degraded !== false ? (
          <p className="text-sm leading-6 text-[var(--amber)] [overflow-wrap:anywhere]" role="alert">
            降级状态未知（供给未带 degraded 标志，旧供给）：计数不背书。
          </p>
        ) : null}
        <p className="text-[15px] text-[var(--text)]">
          已登记 <strong>{d.total}</strong> 项
          {d.state === "empty" ? "（账本已建，尚无登记）" : ` · 共 ${d.eventCount} 条登记/流转记录`}
        </p>
        <div className="flex flex-wrap gap-2" aria-label="各状态技能数">
          {REGISTRY_STATUSES.map((s) => (
            <span key={s} className="rounded-full bg-[var(--surface-alt)] px-3 py-1.5 text-sm text-[var(--dim)]">
              {s} {d.byStatus?.[s] ?? 0}
            </span>
          ))}
        </div>
        {Array.isArray(d.recent) && d.recent.length > 0 && (
          <ul className="space-y-1" aria-label="最近登记">
            {d.recent.map((r: any) => (
              <li key={r.name} className="flex min-h-[44px] flex-wrap items-center gap-x-2 text-sm text-[var(--dim)] [overflow-wrap:anywhere]">
                <span className="text-[var(--text)]">{r.name}</span>
                <span>{r.version}</span><span>{r.status}</span>
                <span className="compact-meta">{registryTimeLabel(r.updatedAt)}</span>
              </li>
            ))}
          </ul>
        )}
        <p className="compact-meta">
          数据时间 {registryTimeLabel(d.generatedAt) || "未知"}
          {staleMin !== null && staleMin > 10 ? ` · 已 ${staleMin} 分钟没更新，供给可能停更` : ""}
        </p>
      </div>
    );
  }
  return (
    <section className="grp p-3 space-y-2" aria-label="技能登记读数">
      <div className="compact-section-head"><span>登记读数</span><span className="compact-meta">技能账本真读</span></div>
      {body}
    </section>
  );
}

const SEAT_CN: Record<string,string> = {muse:"Muse 总指挥",taizi:"太子","zhongshu-1":"中书一席","zhongshu-2":"中书二席",menxia:"门下",shangshu:"尚书","libu-li":"吏部","libu-li2":"礼部",hubu:"户部",xingbu:"刑部","bingbu-1":"兵部一席","bingbu-2":"兵部二席","gongbu-1":"工部一席","gongbu-2":"工部二席"};
// 席位技能与提示词同步（2026-12-20 绽定全体一致）：真读
// sync-registry-live.json，每席配备技能、何时用、提示词指纹；
// 读不到明标，不用写死目录冒充。
function SeatSyncSectionInner() {
  const q = useQuery({ queryKey: ["sync-registry"],
    queryFn: () => api.getSyncRegistry(), refetchInterval: 30000 });
  const d: any = q.data;
  return (
    <section className="grp p-3 space-y-2" aria-label="席位技能与提示词同步">
      <div className="compact-section-head"><span>席位技能 · 提示词同步</span>
        <span className="compact-meta">{d?.wired ? `技能 ${d.counts.skills} · 席位 ${d.counts.seats}` : "同步真源"}</span></div>
      {q.isPending ? <p className="text-sm text-[var(--dim)]">读取同步登记中…</p>
       : !d?.wired ? <p className="text-sm text-[var(--dim)]">{d?.readError}</p>
       : (<>
        <p className="text-sm text-[var(--dim)]">提示词正文漂移 {d.counts.promptBodyDriftSeats} 席 · 绑定技能缺失 {d.counts.missingBoundSkills} · 数据时间 {registryTimeLabel(d.generatedAt)}</p>
        <ul className="space-y-2">
          {d.seats.map((s: any) => (
            <li key={s.slug} className="text-sm leading-6 [overflow-wrap:anywhere]">
              <span className="text-[var(--text)]">{SEAT_CN[s.slug] || s.slug}</span>
              <span className="compact-meta"> 提示词 {s.promptBodyLocal || "缺"}{s.promptBodyException ? "（本机专属句例外）" : ""}</span>
              {s.skills.length === 0
                ? <div className="text-[var(--dim)]">无必须调用技能</div>
                : s.skills.map((k: any) => (
                  <div key={k.path} className="text-[var(--dim)]">必须调用 {k.name}：{k.when}</div>))}
            </li>))}
        </ul></>)}
    </section>
  );
}
function SkillsPanelInner({ onAsk }: { onAsk: (text: string) => void }) {
  const {ApprovedTabs,HomePageRow,HomeSubpage}=useDeps();
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("全部"); const [health,setHealth]=useState("all");
  const [draft, setDraft] = useState("");
  const [draftErr, setDraftErr] = useState("");
  const [openSkill, setOpenSkill] = useState<string | null>(null);
  const [skillPage, setSkillPage] = useState<"new" | "disk" | null>(null);
  const selectedSkill = SKILLS.find(s => s.id === openSkill);
  const [state, setState] = useState<{ pinned: string[]; archived: string[] }>(
    () => {
      try {
        const raw = localStorage.getItem(SKILL_STATE_KEY);
        const parsed = raw ? (JSON.parse(raw) as unknown) : null;
        if (parsed && typeof parsed === "object") {
          const p = parsed as { pinned?: unknown; archived?: unknown };
          return {
            pinned: Array.isArray(p.pinned)
              ? p.pinned.filter((x): x is string => typeof x === "string")
              : [],
            archived: Array.isArray(p.archived)
              ? p.archived.filter((x): x is string => typeof x === "string")
              : [],
          };
        }
      } catch {
        // storage unavailable: state holds for this session
      }
      return { pinned: [], archived: [] };
    },
  );
  const save = (next: { pinned: string[]; archived: string[] }) => {
    setState(next);
    try {
      localStorage.setItem(SKILL_STATE_KEY, JSON.stringify(next));
    } catch {
      // storage unavailable
    }
  };
  const lifeOf = (s: SkillItem): string =>
    state.archived.includes(s.id)
      ? "已归档"
      : state.pinned.includes(s.id)
        ? "已钉住"
        : s.id === "motion-vocab"
          ? "建议归档"
          : "使用未知";
  const filters = ["全部", "使用未知", "建议归档", "已钉住", "已归档"];
  const q = query.trim().toLowerCase();
  const shown = SKILLS.filter(
    (s) =>
      (filter === "全部" || lifeOf(s) === filter) && (health==="all"||s.health===health) &&
      (!q || `${s.cn} ${s.id} ${s.line}`.toLowerCase().includes(q)),
  );
  const toggleIn = (list: string[], id: string) =>
    list.includes(id) ? list.filter((x) => x !== id) : [...list, id];
  return (
    <div className="space-y-5">
      <div className="compact-section-head"><span>技能目录</span><span className="compact-meta">常用 {SKILLS.length} 个 · 全量见上方同步真源</span></div>
      <SeatSyncSectionInner />
      <SkillRegistrySectionInner />
      <section className="grp p-3 space-y-2" aria-label="技能健康检查"><div className="flex h-3 rounded-full overflow-hidden">{["ok","nofm","dup"].map((h,i)=><span key={h} style={{flex:SKILLS.filter(s=>s.health===h).length,background:["var(--green)","var(--amber)","var(--red)"][i]}}/>)}</div><ApprovedTabs label="技能健康筛选" value={health} onChange={setHealth} items={[{id:"all",label:"全部"},...[["ok","正常"],["nofm","缺说明头"],["dup","重名条目"]].map(([id,label])=>({id,label:`${label} ${SKILLS.filter(s=>s.health===id).length}`}))]}/></section>
      <details className="compact-detail compact-help"><summary>使用说明与检查结果</summary><p>黄点：缺说明头（5 个）；红点：重名（1 组）。归档只是收起，随时恢复，永不删除。</p></details>
      <input
        type="search"
        aria-label="找技能"
        placeholder="找技能"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        className="min-h-[52px] w-full bg-[var(--surface)] px-5 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
      />
      <div
        className="chips-scroll -mx-1 flex gap-2 overflow-x-auto px-1 pb-1"
        role="group"
        aria-label="按生命周期筛选技能"
      >
        {filters.map((f) => (
          <button
            key={f}
            type="button"
            aria-pressed={filter === f}
            aria-label={`只看${f}的技能`}
            onClick={() => setFilter(f)}
            className={`flex min-h-[48px] shrink-0 items-center whitespace-nowrap rounded-full px-4 py-2 text-sm font-medium ${
              filter === f
                ? "bg-[var(--accent)] text-[var(--on-accent)]"
                : "bg-[var(--surface)] text-[var(--dim)]"
            }`}
          >
            {f}
          </button>
        ))}
      </div>
      {filter === "久未用" && shown.length === 0 ? (
        <p className="py-10 text-center text-[15px] leading-6 text-[var(--dim)]">
          暂无使用记录。
        </p>
      ) : shown.length === 0 ? (
        <p className="py-10 text-center text-[15px] text-[var(--dim)]">
          没有这样的技能，换个词看看。
        </p>
      ) : (
        <div className="compact-list">
          {shown.map((s) => {
            const life = lifeOf(s);
            return (
              <div key={s.id} className="compact-catalog-row">
                <button type="button" className="compact-catalog-trigger" aria-haspopup="dialog" aria-label={`查看技能 ${s.cn}`} onClick={() => setOpenSkill(s.id)}>
                  <span aria-hidden="true" className="compact-dot" style={{background: s.health === "dup" ? "var(--red)" : s.health === "nofm" ? "#d97706" : "var(--green)"}} />
                  <span className="compact-catalog-copy"><span className="compact-row-title">{s.cn}</span><span className="compact-meta">{s.line}</span></span>
                  <span className="compact-side">{life}{s.health === "nofm" ? <small>缺说明头</small> : s.health === "dup" ? <small>重名</small> : null}</span>
                  <span aria-hidden="true" className="compact-chevron">›</span>
                </button>

              </div>
            );
          })}
        </div>
      )}
                {selectedSkill && (() => { const s = selectedSkill; return <HomeSubpage title={s.cn} onClose={() => setOpenSkill(null)}><div className="grp px-4 py-4 space-y-3"><p className="text-[17px] font-semibold">{s.cn}</p><p className="text-sm text-[var(--dim)]">{lifeOf(s)} · 暂无使用记录</p><p>{s.line}</p><p className="compact-meta">{s.id}{s.health === "nofm" ? " · 缺说明头" : s.health === "dup" ? " · 和另一份重名" : ""}</p>
                  <div className="compact-actions">
                    <button type="button" aria-pressed={state.pinned.includes(s.id)} aria-label={`${state.pinned.includes(s.id) ? "取消钉住" : "钉住"}技能 ${s.cn}`} onClick={() => save({...state, pinned: toggleIn(state.pinned, s.id)})} className="compact-action">{state.pinned.includes(s.id) ? "取消钉住" : "钉住"}</button>
                    <button type="button" aria-label={`${state.archived.includes(s.id) ? "恢复" : "归档"}技能 ${s.cn}`} onClick={() => save({...state, archived: toggleIn(state.archived, s.id)})} className="compact-action">{state.archived.includes(s.id) ? "恢复" : "归档"}</button>
                  </div></div></HomeSubpage>; })()}
      <div className="grp"><HomePageRow title="新技能" onClick={() => setSkillPage("new")} /><HomePageRow title="装新技能" onClick={() => setSkillPage("disk")} /></div>
      {skillPage === "new" && <HomeSubpage title="新技能" onClose={() => setSkillPage(null)}>
      <section aria-label="新技能" className="grp px-5 py-5">
        <h3 className="text-[17px] font-semibold text-[var(--text)]">新技能</h3>
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          一句话说清这个技能干什么，发给总指挥确认后存；也可以在页尾「装新技能」里直接装。
        </p>
        <input
          type="text"
          aria-label="新技能一句话"
          placeholder="比如：查账时先看余额再决定派谁"
          value={draft}
          maxLength={120}
          onChange={(e) => {
            setDraft(e.target.value);
            setDraftErr("");
          }}
          className="mt-3 min-h-[52px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        {draftErr && (
          <p role="alert" className="mt-2 text-[14px] text-[var(--red)]">
            {draftErr}
          </p>
        )}
        {draft.trim().length >= 6 && (
          <p className="mt-3 rounded-2xl bg-[var(--surface-alt)] px-4 py-3 text-[14px] leading-6 text-[var(--dim)] [overflow-wrap:anywhere]">
            草稿校验通过：有名字位置、有用途一句话（{draft.trim()}）。存之前总指挥会补说明头。
          </p>
        )}
        <button
          type="button"
          aria-label="把新技能草稿发给总指挥确认"
          onClick={() => {
            if (draft.trim().length < 6) {
              setDraftErr("太短了，一句话说清这个技能干什么（至少 6 个字）。");
              return;
            }
            onAsk(
              `新技能草稿，我点头了你再存：${draft.trim()}。存的时候补上说明头（名字+用途），存好回我一声。`,
            );
            setDraft("");
            setSkillPage(null);
          }}
          className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)]"
        >
          我点头了，发给总指挥存
        </button>
      </section></HomeSubpage>}
      {/* 技能落盘/装新技能是低频管理，折叠到页尾，技能目录回首屏 */}
      {skillPage === "disk" && <HomeSubpage title="装新技能" onClose={() => setSkillPage(null)}><SkillDiskSectionInner /></HomeSubpage>}
    </div>
  );
}


// 例程管理（档案页内）：新建默认关、编辑、暂停/启用、删除、立即跑。
// 到点靠现有巡检派活，漏跑明标；时刻按北京时间。
type Routine = ApiResponse<typeof api, "getRoutines">["routines"][number];
function RoutinesSectionInner({ botKey, botCn }: { botKey: string; botCn: string }) {
  const {HomeSubpage,listTimeLabel}=useDeps();
  const queryClient = useQueryClient();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(""); const [menu,setMenu]=useState("");
  const [form, setForm] = useState({
    title: "",
    instruction: "",
    scheduleKind: "daily" as "daily" | "weekly" | "interval",
    timeOfDay: "09:00",
    dayOfWeek: 1,
    intervalHours: 24,
    budget: "",
    enabled: false,
    resultTarget: "",
  });
  const routinesQ = useQuery({
    queryKey: ["routines", botKey],
    queryFn: () => api.getRoutines({ botKey }),
    refetchInterval: 20000,
    refetchIntervalInBackground: false,
  });
  const routines = routinesQ.data?.routines ?? [];
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["routines", botKey] });
  const save = useMutation({
    mutationFn: (id: string) =>
      api.saveRoutine({ id, botKey, botCn, ...form }),
    onSuccess: (r) => {
      setError("");
      setNotice(
        `存好了。${r.routine.enabled ? `下次 ${r.routine.nextRunAt ? listTimeLabel(r.routine.nextRunAt) : "未定"}（北京时间）` : "默认关着，开了才跑。"}`,
      );
      setEditing(null);
      invalidate();
    },
    onError: (e) => setError(`没存上：${e instanceof Error ? e.message : "服务异常"}。草稿还在。`),
  });
  const toggle = useMutation({
    mutationFn: (r: Routine) =>
      api.saveRoutine({
        id: r.id, botKey, botCn, title: r.title, instruction: r.instruction,
        scheduleKind: r.scheduleKind, timeOfDay: r.timeOfDay,
        dayOfWeek: r.dayOfWeek, intervalHours: r.intervalHours,
        budget: r.budget, enabled: !r.enabled, resultTarget: r.resultTarget,
      }),
    onSuccess: (r) => {
      setError("");
      setNotice(r.routine.enabled ? "开了，到点自动派活。" : "暂停了，不会再自动跑。");
      invalidate();
    },
    onError: (e) => setError(`没改成：${e instanceof Error ? e.message : "服务异常"}。`),
  });
  const del = useMutation({
    mutationFn: (id: string) => api.deleteRoutine({ id }),
    onSuccess: () => {
      setError("");
      setNotice("删掉了，不会再跑。");
      setConfirmDelete("");
      invalidate();
    },
    onError: (e) => setError(`没删掉：${e instanceof Error ? e.message : "服务异常"}。`),
  });
  const runNow = useMutation({
    mutationFn: (id: string) => api.runRoutineNow({ id }),
    onSuccess: (r) => {
      setError("");
      setNotice(`已派活：${r.routine.lastStatus || "等回报"}。`);
      invalidate();
    },
    onError: (e) => setError(`没派出去：${e instanceof Error ? e.message : "服务异常"}。`),
  });
  const scheduleWord = (r: Routine) =>
    r.scheduleKind === "daily"
      ? `每天 ${r.timeOfDay}`
      : r.scheduleKind === "weekly"
        ? `每周${"一二三四五六日"[r.dayOfWeek - 1] ?? ""} ${r.timeOfDay}`
        : `每 ${r.intervalHours} 小时`;
  const inputCls =
    "mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]";
  const btn =
    "flex min-h-[48px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50";
  const startEdit = (r: Routine | null) => {
    setError("");
    if (r) {
      setEditing(r.id);
      setForm({
        title: r.title, instruction: r.instruction,
        scheduleKind: r.scheduleKind, timeOfDay: r.timeOfDay,
        dayOfWeek: r.dayOfWeek, intervalHours: r.intervalHours,
        budget: r.budget, enabled: r.enabled, resultTarget: r.resultTarget,
      });
    } else {
      setEditing("new");
      setForm({
        title: "", instruction: "", scheduleKind: "daily", timeOfDay: "09:00",
        dayOfWeek: 1, intervalHours: 24, budget: "", enabled: false, resultTarget: "",
      });
    }
  };
  return (
    <section aria-label={`${botCn}的例程`} className="grp px-5 py-4 routine-sec">
      <p className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-[17px] font-semibold text-[var(--text)]">例程</span>
        <span className="text-[13px] text-[var(--dim)]">
          定时自动干活 · {routinesQ.isError && !routinesQ.data ? "读取失败" : `${routines.filter((r) => r.enabled).length} 条开着 / 共 ${routines.length} 条`}
        </span>
      </p>
      {notice && <p role="status" className="mt-1 text-[14px] font-medium text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">{error}</p>}
      {routinesQ.isError && routinesQ.data && (
        <p role="alert" className="mt-1 flex flex-wrap items-center gap-2 text-[14px] leading-6 text-[var(--red)]">
          例程刷新失败，下面是上次读到的。
          <button type="button" onClick={() => routinesQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button>
        </p>
      )}
      {routinesQ.isPending ? (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">读取例程中…</p>
      ) : routinesQ.isError && !routinesQ.data ? (
        <p role="alert" className="mt-1 flex flex-wrap items-center gap-2 text-[14px] leading-6 text-[var(--red)]">
          例程读取失败，不是没有例程。
          <button type="button" onClick={() => routinesQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button>
        </p>
      ) : routines.length === 0 && editing === null && (
        <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
          还没有例程。新建后开启才会运行。
        </p>
      )}
      {routines.length>0&&<div aria-label="例程计划时间分布" className="routine-timeline" style={{padding:"10px 0"}}><p className="wx3-meta">每日 / 每周固定时间（北京时间）；间隔例程在列表显示</p><div style={{display:"flex",justifyContent:"space-between",fontSize:11,color:"var(--dim)"}}>{[0,6,12,18,24].map(h=><span key={h}>{h}</span>)}</div>{routines.filter(r=>r.scheduleKind!=="interval"&&/^\d{2}:\d{2}$/.test(r.timeOfDay)).map(r=>{const [h,m]=r.timeOfDay.split(":").map(Number);return <div key={r.id} style={{display:"flex",alignItems:"center",gap:8}}><span style={{width:72,overflow:"hidden",textOverflow:"ellipsis",whiteSpace:"nowrap",fontSize:12}}>{r.title}</span><span style={{position:"relative",height:18,flex:1,borderBottom:"1px solid var(--border)"}}><span title={scheduleWord(r)} style={{position:"absolute",left:`${Math.min(100,(h+m/60)/24*100)}%`,width:8,height:14,background:r.enabled?"var(--accent)":"var(--dim)",borderRadius:3}} className={`routine-marker${r.enabled?" routine-marker-on":""}`}/></span></div>;})}</div>}
      <ul className="grp-divide mt-1">
        {routines.map((r, ri) => (
          <li key={r.id} className="py-3 routine-row" style={{ animationDelay: `${Math.min(ri, 8) * 55}ms` }}>
            <p className="flex flex-wrap items-baseline gap-x-2 text-[15px] leading-6">
              <span className="font-semibold text-[var(--text)]">{r.title}</span>
              <span className={`routine-badge ${r.enabled ? "routine-badge-on" : "routine-badge-off"} rounded-full px-2 py-0.5 text-[12px] font-semibold ${r.enabled ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"}`}>
                {r.enabled ? "开着" : "关着"}
              </span>
              {r.missed && (
                <span className="routine-missed rounded-full bg-[var(--accent-soft)] px-2 py-0.5 text-[12px] font-semibold text-[var(--red)]">
                  漏跑了，下次巡检补跑
                </span>
              )}
              <span className="text-[13px] tabular-nums text-[var(--dim)]">{scheduleWord(r)}（北京时间）</span>
            </p>
            <p className="one-line mt-0.5 text-[14px] leading-6 text-[var(--dim)]">{r.instruction}</p>
            <p className="mt-0.5 text-[13px] leading-5 tabular-nums text-[var(--dim)]">
              {r.budget ? `预算上限 ${r.budget} · ` : ""}
              {`结果去向 ${r.resultTarget === "profile" ? "档案页" : "聊天流标记"} · `}
              {r.enabled && r.nextRunAt ? `下次 ${listTimeLabel(r.nextRunAt)} · ` : ""}
              {r.lastRunAt ? `上次 ${listTimeLabel(r.lastRunAt)} · ` : "还没跑过 · "}
              跑了 {r.runCount} 次
              {r.lastStatus ? ` · ${r.lastStatus}` : ""}
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              <button type="button" aria-label={`${r.enabled ? "暂停" : "启用"}例程 ${r.title}`}
                disabled={toggle.isPending} onClick={() => toggle.mutate(r)} role="switch" aria-checked={r.enabled} className={`${btn} routine-btn routine-switch`}>
                {r.enabled ? "暂停" : "启用"}
              </button>
              <button type="button" aria-haspopup="dialog" aria-label={`管理例程 ${r.title}`} onClick={()=>setMenu(r.id)} className={`${btn} routine-btn`}>更多</button>
              {menu===r.id&&<HomeSubpage title={`管理例程 ${r.title}`} nested onClose={()=>{setMenu("");setConfirmDelete("");}}><div className="grp px-4 py-3 space-y-2"><p className="[overflow-wrap:anywhere]">{r.instruction}</p><p className="wx3-meta">{scheduleWord(r)}</p><button type="button" aria-label={`立即跑一次例程 ${r.title}`}
                disabled={runNow.isPending} onClick={() => runNow.mutate(r.id)} className={btn}>
                立即跑一次
              </button>
              <button type="button" aria-label={`编辑例程 ${r.title}`}
                onClick={() => {setMenu("");startEdit(r);}} className={btn}>编辑</button>
              {confirmDelete === r.id ? (
                <button type="button" aria-label={`确认删除例程 ${r.title}`}
                  disabled={del.isPending} onClick={() => del.mutate(r.id)}
                  className="flex min-h-[48px] items-center justify-center rounded-full bg-[var(--red)] px-4 py-2 text-[14px] font-semibold text-white disabled:opacity-50">
                  确认删除
                </button>
              ) : (
                <button type="button" aria-label={`删除例程 ${r.title}`}
                  onClick={() => setConfirmDelete(r.id)} className={btn}>删除</button>
              )}</div></HomeSubpage>}
            </div>
          </li>
        ))}
      </ul>
      {editing !== null ? (
        <HomeSubpage title={editing==="new"?"新建例程":"编辑例程"} nested onClose={()=>setEditing(null)}><div className="grp px-4 py-3">
          <p className="text-[15px] font-semibold text-[var(--text)]">
            {editing === "new" ? "新建例程（默认关）" : "编辑例程"}
          </p>
          <label className="mt-2 block text-sm text-[var(--dim)]">
            名字
            <input {...FIELDS.saveRoutine.title} type="text" aria-label="例程名字"
              placeholder="比如：每天早上查余额" value={form.title}
              onChange={(e) => setForm({ ...form, title: e.target.value })} className={inputCls} />
          </label>
          <label className="mt-2 block text-sm text-[var(--dim)]">
            要做的事
            <textarea {...FIELDS.saveRoutine.instruction} aria-label="例程要做的事" rows={3}
              placeholder="到点派给他的活，写清做什么、交什么" value={form.instruction}
              onChange={(e) => setForm({ ...form, instruction: e.target.value })}
              className="mt-1 w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
          </label>
          <div className="mt-2 flex flex-wrap gap-2" role="group" aria-label="例程节奏">
            {([["daily", "每天"], ["weekly", "每周"], ["interval", "每几小时"]] as const).map(([kind, label]) => (
              <button key={kind} type="button" aria-pressed={form.scheduleKind === kind}
                aria-label={`例程节奏：${label}`}
                onClick={() => setForm({ ...form, scheduleKind: kind })}
                className={`routine-chip flex min-h-[48px] flex-1 items-center justify-center rounded-full px-4 py-2 text-[14px] font-semibold ${
                  form.scheduleKind === kind ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
                }`}>
                {label}
              </button>
            ))}
          </div>
          {form.scheduleKind !== "interval" ? (
            <div className="mt-2 flex flex-wrap gap-2">
              {form.scheduleKind === "weekly" && (
                <label className="min-w-[120px] flex-1 text-sm text-[var(--dim)]">
                  星期
                  <select aria-label="例程星期" value={form.dayOfWeek}
                    onChange={(e) => setForm({ ...form, dayOfWeek: Number(e.target.value) })}
                    className={inputCls}>
                    {[1, 2, 3, 4, 5, 6, 7].map((d) => (
                      <option key={d} value={d}>周{"一二三四五六日"[d - 1]}</option>
                    ))}
                  </select>
                </label>
              )}
              <label className="min-w-[140px] flex-1 text-sm text-[var(--dim)]">
                时刻（北京时间）
                <input type="time" aria-label="例程时刻" value={form.timeOfDay}
                  onChange={(e) => setForm({ ...form, timeOfDay: e.target.value })} className={inputCls} />
              </label>
            </div>
          ) : (
            <label className="mt-2 block text-sm text-[var(--dim)]">
              每几小时
              <input {...FIELDS.saveRoutine.intervalHours} type="number" aria-label="例程间隔小时"
                value={form.intervalHours}
                onChange={(e) => setForm({ ...form, intervalHours: Math.max(1, Number(e.target.value) || 1) })}
                className={inputCls} />
            </label>
          )}
          <label className="mt-2 block text-sm text-[var(--dim)]">
            预算上限（写进派活指令，超了停并明说）
            <input {...FIELDS.saveRoutine.budget} type="text" aria-label="例程预算上限与单日封顶"
              placeholder="预算上限+单日封顶，如：单次最多 $1、单日封顶 $2，或只用免费模型" value={form.budget}
              onChange={(e) => setForm({ ...form, budget: e.target.value })} className={inputCls} />
            <select aria-label="例程结果去向" value={form.resultTarget}
              onChange={(e) => setForm({ ...form, resultTarget: e.target.value })} className={inputCls}>
              <option value="">结果去向：聊天流留标记</option>
              <option value="profile">结果去向：只进档案页</option>
            </select>
            <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">执行在聊天流留标记；队员不在时派活会提示失败。</p>
          </label>
          <label className="mt-3 flex min-h-[48px] items-center gap-3 text-[15px] text-[var(--text)]">
            <input type="checkbox" aria-label="保存后立即启用例程" checked={form.enabled}
              onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
              className="h-6 w-6 shrink-0" />
            保存后立即启用（不勾就是关着）
          </label>
          <div className="mt-2 flex gap-2">
            <button type="button" aria-label="保存例程" disabled={save.isPending}
              onClick={() => {
                if (!form.title.trim() || !form.instruction.trim()) {
                  setError("名字和要做的事都得写。");
                  return;
                }
                save.mutate(editing === "new" ? `routine-${botKey}-${Date.now()}`.slice(0, 120) : editing);
              }}
              className="flex min-h-[52px] flex-1 items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50">
              保存例程
            </button>
            <button type="button" aria-label="取消编辑例程" onClick={() => setEditing(null)} className={btn}>
              取消
            </button>
          </div>
        </div></HomeSubpage>
      ) : (
        <button type="button" aria-haspopup="dialog" aria-label={`给${botCn}新建例程`} onClick={() => startEdit(null)}
          className="routine-new mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)]">
          新建例程
        </button>
      )}
    </section>
  );
}

function ProfilePageInner({
  bot,
  snap,
  chief,
  honor,
  awards,
  onSingle,
  onOpenTask,
  onGoTasks,
  onGoFiles,
  onRecords,
}: {
  bot: Bot;
  snap: Snapshot;
  chief: Bot | null;
  honor: HonorRow | undefined;
  awards: Award[];
  onSingle: (bot: Bot) => void;
  onOpenTask: (t: Task) => void;
  onGoTasks: () => void;
  onGoFiles: () => void;
  onRecords: () => void;
}) {
  const {Avatar,ContextWaterLine,HomePageRow,HomeSubpage,Icon,StatusDot,TierTag,WaterLine,cleanRecordText,effortText,fnLabel,listTimeLabel,modelText,parseTime,plainTaskTitle,platformOf,platformTag,sessionAgentLabel,usePrefsCtx,STATUS_LABEL}=useDeps();
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const cn = displayName(bot.name);
  const isChief = bot.name === chief?.name;
  const profileQ = useQuery({
    queryKey: ["member-profile", bot.name],
    queryFn: () => api.getMemberProfile({ botKey: bot.name }),
  });
  const saved = profileQ.data?.profile;
  const [draft, setDraft] = useState<null | {
    duty: string; instructions: string; modelOverride: string;
    effortOverride: string; backupModel: string; routeNote: string;
    memoryOn: boolean; skills: string[];
  }>(null);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [compressNotice, setCompressNotice] = useState("");
  const [profilePane, setProfilePane] = useState("");
  const cur = draft ?? {
    duty: saved?.duty ?? "",
    instructions: saved?.instructions ?? "",
    modelOverride: saved?.modelOverride ?? "",
    effortOverride: saved?.effortOverride ?? "",
    backupModel: saved?.backupModel ?? "",
    routeNote: saved?.routeNote ?? "",
    memoryOn: saved?.memoryOn ?? true,
    skills: saved?.skills ?? [],
  };
  const dirty =
    draft !== null &&
    JSON.stringify(draft) !==
      JSON.stringify({
        duty: saved?.duty ?? "", instructions: saved?.instructions ?? "",
        modelOverride: saved?.modelOverride ?? "",
        effortOverride: saved?.effortOverride ?? "",
        backupModel: saved?.backupModel ?? "",
        routeNote: saved?.routeNote ?? "",
        memoryOn: saved?.memoryOn ?? true, skills: saved?.skills ?? [],
      });
  const save = useMutation({
    mutationFn: () =>
      api.saveMemberProfile({
        botKey: bot.name,
        duty: cur.duty, instructions: cur.instructions,
        modelOverride: cur.modelOverride, effortOverride: cur.effortOverride,
        backupModel: cur.backupModel, routeNote: cur.routeNote,
        memoryOn: cur.memoryOn, skills: cur.skills,
        routines: saved?.routines ?? [],
      }),
    onSuccess: () => {
      setError("");
      setNotice("档案存好了，之后派活按这份档案交代。");
      setDraft(null);
      queryClient.invalidateQueries({ queryKey: ["member-profile", bot.name] });
    },
    onError: (e) => {
      setNotice("");
      setError(`没存上：${e instanceof Error ? e.message : "服务异常"}。改动还在页面上。`);
    },
  });
  const compress = useMutation({
    mutationFn: () =>
      api.requestContextCompress({
        botKey: bot.name, botCn: cn, platform: platformOf(bot.model, bot.name, bot.fn),
      }),
    onSuccess: (r) =>
      setCompressNotice(
        r.entry.status === "delivered"
          ? "压缩中，等他回报。"
          : "已排队，等投递。",
      ),
    onError: (e) =>
      setCompressNotice(`压缩指令没发出去：${e instanceof Error ? e.message : "服务异常"}。`),
  });
  const patch = (p: Partial<typeof cur>) => setDraft({ ...cur, ...p });
  const myTasks = snap.tasks.filter((t) => t.owner === bot.name);
  const myAwards = awards.filter((a) => a.botKey === bot.name);
  // 水位 (2026-12-18 水位B)：优先本席逐席行 (context-live seats, 按席名
  // 对上 bot 名/中文名); 对不上才退同平台参考并明标非本人, 再退累计用量。
  const seatWater = (snap.contextLive.seats ?? []).find(
    (s: any) => s.name && (s.name === bot.name || s.name === cn ||
      bot.name.includes(s.name) || cn.includes(s.name)),
  );
  // 同平台参考：优先 context-live 同平台最近会话的真上下文；没接上才退到
  // sessions-live 累计用量并明说不是当前上下文。没队员键，口径写清。
  const platform = platformOf(bot.model, bot.name, bot.fn).toLowerCase();
  const samePlatform = (agent: string) =>
    platform.includes(sessionAgentLabel(agent).toLowerCase()) ||
    sessionAgentLabel(agent).toLowerCase().includes(platform.split(" ")[0] ?? "");
  // 优先有真读数的同平台会话 (最近一条常是无读数的活动行, 拿它盖掉
  // 真数就是"每个 BOT 水位读不到"); 全无读数才退最近一条并明标原因。
  const waterContext = [...snap.contextLive.sessions.filter((s) => samePlatform(s.agent))].sort(
    (a, b) =>
      Number(b.contextTokens >= 0) - Number(a.contextTokens >= 0) ||
      (parseTime(b.lastActivityAt) ?? 0) - (parseTime(a.lastActivityAt) ?? 0),
  )[0];
  const platformSessions = snap.sessionsLive.sessions.filter((s) => samePlatform(s.agent));
  const waterSession = [...platformSessions].sort(
    (a, b) => (parseTime(b.lastActivityAt) ?? 0) - (parseTime(a.lastActivityAt) ?? 0),
  )[0];
  const inputCls =
    "mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]";
  const labelCls = "block text-sm text-[var(--dim)]";
  const statusWord = bot.running
    ? "在干活"
    : bot.stale
      ? "可能卡住"
      : bot.stopped
        ? "已停 · 旧记录"
        : "现在没在干活";
  return (
    <div className="wx-profile space-y-3">
      <section aria-label={`${cn}档案头`} className="grp px-5 py-4">
        <div className="flex items-center gap-4">
          <Avatar name={bot.name} running={bot.running} chief={isChief} size={72} />
          <div className="min-w-0 flex-1">
            <p className="flex flex-wrap items-baseline gap-x-2">
              <span className="text-[20px] font-bold leading-7 text-[var(--text)]">{cn}</span>
              {isChief && <span className="text-[13px] text-[var(--faint)]">总指挥</span>}
              {honor && (
                <span className="rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--accent)]">
                  <TierTag tier={honor.tier} /> · {honor.total} 分
                  {honor.autoMedals.length + honor.medals.length > 0
                    ? ` · ${honor.autoMedals.length + honor.medals.length} 章`
                    : ""}
                </span>
              )}
            </p>
            <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)]">
              {statusWord} · {fnLabel(bot.fn)}集群 · {platformTag(bot.model, bot.effort, bot.name, bot.fn)}
            </p>
            <p className="text-[13px] leading-5 tabular-nums text-[var(--dim)]">
              {bot.count} 条记录{bot.last ? ` · 最后活动 ${listTimeLabel(bot.last)}` : ""}
              {myTasks.length > 0 ? ` · 手上 ${myTasks.filter((t) => t.status !== "DONE").length} 件没做完` : ""}
            </p>
          </div>
        </div>
        {(bot.latest || bot.thinking) && (
          <p className="mt-2 text-[14px] leading-6 text-[var(--dim)] [overflow-wrap:anywhere]">
            最新一句：{cleanRecordText(bot.thinking || bot.latest)}
          </p>
        )}
        <div className="wx-profile-links mt-3">
          <button type="button" aria-label={`给${cn}发消息`} onClick={() => onSingle(bot)}
            className="wx-profile-link wx-profile-primary">
            发消息
          </button>
          <button type="button" aria-label={`派活给${cn}`} onClick={() => onSingle(bot)}
            className="wx-profile-link">
            派活
          </button>
          <button type="button" aria-haspopup="dialog" aria-label={`看${cn}的任务`} onClick={() => setProfilePane("任务与奖惩")}
            className="wx-profile-link">
            看任务
          </button>
          <button type="button" aria-label="看工作区文件" onClick={onGoFiles}
            className="wx-profile-link">
            文件
          </button>
          <button type="button" onClick={onRecords} className="wx-profile-link">往来记录</button>
        </div>
      </section>

      <section className="grp grp-divide" aria-label="个人档案功能"><HomePageRow title="上下文水位" value={seatWater ? (seatWater.contextTokens >= 0 ? "本席真值" : "本席读不到") : waterContext ? "同平台参考" : "未读到当前水位"} onClick={()=>setProfilePane("上下文水位")} /><HomePageRow title="档案配置" value={dirty ? "有未保存改动" : "职责、模型与技能"} onClick={()=>setProfilePane("档案配置")} /><HomePageRow title="定时例程" value={undefined} onClick={()=>setProfilePane("定时例程")} /><HomePageRow title="任务与奖惩" value={`${myTasks.length} 件任务${honor ? ` · ${honor.total} 分` : ""}`} onClick={()=>setProfilePane("任务与奖惩")} /></section>{profilePane==="上下文水位" && <HomeSubpage title={profilePane} onClose={()=>setProfilePane("")}><section className="grp px-4 py-3">
        {seatWater ? (
          <p className="mt-1 text-[14px] leading-6 tabular-nums text-[var(--text)]">
            {seatWater.name} · {seatWater.fn}{seatWater.channel ? ` · ${seatWater.channel}` : ""}
            <span className="block text-[13px] leading-5 text-[var(--dim)]">
              {seatWater.contextTokens >= 0
                ? `${seatWater.contextTokens} token${seatWater.windowTokens > 0 ? ` / ${seatWater.windowTokens}` : ""}${seatWater.usedPct >= 0 ? ` · ${Math.round(seatWater.usedPct * 10) / 10}%` : " · 窗口未知，占比算不出"}${seatWater.lastActivityAt ? ` · 最后活动 ${listTimeLabel(seatWater.lastActivityAt)}` : ""}`
                : `读不到当前水位：${seatWater.reasonText || "采集器没给出读数"}`}
              {snap.contextLive.generatedAt ? ` 水位数据 ${listTimeLabel(snap.contextLive.generatedAt)} 更新。` : ""}
            </span>
          </p>
        ) : waterContext ? (
          <>
            <div className="mt-2">
              <ContextWaterLine s={waterContext} autoCompact={snap.contextLive.policy.autoCompact} reference />
            </div>
            <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
              同平台（{sessionAgentLabel(waterContext.agent)}）最近会话
              {waterContext.title ? `「${waterContext.title}」` : ""}的上下文。
              {snap.contextLive.generatedAt ? `水位数据 ${listTimeLabel(snap.contextLive.generatedAt)} 更新。` : ""}
              {waterContext.contextTokens < 0 ? "这条没有读数，原因在上面那一行。" : ""}
            </p>
          </>
        ) : waterSession ? (
          <>
            <div className="mt-2">
              <WaterLine total={waterSession.tokens.total} />
            </div>
            <p className="mt-1 text-[13px] leading-5 text-[var(--dim)]">
              上下文水位未连接。同平台（{sessionAgentLabel(waterSession.agent)}）最近会话
              {waterSession.title ? `「${waterSession.title}」` : ""}只有累计用量。
            </p>
          </>
        ) : (
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">
            {snap.contextLive.seatsReadError || "水位暂无数据：本席不在逐席水位表里，也没有同平台会话可参考。"}
          </p>
        )}
        <button type="button" aria-label={`一键压缩${cn}的上下文`} disabled={compress.isPending}
          onClick={() => compress.mutate()}
          className="mt-3 flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2.5 text-[15px] font-semibold text-[var(--text)] disabled:opacity-50">
          一键压缩（发指令用他 CLI 自家压缩）
        </button>
        {compressNotice && (
          <p role="status" className="mt-2 text-[14px] leading-6 text-[var(--text)]">{compressNotice}</p>
        )}
      </section></HomeSubpage>}{profilePane==="档案配置" && <HomeSubpage title={profilePane} dirty={dirty} onClose={()=>setProfilePane("")}><section className="grp px-4 py-3">
        <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
          改了存好，之后派活按这份档案。
        </p>
        {profileQ.isError && profileQ.data && (
          <p role="alert" className="mt-2 flex flex-wrap items-center gap-2 text-[14px] leading-6 text-[var(--red)]">
            档案刷新失败，下面是上次读到的；保存前先重新加载确认。
            <button type="button" onClick={() => profileQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button>
          </p>
        )}
        {profileQ.isPending ? (
          <p className="mt-2 text-[14px] text-[var(--dim)]">读取档案中…</p>
        ) : profileQ.isError && !profileQ.data ? (
          <p role="alert" className="mt-2 flex flex-wrap items-center gap-2 text-[14px] leading-6 text-[var(--red)]">
            档案读取失败，先不显示空表单，免得保存时把原档案覆盖掉。
            <button type="button" onClick={() => profileQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button>
          </p>
        ) : (
          <div className="mt-3 space-y-3">
            <label className={labelCls}>
              职责（空着用「做{fnLabel(bot.fn)}这块」）
              <input {...FIELDS.saveMemberProfile.duty} type="text" aria-label={`${cn}的职责`}
                placeholder={`做${fnLabel(bot.fn)}这块`} value={cur.duty}
                onChange={(e) => patch({ duty: e.target.value })} className={inputCls} />
            </label>
            <label className={labelCls}>
              常驻指令（每次派活都带上）
              <textarea {...FIELDS.saveMemberProfile.instructions} aria-label={`${cn}的常驻指令`} rows={3}
                placeholder="比如：先报结论，证据带文件路径" value={cur.instructions}
                onChange={(e) => patch({ instructions: e.target.value })}
                className="mt-1 w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
            </label>
            <div className="flex flex-wrap gap-3">
              <label className={`${labelCls} min-w-[150px] flex-1`}>
                模型（记录里是 {modelText(bot.model)}）
                <input {...FIELDS.saveMemberProfile.modelOverride} type="text" aria-label={`${cn}的模型`}
                  placeholder={modelText(bot.model)} value={cur.modelOverride}
                  onChange={(e) => patch({ modelOverride: e.target.value })} className={inputCls} />
              </label>
              <label className={`${labelCls} min-w-[120px] flex-1`}>
                思考程度（记录里是 {effortText(bot.effort)}）
                <input {...FIELDS.saveMemberProfile.effortOverride} type="text" aria-label={`${cn}的思考程度`}
                  placeholder={effortText(bot.effort)} value={cur.effortOverride}
                  onChange={(e) => patch({ effortOverride: e.target.value })} className={inputCls} />
              </label>
            </div>
            <div className="flex flex-wrap gap-3">
              <label className={`${labelCls} min-w-[150px] flex-1`}>
                备用模型
                <input {...FIELDS.saveMemberProfile.backupModel} type="text" aria-label={`${cn}的备用模型`}
                  placeholder="主模型不行时换哪个" value={cur.backupModel}
                  onChange={(e) => patch({ backupModel: e.target.value })} className={inputCls} />
              </label>
              <label className={`${labelCls} min-w-[150px] flex-1`}>
                线路
                <input {...FIELDS.saveMemberProfile.routeNote} type="text" aria-label={`${cn}的线路`}
                  placeholder="比如：订阅快档 / 免费转发" value={cur.routeNote}
                  onChange={(e) => patch({ routeNote: e.target.value })} className={inputCls} />
              </label>
            </div>
            <label className="flex min-h-[48px] items-center gap-3 text-[15px] text-[var(--text)]">
              <input type="checkbox" aria-label={`${cn}的长期记忆开关`} checked={cur.memoryOn}
                onChange={(e) => patch({ memoryOn: e.target.checked })} className="h-6 w-6 shrink-0" />
              长期记忆{cur.memoryOn ? "开着（派活可引用）" : "关着（派活不引用长期记忆）"}
            </label>
            <div>
              <p className="text-sm text-[var(--dim)]">技能（点选，派活时交代）</p>
              <div className="mt-1.5 flex flex-wrap gap-2">
                {SKILLS.map((s) => {
                  const on = cur.skills.includes(s.cn);
                  return (
                    <button key={s.id} type="button" aria-pressed={on}
                      aria-label={`${on ? "去掉" : "加上"}技能 ${s.cn}`}
                      onClick={() =>
                        patch({
                          skills: on
                            ? cur.skills.filter((x) => x !== s.cn)
                            : [...cur.skills, s.cn],
                        })
                      }
                      className={`flex min-h-[48px] items-center rounded-full px-3.5 py-2 text-[13px] font-semibold ${
                        on ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface-alt)] text-[var(--text)]"
                      }`}>
                      {s.cn}
                    </button>
                  );
                })}
              </div>
            </div>
            {notice && <p role="status" className="text-[14px] font-medium text-[var(--text)]">{notice}</p>}
            {error && <p role="alert" className="text-[14px] text-[var(--red)]">{error}</p>}
            {dirty && (
              <button type="button" aria-label="保存档案" disabled={save.isPending}
                onClick={() => save.mutate()}
                className="flex min-h-[56px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-3 text-[16px] font-semibold text-[var(--on-accent)] disabled:opacity-50">
                保存档案
              </button>
            )}
          </div>
        )}
      </section></HomeSubpage>}{profilePane==="定时例程" && <HomeSubpage title={profilePane} onClose={()=>setProfilePane("")}><section className="grp px-4 py-3"><RoutinesSectionInner botKey={bot.name} botCn={cn} /></section></HomeSubpage>}{profilePane==="任务与奖惩" && <HomeSubpage title={profilePane} onClose={()=>setProfilePane("")}><section className="grp px-4 py-3">
        {honor && (
          <p className="mt-1 text-[14px] leading-6 tabular-nums text-[var(--dim)]">
            <TierTag tier={honor.tier} /> · 总分 {honor.total}（交付 {honor.delivery} · 质量 {honor.quality} · 贡献 {honor.contribution} · 亲授 {honor.granted}）
          </p>
        )}
        {honor && (honor.autoMedals.length > 0 || honor.medals.length > 0) && (
          <p className="mt-1.5 flex flex-wrap gap-2">
            {honor.autoMedals.map((m) => (
              <span key={m.id} className="flex items-center gap-1.5 text-[13px] text-[var(--dim)]">
                <MedalCoin Icon={Icon} char={m.char} name={m.name} />{m.name}
              </span>
            ))}
            {honor.medals.map((a) => (
              <span key={a.id} className="flex items-center gap-1.5 text-[13px] text-[var(--dim)]">
                <MedalCoin Icon={Icon} char={grantMedalOf(a.medal)?.char ?? "章"} name={grantMedalOf(a.medal)?.name ?? "勋章"} granted />
                {grantMedalOf(a.medal)?.name ?? a.medal}
              </span>
            ))}
          </p>
        )}
        {myAwards.length > 0 ? (
          <ul className="grp-divide mt-2 border-t border-[var(--border)]">
            {myAwards.slice(0, 10).map((a) => (
              <li key={a.id} className="py-2 text-[14px] leading-6 text-[var(--dim)] [overflow-wrap:anywhere]">
                <span className="font-medium text-[var(--text)]">
                  {a.kind === "medal" ? grantMedalOf(a.medal)?.name ?? "勋章" : a.kind === "deduct" ? "扣分" : "加分"}
                  {a.points !== 0 ? ` ${a.points > 0 ? "+" : ""}${a.points} 分` : ""}
                </span>
                {a.reason ? ` · ${a.reason}` : ""}
                <span className="tabular-nums text-[var(--faint)]"> · {listTimeLabel(a.createdAt)}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-1 text-[14px] leading-6 text-[var(--dim)]">还没有亲授奖惩记录。</p>
        )}
        {myTasks.length > 0 && (
          <ul className="grp-divide mt-2 border-t border-[var(--border)]">
            {myTasks.map((t) => (
              <li key={t.id}>
                <button type="button" aria-label={`打开任务：${plainTaskTitle(t)}`}
                  onClick={() => {setProfilePane("");onOpenTask(t);}}
                  className="flex min-h-[52px] w-full flex-wrap items-center gap-x-2 py-2 text-left">
                  <StatusDot status={t.status} stale={false} />
                  <span className="min-w-0 flex-1 text-[15px] font-medium leading-6 text-[var(--text)] [overflow-wrap:anywhere]">
                    {plainTaskTitle(t)}
                  </span>
                  <span className="shrink-0 text-[13px] text-[var(--dim)]">{STATUS_LABEL[t.status]}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section></HomeSubpage>}
    </div>
  );
}

// 文件只读浏览（共享工作区）：进文件夹、返回上级、点文件预览。
// 服务端 realpath 限定在工作区内，没有写/删/改名。
function SkillDiskSectionInner() {
  const {HomePageRow,HomeSubpage,listTimeLabel}=useDeps();
  const queryClient = useQueryClient();
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [form, setForm] = useState({ slug: "", name: "", description: "", body: "" });
  const [confirmUninstall, setConfirmUninstall] = useState("");
  const [skillPane,setSkillPane]=useState("");
  const diskQ = useQuery({
    queryKey: ["skills-disk"],
    queryFn: () => api.getSkillsDisk({}),
    refetchInterval: 20000,
    refetchIntervalInBackground: false,
  });
  const op = useMutation({
    mutationFn: (args: Parameters<typeof api.skillOp>[0]) => api.skillOp(args),
    onSuccess: (r) => {
      setError("");
      setNotice(r.message);
      setConfirmUninstall("");
      queryClient.invalidateQueries({ queryKey: ["skills-disk"] });
    },
    onError: (e) => {
      setNotice("");
      setError(`没成：${e instanceof Error ? e.message : "服务异常"}。文件状态没变。`);
    },
  });
  const skills = diskQ.data?.skills ?? [];
  const history = diskQ.data?.history ?? [];
  const btn =
    "flex min-h-[48px] items-center justify-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-[14px] font-semibold text-[var(--text)] disabled:opacity-50";
  const inputCls =
    "mt-1 min-h-[48px] w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]";
  return (
    <section aria-label="装新技能" className="grp px-5 py-4">
      <p className="text-[17px] font-semibold text-[var(--text)]">装新技能</p>
      <p className="mt-0.5 text-[13px] leading-5 text-[var(--dim)]">
        启用、停用、卸下都在这里操作。
      </p>
      {notice && <p role="status" className="mt-1 text-[14px] font-medium text-[var(--text)]">{notice}</p>}
      {error && <p role="alert" className="mt-1 text-[14px] text-[var(--red)]">{error}</p>}
      {diskQ.isError && diskQ.data && !diskQ.data.error && (
        <p role="alert" className="mt-2 flex flex-wrap items-center gap-2 text-[14px] leading-6 text-[var(--red)]">
          技能目录刷新失败，下面是上次读到的。
          <button type="button" onClick={() => diskQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button>
        </p>
      )}
      {diskQ.isPending ? (
        <p className="mt-2 text-[14px] text-[var(--dim)]">读取技能目录中…</p>
      ) : diskQ.isError && !diskQ.data ? (
        <p role="alert" className="mt-2 flex flex-wrap items-center gap-2 text-[14px] leading-6 text-[var(--red)]">
          技能目录读取失败，不是没有技能文件。
          <button type="button" onClick={() => diskQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button>
        </p>
      ) : diskQ.data?.error ? (
        <p role="alert" className="mt-2 flex flex-wrap items-center gap-2 text-[14px] leading-6 text-[var(--red)]">
          <span className="[overflow-wrap:anywhere]">{diskQ.data.error}</span>
          <button type="button" onClick={() => diskQ.refetch()} className="min-h-[44px] px-2 font-medium text-[var(--accent)]">重新加载</button>
        </p>
      ) : skills.length === 0 ? (
        <p className="mt-2 text-[14px] text-[var(--dim)]">技能目录里还没有技能文件。</p>
      ) : (
        <ul className="grp-divide mt-1">
          {skills.map((s) => (
            <li key={s.slug} className="py-3">
              <p className="flex flex-wrap items-baseline gap-x-2">
                <span className="min-w-0 flex-1 text-[16px] font-semibold leading-6 text-[var(--text)]">
                  {s.title || s.slug}
                </span>
                <span className={`shrink-0 rounded-full px-2.5 py-1 text-[12px] font-semibold ${
                  s.enabled ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "bg-[var(--surface-alt)] text-[var(--dim)]"
                }`}>
                  {s.enabled ? "启用中" : "已停用"}
                </span>
              </p>
              {s.description && (
                <p className="mt-0.5 text-[14px] leading-6 text-[var(--dim)] [overflow-wrap:anywhere]">{s.description}</p>
              )}
              <div className="mt-1 flex items-center gap-2"><button type="button" role="switch" aria-checked={s.enabled} aria-label={`切换技能 ${s.title || s.slug}`} disabled={op.isPending} onClick={()=>op.mutate({op:s.enabled?"disable":"enable",slug:s.slug,name:"",description:"",body:""})} style={{width:44,height:44,display:"flex",alignItems:"center"}}><span aria-hidden="true" style={{width:44,height:26,padding:3,borderRadius:15,background:s.enabled?"var(--accent)":"var(--border)",display:"flex",justifyContent:s.enabled?"flex-end":"flex-start",alignItems:"center"}}><span style={{width:20,height:20,borderRadius:"50%",background:"var(--surface)"}}/></span></button><button type="button" aria-haspopup="dialog" aria-label={`管理技能 ${s.title || s.slug}`} className="ml-auto min-h-[44px] px-1 text-sm text-[var(--accent)]" onClick={()=>{setConfirmUninstall("");setSkillPane(s.slug);}}>管理技能 ···</button></div>{skillPane===s.slug&&<HomeSubpage nested title={s.title||s.slug} onClose={()=>{setSkillPane("");setConfirmUninstall("");}}><section className="grp p-4"><p className="[overflow-wrap:anywhere]">{s.description}</p>              <div className="mt-2 flex flex-wrap gap-2">
                <button type="button" aria-label={`${s.enabled ? "停用" : "启用"}技能 ${s.title || s.slug}`}
                  disabled={op.isPending}
                  onClick={() => op.mutate({ op: s.enabled ? "disable" : "enable", slug: s.slug, name: "", description: "", body: "" })}
                  className={btn}>
                  {s.enabled ? "停用" : "启用"}
                </button>
                {s.hasBackup && (
                  <button type="button" aria-label={`回滚技能 ${s.title || s.slug} 到上一版`}
                    disabled={op.isPending}
                    onClick={() => op.mutate({ op: "rollback", slug: s.slug, name: "", description: "", body: "" })}
                    className={btn}>
                    回滚上一版
                  </button>
                )}
                {confirmUninstall === s.slug ? (
                  <button type="button" aria-label={`确认卸下技能 ${s.title || s.slug}`}
                    disabled={op.isPending}
                    onClick={() => op.mutate({ op: "uninstall", slug: s.slug, name: "", description: "", body: "" })}
                    className="flex min-h-[48px] items-center justify-center rounded-full bg-[var(--red)] px-4 py-2 text-[14px] font-semibold text-white disabled:opacity-50">
                    确认卸下
                  </button>
                ) : (
                  <button type="button" aria-label={`卸下技能 ${s.title || s.slug}`}
                    onClick={() => setConfirmUninstall(s.slug)} className={btn}>
                    卸下
                  </button>
                )}
              </div>
{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}</section></HomeSubpage>}
            </li>
          ))}
        </ul>
      )}
      <HomePageRow title="安装新技能" onClick={()=>setSkillPane("@install")}/>{skillPane==="@install"&&<HomeSubpage nested title="安装新技能" onClose={()=>setSkillPane("")}><section className="grp p-4">      <div className="mt-2 border-t border-[var(--border)] pt-3">
        <p className="text-[15px] font-semibold text-[var(--text)]">装一个新技能（真写文件）</p>
        <div className="mt-2 space-y-2">
          <label className="block text-sm text-[var(--dim)]">
            编号（小写字母/数字/-/_）
            <input {...FIELDS.skillOp.slug} type="text" aria-label="新技能编号"
              placeholder="比如 check-balance-first" value={form.slug}
              onChange={(e) => setForm({ ...form, slug: e.target.value })} className={inputCls} />
          </label>
          <label className="block text-sm text-[var(--dim)]">
            显示名
            <input {...FIELDS.skillOp.name} type="text" aria-label="新技能显示名"
              placeholder="比如：查账先行" value={form.name}
              onChange={(e) => setForm({ ...form, name: e.target.value })} className={inputCls} />
          </label>
          <label className="block text-sm text-[var(--dim)]">
            用途一句话（干什么、什么时候用）
            <input {...FIELDS.skillOp.description} type="text" aria-label="新技能用途"
              placeholder="查账时先看余额再决定派谁" value={form.description}
              onChange={(e) => setForm({ ...form, description: e.target.value })} className={inputCls} />
          </label>
          <label className="block text-sm text-[var(--dim)]">
            正文（步骤、规矩）
            <textarea {...FIELDS.skillOp.body} aria-label="新技能正文" rows={4}
              placeholder="把做法写清：先做什么、再做什么、什么不能做" value={form.body}
              onChange={(e) => setForm({ ...form, body: e.target.value })}
              className="mt-1 w-full rounded-2xl bg-[var(--surface-alt)] px-4 py-2.5 text-base leading-6 text-[var(--text)] outline-none placeholder:text-[var(--faint)]" />
          </label>
          <button type="button" aria-label="安装新技能到文件" disabled={op.isPending}
            onClick={() => {
              if (!/^[a-z0-9][a-z0-9_-]{1,63}$/.test(form.slug.trim())) {
                setError("编号只能用小写字母、数字、-、_，2–64 字。");
                return;
              }
              if (form.description.trim().length < 6) {
                setError("用途至少 6 个字，一句话说清。");
                return;
              }
              if (form.body.trim().length < 20) {
                setError("正文太短，至少 20 字，内容太短。");
                return;
              }
              op.mutate({ op: "install", slug: form.slug.trim(), name: form.name, description: form.description, body: form.body });
            }}
            className="flex min-h-[52px] w-full items-center justify-center rounded-full bg-[var(--accent)] px-4 py-2.5 text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50">
            装上（写文件）
          </button>
        </div>
      </div>
{notice&&<p role="status">{notice}</p>}{error&&<p role="alert">{error}</p>}</section></HomeSubpage>}
      {history.length > 0 && (
        <div className="mt-3 border-t border-[var(--border)] pt-2">
          <p className="text-[14px] font-semibold text-[var(--text)]">变更记录</p>
          <ul className="mt-1 space-y-1">
            {history.slice(0, 10).map((h, i) => (
              <li key={`${h.ts}-${i}`} className="flex flex-wrap gap-x-2 text-[13px] leading-5 text-[var(--dim)] [overflow-wrap:anywhere]">
                <span className="tabular-nums">{h.ts ? listTimeLabel(h.ts) : ""}</span>
                <span className="font-medium text-[var(--text)]">{h.slug}</span>
                <span>{h.note || h.op}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

export function SkillsPanel(props: any) { const { deps, ...rest } = props; return <DepsCtx.Provider value={deps}><SkillsPanelInner {...rest} /></DepsCtx.Provider>; }
export function ProfilePage(props: any) { const { deps, ...rest } = props; return <DepsCtx.Provider value={deps}><ProfilePageInner {...rest} /></DepsCtx.Provider>; }
