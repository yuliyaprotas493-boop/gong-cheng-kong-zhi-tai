// 按页懒拆（2026-12-18 工部大规模16）：奖惩榜/争议/回放三个非首屏面板
// 从 App.tsx 抽出，点开才下载本 chunk，首屏主包不背。共享小件由 App
// 注入 deps，避免为拆页先搬一整套共享层；面板逻辑与 UI 原样。
import { useEffect, useMemo, useRef, useState, type ComponentType } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, FIELDS } from "../api";
import { returnFocusFromListCollapse } from "../focusCollapse";
import { GRANT_MEDALS, grantMedalOf, isCollectiveKey, computeHonors, MedalCoin, type Award } from "../honorsShared";
const ICON = { medal: "medal", pause: "pause", play: "play" };
export type HonorsDeps = {
  Avatar: ComponentType<any>; Icon: ComponentType<any>; KindChip: ComponentType<any>;
  ApprovedTabs: ComponentType<any>; ApprovedDetail: ComponentType<any>;
  usePrefsCtx: () => any; fnLabel: (fn: string) => string;
  clockText: (v: string) => string; cleanRecordText: (t: string) => string;
  humanizeLog: (r: string) => string; ActivityRow: ComponentType<any>;
  MessageRow: ComponentType<any>; CapBar: ComponentType<any>;
  ExpandableText: ComponentType<any>; BottomSheet: ComponentType<any>;
  EvolutionSection: ComponentType<any>; TierTag: ComponentType<any>;
  parseTime: (v: string) => number | null; ageText: (ms: number) => string; plainTaskTitle: (t: any) => string;
};

// ---------- 奖惩制度：积分 / 勋章 / 排行榜 ----------
// 基础分按真实记录实时算，不落库、不编造：
//   交付：每件做完（他负责）+30；已交、等验收 +10
//   质量：每件他验收且已做完 +15，最多算 90（总指挥验收几十件不爆表）
//   贡献：想法路线记录每条 +1，最多算 120（防刷屏，交付才是大头）
// 亲授分：我亲手授勋章/加分/扣分，存服务端、带理由、可查可撤销。
// 总分 = 基础分 + 亲授分；等级随总分升降，扣分只降分降级，不羞辱。
export function HonorsPanel({deps,
  snap,
  bots,
  chief,
  awards,
  score,
  onBot,
}: {
  deps: HonorsDeps;
  snap: any;
  bots: any[];
  chief: any;
  awards: Award[];
  score?: { wired: boolean; autoCount: number; readError?: string } | null;
  onBot: (name: string) => void;
}) {
  const {Avatar,Icon,KindChip,ApprovedTabs,ApprovedDetail,usePrefsCtx,fnLabel,clockText,cleanRecordText,humanizeLog,ActivityRow,MessageRow,CapBar,ExpandableText,BottomSheet,EvolutionSection,TierTag,parseTime,ageText,plainTaskTitle}=deps;
  const { displayName } = usePrefsCtx();
  const queryClient = useQueryClient();
  const [grantOpen,setGrantOpen]=useState(false);
  const [expanded, setExpanded] = useState<string>("");
  const [showAll, setShowAll] = useState(false);
  const [rulesOpen, setRulesOpen] = useState(false);
  // 授奖表单
  const [pick, setPick] = useState<any>(null);
  const [pickQuery, setPickQuery] = useState("");
  const [mode, setMode] = useState<"medal" | "points" | "deduct">("medal");
  const [medalId, setMedalId] = useState<(typeof GRANT_MEDALS)[number]["id"]>("gongxun");
  const [points, setPoints] = useState(20);
  const [reason, setReason] = useState("");
  const [formError, setFormError] = useState("");
  const [doneNote, setDoneNote] = useState("");
  const formRef = useRef<HTMLDivElement | null>(null);

  const rows = useMemo(() => computeHonors(bots, snap, awards), [bots, snap, awards]);
  const visible = showAll ? rows : rows.slice(0, 10);
  const pickMatches = pickQuery.trim()
    ? bots
        .filter((b) => !isCollectiveKey(b.name))
        .filter((b) =>
          `${displayName(b.name)} ${fnLabel(b.fn)}`
            .toLowerCase()
            .includes(pickQuery.trim().toLowerCase()),
        )
        .slice(0, 8)
    : [];

  const grant = useMutation({
    mutationFn: (args: Parameters<typeof api.grantAward>[0]) => api.grantAward(args),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["awards"] });
      setReason("");
      setFormError("");
    },
    onError: (e) =>
      setFormError(e instanceof Error ? e.message : "没授上，稍后再试。"),
  });
  const revoke = useMutation({
    mutationFn: (id: string) => api.revokeAward({ id }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["awards"] }),
    onError: () => setFormError("没撤销成，稍后再试。"),
  });

  const startGrant = (bot: any) => {
    setPick(bot);
    setPickQuery("");
    setDoneNote("");
    setExpanded(""); setGrantOpen(true);
  };
  const submitGrant = () => {
    if (!pick) {
      setFormError("先选授给谁。");
      return;
    }
    if (!reason.trim()) {
      setFormError("写一句理由，他和大家都看得见为什么。");
      return;
    }
    const id =
      typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `award-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    const medal = grantMedalOf(medalId);
    grant.mutate(
      {
        id,
        botKey: pick.name,
        botCn: displayName(pick.name),
        kind: mode,
        medal: mode === "medal" ? medalId : "",
        points: mode === "medal" ? 0 : mode === "points" ? points : -points,
        reason: reason.trim(),
      },
      {
        onSuccess: () =>
          setDoneNote(
            mode === "medal"
              ? `已给${displayName(pick.name)}授${medal?.name ?? "勋章"}（+${medal?.points ?? 0} 分），记录在下面。`
              : mode === "points"
                ? `已给${displayName(pick.name)}加 ${points} 分，记录在下面。`
                : `已给${displayName(pick.name)}扣 ${points} 分，记录在下面。`,
          ),
      },
    );
  };

  const chipBtn = (active: boolean) =>
    `flex min-h-[48px] items-center justify-center rounded-full px-3.5 py-2 text-[15px] font-medium ${
      active
        ? "bg-[var(--accent)] text-[var(--on-accent)]"
        : "bg-[var(--surface-alt)] text-[var(--text)]"
    }`;

  return (
    <div className="space-y-3">
      {/* 排行榜在前，进化账本在页尾 */}
      <section aria-label="积分排行榜" className="grp">
        <div className="flex items-baseline gap-2 px-4 pb-1 pt-4">
          <h3 className="sec-title">排行榜</h3><button type="button" aria-haspopup="dialog" className="min-h-[44px] min-w-[48px] text-sm text-[var(--accent)]" onClick={()=>setGrantOpen(true)}>授奖 +</button>
          <span className="text-sm text-[var(--dim)]">
            {rows.length} 个人 · 按总分排
          </span>
          <button
            type="button"
            aria-expanded={rulesOpen}
            aria-label={rulesOpen ? "收起积分规则" : "看积分规则"}
            onClick={() => setRulesOpen((v) => !v)}
            className="ml-auto flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-2 text-sm font-medium text-[var(--text)]"
          >
            规则
          </button>
        </div>
        {rulesOpen && (
          <div className="obs-panel mx-4 mb-3 rounded-[20px] bg-[var(--surface-alt)] px-4 py-3 text-[15px] leading-7 text-[var(--text)]">
            <p>交付：做完一件事 +30、已交等验收 +10，最多算 180。没署名的集体成果不算到个人头上。</p>
            <p>质量：验收通过一件 +15，最多算 90。</p>
            <p>贡献：想法记录每条 +1，最多算 120。</p>
            <p>你亲授的勋章和加分另算，扣分只扣分、可能降级。</p>
            <p>等级：主干 180 分起 · 骨干 110 · 干将 60 · 帮手 25 · 新手。</p>
            <p>自动勋章：首交付、交付能手、顶梁章、严把关、想法多、想法王。</p>
          </div>
        )}
        <div className="grp-divide">
          {visible.map((r, i) => {
            const isOpen = expanded === r.bot.name;
            const medalCount = r.autoMedals.length + r.medals.length;
            return (
              <div key={r.bot.name}>
                <div className={`rank-row aw-rank-row flex items-center ${i < 3 ? "top3" : ""} ${i === 0 ? "top1" : ""}`} style={{ animationDelay: `${Math.min(i, 9) * 55}ms` }}>
                  <span
                    aria-label={`第 ${i + 1} 名`}
                    className="rank-no aw-rank-no"
                    style={{ animationDelay: `${Math.min(i, 9) * 55 + 120}ms` }}
                  >
                    {i + 1}
                  </span>
                  <span aria-hidden="true" className="aw-score-bar"><span className="aw-score-fill" style={{ width: `${Math.max(0, Math.min(100, (r.total / Math.max(1, rows[0]?.total ?? 1)) * 100))}%`, animationDelay: `${Math.min(i, 9) * 55 + 160}ms` }} /></span>
                  <Avatar
                    name={r.bot.name}
                    running={r.bot.running}
                    chief={r.bot.name === chief?.name}
                    size={46}
                  />
                  <button
                    type="button"
                    aria-expanded={isOpen}
                    aria-label={`看${displayName(r.bot.name)}的积分明细`}
                    onClick={() => setExpanded(isOpen ? "" : r.bot.name)}
                    className="min-h-[52px] min-w-0 flex-1 py-1 text-left"
                  >
                    <span className="one-line block text-[15px] font-semibold leading-5 text-[var(--text)]">
                      {displayName(r.bot.name)}
                      <span className="ml-1.5 rounded-full bg-[var(--surface-alt)] px-2 py-0.5 text-xs font-medium text-[var(--accent)]">
                        <TierTag tier={r.tier} />
                      </span>
                      {medalCount > 0 && (
                        <span className="ml-1.5 text-[13px] font-normal text-[var(--dim)]">
                          {medalCount} 枚章
                        </span>
                      )}
                    </span>
                    <span className="one-line block text-[13px] leading-5 text-[var(--dim)]">
                      {fnLabel(r.bot.fn)} · 做完 {r.doneCount} 件 · 记录 {r.bot.count} 条
                    </span>
                  </button>
                  <span className="rank-score aw-rank-score" style={{ animationDelay: `${Math.min(i, 9) * 55 + 200}ms` }}><b>{r.total}</b><span>分</span></span>
                  <button
                    type="button"
                    aria-label={`给${displayName(r.bot.name)}授奖或扣分`}
                    onClick={() => startGrant(r.bot)}
                    className="compact-text-action inline-flex items-center gap-1"
                  >
                    <Icon d={ICON.medal} size={15} />
                    授奖
                  </button>
                </div>
                {isOpen && (
                  <BottomSheet open={true} title={`${displayName(r.bot.name)} · 积分明细`} onClose={()=>setExpanded("")}><div className="obs-panel space-y-3 py-3">
                    <div className="text-3xl font-semibold tabular-nums">{r.total} <span className="text-sm">分</span></div>
                    {[["交付",r.delivery],["质量",r.quality],["贡献",r.contribution],["亲授净分",r.granted]].map(([label,value])=><div key={label}><div className="flex justify-between text-sm"><span>{label}</span><span className="tabular-nums">{value}</span></div><div role="img" aria-label={`${label} ${value} 分`} className="h-2 rounded-full bg-[var(--surface-alt)] overflow-hidden"><div className="aw-detail-fill h-full rounded-full" style={{background:Number(value)<0?"var(--red)":"var(--accent)",width:`${Math.abs(Number(value))/Math.max(1,r.delivery,r.quality,r.contribution,Math.abs(r.granted))*100}%`,transition:"width 220ms"}}/></div></div>)}
                    {awards.filter(a=>a.botKey===r.bot.name).length>0&&<div className="space-y-1 border-t border-[var(--border)] pt-2"><b className="text-sm">亲授积分变动</b>{awards.filter(a=>a.botKey===r.bot.name).map(a=><div key={a.id} className="flex justify-between gap-2 text-sm"><span className="min-w-0 break-words">{clockText(a.createdAt)} · {a.reason}</span><span className="tabular-nums shrink-0">{a.points>0?"+":""}{a.points}</span></div>)}</div>}
                    <p className="text-[14px] leading-6 text-[var(--dim)]">
                      交付 {r.delivery} 分 · 质量 {r.quality} 分 · 贡献 {r.contribution} 分
                      {r.granted !== 0
                        ? ` · 你亲授 ${r.granted > 0 ? "+" : ""}${r.granted} 分`
                        : ""}
                    </p>
                    {medalCount > 0 ? (
                      <div className="mt-2 flex flex-wrap gap-2">
                        {r.medals.map((a) => {
                          const m = grantMedalOf(a.medal);
                          return (
                            <span
                              key={a.id}
                              className="flex items-center gap-1.5 py-1 text-[13.5px] font-medium text-[var(--text)]"
                            >
                              <MedalCoin Icon={Icon} char={m?.char ?? "章"} name={m?.name ?? "勋章"} granted size={24} />
                              {m?.name ?? "勋章"}
                            </span>
                          );
                        })}
                        {r.autoMedals.map((m) => (
                          <span
                            key={m.id}
                            className="flex items-center gap-1.5 py-1 text-[13.5px] font-medium text-[var(--text)]"
                          >
                            <MedalCoin Icon={Icon} char={m.char} name={m.name} size={24} />
                            {m.name}
                          </span>
                        ))}
                      </div>
                    ) : (
                      <p className="mt-1 text-[14px] text-[var(--faint)]">
                        还没有勋章，做完事会自动发，你也可以亲授。
                      </p>
                    )}
                    <button
                      type="button"
                      aria-label={`跟${displayName(r.bot.name)}单聊`}
                      onClick={() => onBot(r.bot.name)}
                      className="mt-2 flex min-h-[48px] items-center rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
                    >
                      跟他说话
                    </button>
                  </div></BottomSheet>
                )}
              </div>
            );
          })}
        </div>
        {rows.length > 10 && (
          <button
            type="button"
            aria-expanded={showAll}
            aria-label={showAll ? "只看前 10 名" : `看全部 ${rows.length} 个人`}
            onClick={(e) => {
              // 收起时第 10 名之后的行卸载，焦点在其中则还给本钮（真渲染13）。
              if (showAll)
                returnFocusFromListCollapse(
                  e.currentTarget,
                  e.currentTarget.parentElement?.querySelector(".grp-divide"),
                  10,
                );
              setShowAll((v) => !v);
            }}
            className="flex min-h-[52px] w-full items-center justify-center border-t border-[var(--border)] text-[15px] font-medium text-[var(--accent)]"
          >
            {showAll ? "只看前 10 名" : `看全部 ${rows.length} 个人`}
          </button>
        )}
        {rows.length === 0 && (
          <p className="px-4 py-8 text-center text-[15px] text-[var(--dim)]">
            名单还没加载出来，稍等一下。
          </p>
        )}
      </section>

      {/* 你来授奖 / 扣分 */}
      <BottomSheet open={grantOpen} title="授奖与积分调整" onClose={()=>setGrantOpen(false)}><section aria-label="授奖" className="px-1 py-3" ref={formRef}>
        <h3 className="sec-title">你来授奖</h3>
        <p className="mt-1 text-sm leading-6 text-[var(--dim)]">
          选人、选勋章或分数、写一句理由，点下去立刻进排行榜，记录在下面可查。
        </p>
        {pick ? (
          <div className="award-target mt-3">
            <Avatar name={pick.name} running={pick.running} chief={pick.name === chief?.name} size={38} />
            <span className="min-w-0 flex-1">
              <span className="one-line block text-[15px] font-semibold text-[var(--text)]">
                {displayName(pick.name)}
              </span>
              <span className="one-line block text-[13px] text-[var(--dim)]">
                {fnLabel(pick.fn)} · 现在 {rows.find((r) => r.bot.name === pick.name)?.total ?? 0} 分
              </span>
            </span>
            <button
              type="button"
              aria-label="换一个人"
              onClick={() => setPick(null)}
              className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface)] px-3.5 py-2 text-sm font-medium text-[var(--text)]"
            >
              换人
            </button>
          </div>
        ) : (
          <div className="mt-3">
            <input
              type="search"
              aria-label="找要授奖的人：按名字找"
              placeholder="找要授奖的人：按名字找"
              value={pickQuery}
              onChange={(e) => setPickQuery(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Escape" && pickQuery) { e.stopPropagation(); setPickQuery(""); } }}
              className="min-h-[52px] w-full px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
            />
            {pickQuery.trim() && pickMatches.length === 0 && (
              <p role="status" className="mt-2 px-1 text-sm text-[var(--dim)]">没找到叫这个名字的人，换个字试试。</p>
            )}
            {pickMatches.length > 0 && (
              <div className="grp-divide mt-2 rounded-[20px] bg-[var(--surface-alt)]">
                {pickMatches.map((b) => (
                  <button
                    key={b.name}
                    type="button"
                    aria-label={`选${displayName(b.name)}授奖`}
                    onClick={() => startGrant(b)}
                    className="flex min-h-[52px] w-full items-center gap-2.5 px-3 py-1.5 text-left"
                  >
                    <Avatar name={b.name} running={b.running} chief={b.name === chief?.name} size={34} />
                    <span className="one-line min-w-0 flex-1 text-[15px] font-medium text-[var(--text)]">
                      {displayName(b.name)}
                      <span className="ml-1.5 text-[13px] font-normal text-[var(--dim)]">
                        {fnLabel(b.fn)}
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        <div className="mt-3 grid grid-cols-3 compact-tabs" role="group" aria-label="授奖方式">
          <button type="button" aria-pressed={mode === "medal"} onClick={() => setMode("medal")} className={chipBtn(mode === "medal")}>
            授勋章
          </button>
          <button type="button" aria-pressed={mode === "points"} onClick={() => setMode("points")} className={chipBtn(mode === "points")}>
            <span className="inline-flex items-center justify-center gap-1"><Icon d="ptPlus" size={16} />加分</span>
          </button>
          <button type="button" aria-pressed={mode === "deduct"} onClick={() => setMode("deduct")} className={chipBtn(mode === "deduct")}>
            <span className="inline-flex items-center justify-center gap-1"><Icon d="ptMinus" size={16} />扣分</span>
          </button>
        </div>

        {mode === "medal" ? (
          <div className="mt-3 grid grid-cols-2 gap-2" role="group" aria-label="选勋章">
            {GRANT_MEDALS.map((m) => (
              <button
                key={m.id}
                type="button"
                aria-pressed={medalId === m.id}
                aria-label={`${m.name}，加 ${m.points} 分，${m.hint}`}
                onClick={() => setMedalId(m.id)}
className="medal-chip flex items-center gap-2.5"
              >
                <MedalCoin Icon={Icon} char={m.char} name={m.name} granted={medalId === m.id} size={36} />
                <span className="min-w-0">
                  <span className="block text-[15px] font-semibold leading-5 text-[var(--text)]">
                    {m.name} +{m.points}
                  </span>
                  <span className="block text-[13px] leading-5 text-[var(--dim)]">{m.hint}</span>
                </span>
              </button>
            ))}
          </div>
        ) : (
          <div className="mt-3 flex flex-wrap gap-2" role="group" aria-label={mode === "points" ? "加多少分" : "扣多少分"}>
            {[10, 20, 30, 50].map((p) => (
              <button
                key={p}
                type="button"
                aria-pressed={points === p}
                aria-label={`${mode === "points" ? "加" : "扣"} ${p} 分`}
                onClick={() => setPoints(p)}
                className={`${chipBtn(points === p)} min-w-[72px] flex-1 tabular-nums`}
              >
                {mode === "points" ? "+" : "−"}
                {p} 分
              </button>
            ))}
          </div>
        )}

        <input
          type="text"
          aria-label="理由"
          placeholder={mode === "deduct" ? "理由：这次哪里没做好" : "理由：这次哪里干得好"}
          value={reason}
          {...FIELDS.grantAward.reason}
          onChange={(e) => setReason(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") submitGrant(); }}
          className="mt-3 min-h-[52px] w-full rounded-full bg-[var(--surface-alt)] px-4 py-2 text-base text-[var(--text)] outline-none placeholder:text-[var(--faint)]"
        />
        {formError && (
          <p role="alert" className="mt-2 text-sm font-medium text-[var(--red)]">
            {formError}
          </p>
        )}
        {doneNote && (
          <p role="status" className="mt-2 text-sm font-medium text-[var(--accent)]">
            {doneNote}
          </p>
        )}
        {(
          <p className="award-summary mt-3" role="status">
            {pick && <Avatar name={pick.name} size={30} />}
            <span>{pick ? `${displayName(pick.name)} · ${mode === "medal" ? `${grantMedalOf(medalId)?.name ?? "勋章"} · +${grantMedalOf(medalId)?.points ?? 0}分` : mode === "points" ? `加分 · +${points}分` : `扣分 · −${points}分`}` : "还没选人 · 先在上面选授给谁"}</span>
          </p>
        )}
        <button
          type="button"
          aria-label={
            pick
              ? mode === "medal"
                ? `给${displayName(pick.name)}授${grantMedalOf(medalId)?.name ?? "勋章"}`
                : mode === "points"
                  ? `给${displayName(pick.name)}加 ${points} 分`
                  : `给${displayName(pick.name)}扣 ${points} 分`
              : "先选人再授奖"
          }
          disabled={grant.isPending}
          onClick={submitGrant}
          className="mt-3 flex min-h-[48px] w-full items-center justify-center gap-2 rounded-xl bg-[var(--accent)] text-[15px] font-semibold text-[var(--on-accent)] disabled:opacity-50"
        >
          <Icon d={ICON.medal} size={19} />
          {grant.isPending
            ? "正在记…"
            : !pick
              ? "先选人"
              : mode === "medal"
                ? `授${grantMedalOf(medalId)?.name ?? "勋章"}给${displayName(pick.name)}`
                : mode === "points"
                  ? `给${displayName(pick.name)}加 ${points} 分`
                  : `给${displayName(pick.name)}扣 ${points} 分`}
        </button>
      </section></BottomSheet>

      {/* 奖惩记录：自动记分账本（回执落盘程序记账）+ 亲授记录。 */}
      <section aria-label="奖惩记录" className="grp">
        <div className="flex items-baseline gap-2 px-4 pb-1 pt-4">
          <h3 className="sec-title">奖惩记录</h3>
          <span className="text-sm text-[var(--dim)]">
            {awards.length > 0
              ? `亲授 ${awards.filter((a) => !a.auto).length} 条 · 自动记分 ${awards.filter((a) => a.auto).length} 条`
              : "还没有你亲授的"}
          </span>
        </div>
        {score && !score.wired && score.readError ? (
          <p className="px-4 pb-1 text-[13px] leading-6 text-[var(--dim)]">自动记分暂不可用：{score.readError}</p>
        ) : null}
        {awards.length === 0 ? (
          <p className="px-4 pb-5 pt-1 text-[15px] leading-7 text-[var(--dim)]">
            谁干得好，就在上面给他授一枚章；没做好扣分也行，只扣分、不羞辱。授过的都记在这里。
          </p>
        ) : (
          <div className="grp-divide pb-2">
            {awards.map((a, ai) => {
              const m = a.kind === "medal" ? grantMedalOf(a.medal) : undefined;
              const when = parseTime(a.createdAt);
              return (
                <div key={a.id} className="aw-record-row flex items-center gap-2.5 px-4 py-2" style={{ animationDelay: `${Math.min(ai, 9) * 45}ms` }}>
                  {a.kind === "medal" ? (
                    <MedalCoin Icon={Icon} char={m?.char ?? "章"} name={m?.name ?? "勋章"} granted size={36} />
                  ) : (
                    <span
                      aria-hidden="true"
                      className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-[var(--surface-alt)] text-[15px] font-bold tabular-nums text-[var(--accent)]"
                    >
                      {a.points > 0 ? `+${a.points}` : a.points}
                    </span>
                  )}
                  <span className="min-w-0 flex-1">
                    <span className="block break-words text-[15px] font-semibold leading-5 text-[var(--text)]">
                      {a.botCn}
                      {a.kind === "medal"
                        ? ` · ${m?.name ?? "勋章"} +${a.points} 分`
                        : a.kind === "points"
                          ? ` · 加 ${a.points} 分`
                          : ` · 扣 ${-a.points} 分`}
                    </span>
                    <span className="block break-words text-[14px] leading-6 text-[var(--dim)]">
                      {a.reason}
                      {when !== null ? ` · ${ageText(Date.now() - when)}` : ""}
                    </span>
                  </span>
                  <button
                    type="button"
                    aria-label={`撤销这条记录：${a.botCn} ${a.reason}`}
                    disabled={revoke.isPending}
                    onClick={() => revoke.mutate(a.id)}
                    className="flex min-h-[48px] shrink-0 items-center rounded-full bg-[var(--surface-alt)] px-3.5 py-2 text-sm font-medium text-[var(--dim)] disabled:opacity-50"
                  >
                    撤销
                  </button>
                </div>
              );
            })}
          </div>
        )}
      </section>
      <EvolutionSection snap={snap} />
    </div>
  );
}

const DISPUTE_WORDS = ["红", "缺陷", "待核", "分歧", "裁决", "假测试", "不过门", "失败", "冲突", "质疑", "复核"];

export function DisputesPanel({ deps, snap, onBot }: { deps: HonorsDeps; snap: any; onBot: (name: string) => void }) {
  const {Avatar,Icon,KindChip,ApprovedTabs,ApprovedDetail,usePrefsCtx,fnLabel,clockText,cleanRecordText,humanizeLog,ActivityRow,MessageRow,CapBar,ExpandableText,BottomSheet,EvolutionSection,TierTag,parseTime,ageText,plainTaskTitle}=deps;
  const { displayName } = usePrefsCtx(); const [status,setStatus]=useState("VERIFYING");
  const verifying = snap.tasks.filter((t) => t.status === "VERIFYING" || t.status === "FAILED");
  const flagged = snap.messages.filter(
    (m) =>
      m.kind === "review-request" ||
      m.kind === "ruling" ||
      m.kind === "review" ||
      DISPUTE_WORDS.some((w) => m.text.includes(w)),
  );
  return (
    <div>
      <ApprovedTabs label="验收状态分类" value={status} onChange={setStatus} items={[{id:"VERIFYING",label:`待验收 ${verifying.filter(t=>t.status==="VERIFYING").length}`},{id:"FAILED",label:`失败 ${verifying.filter(t=>t.status==="FAILED").length}`},{id:"BLOCKED",label:`等前置 ${snap.tasks.filter(t=>t.status==="BLOCKED").length}`},{id:"records",label:`复核 ${flagged.length}`}]}/>
      {status!=="records" && (
        <>
          <h3 className="mt-7 text-base font-semibold text-[var(--text)]">等裁决的任务</h3>
          <div className="grp grp-divide mt-1">
            {snap.tasks.filter(t=>t.status===status).map((t) => (
              <div key={t.id} className="px-3 py-3">
                <p className="break-words text-[16px] font-bold leading-6 text-[var(--text)]">{plainTaskTitle(t)}</p>
                <p className="verdict wait mt-0.5">结论：{t.status === "FAILED" ? "没通过，等裁决" : t.status==="BLOCKED"?"等待前置任务":"等验收过关"}</p>
                {t.evidence && (
                  <ApprovedDetail title="查看验收"><ExpandableText text={t.evidence}/></ApprovedDetail>
                )}
                <p className="mt-1 pl-6 text-[13px] text-[var(--dim)]">
                  {t.owner && (
                    <button type="button" aria-label={`跟负责的${displayName(t.owner)}单聊`} onClick={() => onBot(t.owner)} className="inline-flex min-h-[44px] items-center px-1 hover:underline">
                      负责 {displayName(t.owner)}
                    </button>
                  )}
                  {t.reviewer && (
                    <>
                      {" · "}
                      <button type="button" aria-label={`跟验收的${displayName(t.reviewer)}单聊`} onClick={() => onBot(t.reviewer)} className="inline-flex min-h-[44px] items-center px-1 hover:underline">
                        验收 {displayName(t.reviewer)}
                      </button>
                    </>
                  )}
                </p>
              </div>
            ))}
          </div>
        </>
      )}
      {status!=="records"&&!snap.tasks.some(t=>t.status===status)&&<p className="wx3-meta">此状态暂无任务</p>}{status==="records"&&<><h3 className="mt-7 text-base font-semibold text-[var(--text)]">复核 / 裁决记录</h3>
      {flagged.length === 0 ? (
        <p className="py-8 text-center text-sm text-[var(--dim)]">暂无复核记录。</p>
      ) : (
        <div>
          {flagged.slice(0, 60).map((m) => (
            <MessageRow key={m.id} m={m} onBot={onBot} />
          ))}
        </div>
      )}</>}
    </div>
  );
}

export function ReplayPanel({deps,
  snap,
  history,
  onBot,
}: {
  deps: HonorsDeps;
  snap: any;
  history: any[];
  onBot: (name: string) => void;
}) {
  const {Avatar,Icon,KindChip,ApprovedTabs,ApprovedDetail,usePrefsCtx,fnLabel,clockText,cleanRecordText,humanizeLog,ActivityRow,MessageRow,CapBar,ExpandableText,BottomSheet,EvolutionSection,TierTag,parseTime,ageText,plainTaskTitle}=deps;
  const stream = useMemo(() => {
    const events = [...snap.events].reverse().map((e, i) => ({
      key: `e-${i}`,
      time: e.time,
      from: "总指挥",
      text: e.text,
      kind: "广播",
    }));
    const msgs = [...snap.messages]
      .filter((m) => m.source === "直发记录")
      .sort((a, b) => (parseTime(a.time) ?? 0) - (parseTime(b.time) ?? 0))
      .map((m) => ({ key: `m-${m.id}`, time: m.time, from: m.from, text: m.text, kind: m.kind }));
    return [...events, ...msgs].sort((a,b)=>(parseTime(a.time) ?? 0)-(parseTime(b.time) ?? 0));
  }, [snap]);
  const [index, setIndex] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const current = index === null ? stream.length : Math.min(index, stream.length);

  useEffect(() => {
    if (!playing) return;
    const timer = setInterval(() => {
      setIndex((v) => {
        const next = (v === null ? 0 : v) + 1;
        if (next >= stream.length) {
          setPlaying(false);
          return stream.length;
        }
        return next;
      });
    }, 1100);
    return () => clearInterval(timer);
  }, [playing, stream.length]);

  const visible = stream.slice(Math.max(0, current - 30), current);
  const hist = [...history].sort((a,b)=>(parseTime(b.at) ?? 0)-(parseTime(a.at) ?? 0));
  const last = hist[0];
  // 会话口径历史点（kind=sessions）：只说会话和人数，不冒充任务件数；
  // 真任务历史点才说做完几件（刑部审加速前端11条件2）。
  const isSessions = (h: any) => h?.kind === "sessions" || h?.sessions != null;
  const sentence = (h: any) =>
    isSessions(h)
      ? `${h.sessions ?? 0} 个会话 · ${h.activeWorking ?? 0} 人在干活${h.waitingPeople ? ` · ${h.waitingPeople} 人在等` : ""}（任务历史还没接通，这不是任务件数）`
      : `做完 ${h.done} 件（共 ${h.total}）${h.running ? `，${h.running} 件在做` : ""}${h.blocked ? `，${h.blocked} 件在等（等前面的事、等拍板或等补充）` : ""}`;
  const [more, setMore] = useState(20);
  const [replayTab,setReplayTab]=useState("snap");
  const [snapPos,setSnapPos]=useState<number|null>(null);
  const snapshotIndex=Math.min(snapPos??0,Math.max(0,hist.length-1));
  const selectedSnapshot=hist[snapshotIndex];
  // 连续相同状态合并成区间：看事情怎么发展，不重复读同一句；原始快照可展开。
  const ranges: { key: string; items: any[]; text: string; change: string }[] = [];
  for (const [i,h] of hist.entries()) {
    const text = sentence(h);
    const prev = ranges[ranges.length - 1];
    if (prev && prev.text === text && prev.items[0].at.slice(0,10) === h.at.slice(0,10)) prev.items.push(h);
    else {
      const older = hist[i + 1];
      const change = !older ? text
        : isSessions(h) || isSessions(older) ? text
        : h.done !== older.done ? `完成数从 ${older.done} 件变成 ${h.done} 件，现在${text}`
        : h.blocked !== older.blocked ? `在等的从 ${older.blocked} 件变成 ${h.blocked} 件，现在${text}`
        : h.running !== older.running ? `在做的从 ${older.running} 件变成 ${h.running} 件，现在${text}`
        : text;
      ranges.push({ key: h.at, items: [h], text, change });
    }
  }
  const dayOf = (iso: string) => iso.slice(0, 10);
  let lastDay = "";
  return (
    <div>
      <ApprovedTabs label="以前的情况分类" value={replayTab} onChange={v=>{setPlaying(false);setReplayTab(v);}} items={[{id:"snap",label:"当时情况"},{id:"events",label:"事件回放"}]}/>
      {replayTab==="snap"&&<>
      {selectedSnapshot&&<section className="grp px-4 py-3" aria-label="历史位置"><p className="text-sm text-[var(--dim)]">{clockText(selectedSnapshot.at)}</p>{isSessions(selectedSnapshot)?<><p className="text-[24px] font-semibold tabular-nums">{selectedSnapshot.sessions ?? 0} 个会话</p><p className="text-sm text-[var(--dim)]">{selectedSnapshot.activeWorking ?? 0} 人在干活 · {selectedSnapshot.waitingPeople ?? 0} 人在等</p><p role="status" className="mt-1 text-[13px] leading-5 text-[var(--dim)]">{selectedSnapshot.tasksNote || "任务历史还没接通：这里是会话和人数，不是任务件数"}。人数和任务件数分开看。</p></>:<><p className="text-[24px] font-semibold tabular-nums">{selectedSnapshot.done} / {selectedSnapshot.total}</p><p className="text-sm text-[var(--dim)]">在做 {selectedSnapshot.running} · 等待 {selectedSnapshot.blocked}</p></>}<input type="range" aria-label="当时情况位置" min={0} max={Math.max(0,hist.length-1)} value={hist.length-1-snapshotIndex} onChange={e=>setSnapPos(hist.length-1-Number(e.target.value))} className="min-h-[44px] w-full accent-[var(--accent)]"/><p className="text-sm text-[var(--dim)]">{hist.length-snapshotIndex} / {hist.length} 条</p></section>}
      <div className="grp wx3-history-head"><span className="wx3-meta">最近一次 {last ? clockText(last.at) : "暂无"}</span><b>{last ? sentence(last) : "还没有历史记录"}</b><span className="wx3-meta">{history.length} 条记录 · {ranges.length} 段变化</span></div>
      {ranges.length > 0 && (
        <section aria-label="以前的时间点" className="wx3-history mt-2">
          {ranges.slice(0, more).map((r) => {
            const day = dayOf(r.items[0].at);
            const head = day !== lastDay ? day : "";
            lastDay = day;
            const from = r.items[r.items.length - 1];
            return (
              <div key={r.key}>
                {head && <p className="hist-date">{head}</p>}
                <div className="hist-range wx3-history-row">
                  <p className="chg">{r.change}</p>
                  <p className="meta">
                    {clockText(from.at)}{r.items.length > 1 ? ` – ${clockText(r.items[0].at)} · 含 ${r.items.length} 条原始记录` : ""}
                  </p>
                  {r.items.length > 1 && (
                    <details>
                      <summary className="flex min-h-[44px] cursor-pointer items-center">展开这 {r.items.length} 条原始记录</summary>
                      <div>
                        {r.items.map((h, i) => (
                          <ActivityRow key={`${h.at}-${i}`} time={h.at}
                            label={<span className="text-[var(--text)]">{sentence(h)}</span>}
                            text={h.latestEvent ? humanizeLog(h.latestEvent) : "这个时间点没有别的说明。"} />
                        ))}
                      </div>
                    </details>
                  )}
                </div>
              </div>
            );
          })}
          {ranges.length > more && (
            <button type="button" onClick={() => setMore((v) => v + 30)}
              className="flex min-h-[48px] w-full items-center justify-center text-[14px] font-medium text-[var(--accent)]">
              再看早一点的（还有 {ranges.length - more} 段变化）
            </button>
          )}
        </section>
      )}
      </>}
      {replayTab==="events"&&<section className="grp mt-3 py-3" aria-label="事件回放">
        <div className="px-4 pb-4">
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          aria-label={playing ? "暂停回放" : "播放回放"}
          aria-pressed={playing}
          onClick={() => {
            if (!playing && current >= stream.length) setIndex(0);
            setPlaying((v) => !v);
          }}
          className="flex min-h-[48px] items-center gap-1.5 rounded-full bg-[var(--accent)] px-4 py-2 text-sm font-medium text-[var(--on-accent)]"
        >
          <Icon d={playing ? ICON.pause : ICON.play} size={15} />
          {playing ? "暂停" : "播放"}
        </button>
        <button
          type="button"
          onClick={() => {
            setPlaying(false);
            setIndex(Math.min(stream.length, current + 1));
          }}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
        >
          下一步
        </button>
        <button
          type="button"
          onClick={() => {
            setPlaying(false);
            setIndex(0);
          }}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
        >
          回到开头
        </button>
        <button
          type="button"
          onClick={() => {
            setPlaying(false);
            setIndex(null);
          }}
          className="min-h-[48px] rounded-full bg-[var(--surface-alt)] px-4 py-2 text-sm font-medium text-[var(--text)]"
        >
          最新
        </button>
        <span className="ml-auto">
          <CapBar shown={current} total={stream.length} label="步" />
        </span>
      </div>
      <input
        type="range"
        aria-label="回放进度"
        min={0}
        max={stream.length}
        value={current}
        onChange={(e) => {
          setPlaying(false);
          setIndex(Number(e.target.value));
        }}
        className="mt-3 min-h-[44px] w-full accent-[var(--accent)]"
      />
      {stream.length === 0 ? (
        <p className="py-12 text-center text-sm text-[var(--dim)]">还没有可回放的记录。</p>
      ) : current === 0 ? (
        <p className="py-12 text-center text-sm text-[var(--dim)]">在开头。点播放，逐条重现。</p>
      ) : (
        <div className="mt-2">
          {visible.map((s) => (
            <div key={s.key} className="obs-item flex gap-3 py-2">
              <div className="min-w-0 flex-1">
                <p className="flex flex-wrap items-center gap-x-1.5 text-[13px]">
                  <button type="button" aria-label={`跟${s.from}单聊`} onClick={() => onBot(s.from)} className="inline-flex min-h-[44px] items-center px-1 font-semibold text-[var(--text)] hover:underline">
                    {s.from}
                  </button>
                  {s.kind !== "广播" && <KindChip kind={s.kind} />}
                  <span className="tabular-nums text-[var(--faint)]">{clockText(s.time)}</span>
                </p>
                <ExpandableText text={humanizeLog(s.text)} />
              </div>
            </div>
          ))}
        </div>
      )}
        </div>
      </section>}
    </div>
  );
}
