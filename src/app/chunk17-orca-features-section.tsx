// 第三刀拆分（编译型蜂群）：自 src/App.tsx 原文搬运，行为不变。
// 原 App.tsx 5084–5461 行。
import { ApprovedOrcaDetail, ApprovedTabs, clockText, DetailLine, ExpandableText, FoldRow, gitShort, ListMoreFooter, orcaGateDecided, plainTaskTitle, type Snapshot, summaryOf, TOP_CARD_INITIAL, useDecisionsCtx, useListLimit } from "./index";
import { BottomSheet, useState } from "./externals";

export function OrcaFeaturesSection({
  snap,
  onCompose,
}: {
  snap: Snapshot;
  onCompose: (text: string) => void;
}) {
  const [section,setSection]=useState("0"); const [diffId,setDiffId]=useState("");
  const { hidden: decidedHidden } = useDecisionsCtx();
  const orca = snap.orca;
  const openGates = orca.gates.filter(
    (g) => g.status !== "resolved" && !orcaGateDecided(g, decidedHidden),
  ).length;
  const gitWorktrees = snap.git.repos.flatMap((r) =>
    r.worktrees.map((w) => ({ repo: r.name, ...w })),
  );
  // Orca's own task records carry their worktree even when the git
  // reading is older/absent; merge both, dedupe by path.
  const worktrees = [...gitWorktrees];
  for (const t of orca.tasks) {
    if (
      t.worktree &&
      !worktrees.some(
        (w) => w.pathLabel === t.worktree || t.worktree.endsWith(w.pathLabel.replace(/^~/, "")),
      )
    ) {
      worktrees.push({
        repo: "Orca",
        pathLabel: t.worktree,
        branch: t.branch,
        head: "",
        dirty: t.filesModified.length > 0 ? t.filesModified.length : -1,
      });
    }
  }
  const withDiff = orca.tasks.filter((t) => t.diffText);
  const previews = snap.tasks.filter((t) => t.previewUrl);
  const diffFileTasks = orca.tasks.filter((t) => t.filesModified.length > 0);
  // 手机 orca 功能子列表限量（加速前端26）：页签 hidden 仍挂 DOM，
  // 工作间/改动行/差异按钮/预览各初始10，计数徽标全量不藏件。
  const worktreeList = useListLimit(worktrees.length, TOP_CARD_INITIAL);
  const diffFileList = useListLimit(diffFileTasks.length, TOP_CARD_INITIAL);
  const diffBtnList = useListLimit(withDiff.length, TOP_CARD_INITIAL);
  const previewList = useListLimit(previews.length, TOP_CARD_INITIAL);
  const serverText =
    orca.serverRunning === true
      ? "Orca 服务现在开着"
      : orca.serverRunning === false
        ? "Orca 服务现在没开，这是正常的：按需启停，派活前才起，闲时不占内存"
        : "未连接";
  return (
    <section
      aria-label="Orca 功能"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">Orca 功能</h2>
      <p className="mt-1 text-sm leading-5 text-[var(--dim)]">
        {orca.connected
          ? `已连接${orca.readAt ? `，数据读于 ${clockText(orca.readAt)}` : ""}。${serverText}。`
          : "Orca 是干活的执行层，控制台是给你看的这一层。"}
      </p>
      <div className="mt-2 space-y-3"><ApprovedTabs label="Orca 工作视图" items={[{"id": "0", "label": "编排"}, {"id": "1", "label": "工作间"}, {"id": "2", "label": "差异"}, {"id": "3", "label": "终端"}, {"id": "4", "label": "预览"}, {"id": "5", "label": "状态"}]} value={section} onChange={setSection}/><div className="grid grid-cols-3 gap-2 text-center text-sm"><button className="min-h-[48px]" onClick={()=>setSection("1")}><b className="block text-lg">{worktrees.length||(!orca.connected?"—":0)}</b>工作间</button><button className="min-h-[48px]" onClick={()=>setSection("2")}><b className="block text-lg">{withDiff.length||(!orca.connected?"—":0)}</b>有差异任务</button><button className="min-h-[48px]" onClick={()=>setSection("4")}><b className="block text-lg">{previews.length}</b>预览</button></div>
        <ApprovedOrcaDetail active={section==="0"}
          title="编排派活"
          badge={orca.connected ? "已连接" : "未连接"}
          summary={
            orca.connected
              ? `${orca.runCount >= 0 ? `${orca.runCount} 个 Run，` : ""}${orca.tasks.length} 件活${openGates > 0 ? `，${openGates} 件等你定` : "，没有等你定的"}。`
              : "Orca 的编排记录还读不到，派活状态暂时看不到。"
          }
        >
          <div className="space-y-1.5">
            <DetailLine
              label="怎么派"
              value="一条线一个任务组，任务带先后依赖；做完回报结论和改动。"
            />
            <DetailLine
              label="决策门"
              value="产品决定、花钱、不可逆的事停下来等你拍板，选项就在聊天里点"
            />
            {orca.messageCount >= 0 && (
              <DetailLine
                label="Orca 里的往来记录"
                value={`${orca.messageCount} 条`}
              />
            )}
            {!orca.connected && orca.note && (
              <DetailLine label="现在" value={orca.note} />
            )}
          </div>
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="1"}
          title="单独的工作间（worktree）"
          badge={worktrees.length > 0 ? `${worktrees.length} 个` : "暂无"}
          summary={
            worktrees.length > 0
              ? `现在有 ${worktrees.length} 个工作间${worktrees.some((w) => w.branch) ? `（${worktrees.map((w) => w.branch).filter(Boolean).join("、")}）` : ""}，每件活在自己的工作间里改。`
              : "暂时没有工作间记录。"
          }
        >
          <div className="space-y-1.5">
            {worktrees.slice(0, worktreeList.limit).map((w) => (
              <DetailLine
                key={`${w.repo}-${w.pathLabel}`}
                label={w.branch || "没分支名"}
                value={`${w.pathLabel}，${
                  w.dirty < 0
                    ? "改动数读不到"
                    : w.dirty === 0
                      ? "没有没提交的改动"
                      : `${w.dirty} 个文件改了还没提交`
                }`}
              />
            ))}
            <ListMoreFooter label="工作间" total={worktrees.length} list={worktreeList} />
            <DetailLine
              label="规矩"
              value="每件活一个工作间加一条分支，不许多路改同一个目录；活完就删工作间和已合并的分支"
            />
          </div>
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="2"}
          title="改动审查和批注（diff）"
          badge={withDiff.length > 0 ? "能看能批" : "现在没改动可看"}
          summary={
            withDiff.length > 0
              ? `${withDiff.length} 件活有改动（${withDiff.flatMap((t) => t.filesModified).slice(0, 3).join("、") || "见卡片"}），点开上面的 Orca 卡片看 diff。`
              : "现在没有没提交的改动可看；有改动时会在 Orca 卡片里出现。"
          }
        >
          <div className="space-y-1.5">
            <DetailLine
              label="怎么批"
              value="批注经总指挥转给干活的人，处理完回复回到聊天里"
            />
            {diffFileTasks.slice(0, diffFileList.limit).map((t) => (
                <DetailLine
                  key={t.id}
                  label={t.title || "Orca 里的活"}
                  value={`改过 ${t.filesModified.join("、")}`}
                />
              ))}
          </div>
          <ListMoreFooter label="改过文件的活" total={diffFileTasks.length} list={diffFileList} />
          <div className="grp-divide">{withDiff.slice(0, diffBtnList.limit).map(t=><button key={t.id} className="min-h-[48px] w-full text-left text-[var(--accent)]" onClick={()=>setDiffId(t.id)}>{t.title||t.id} · 查看差异 ›</button>)}</div>
          <ListMoreFooter label="有差异的活" total={withDiff.length} list={diffBtnList} /><BottomSheet open={!!diffId} title="文件差异" onClose={()=>setDiffId("")}><pre className="whitespace-pre-wrap break-all text-xs leading-5">{withDiff.find(t=>t.id===diffId)?.diffText||"无差异记录"}</pre></BottomSheet>
          <button
            type="button"
            aria-label="给 Orca 的改动写批注"
            onClick={() =>
              onCompose(
                `【Orca 改动批注${orca.tasks[0] ? ` · ${orca.tasks[0].title}` : ""}】我的意见：`,
              )
            }
            className="mt-3 flex min-h-[48px] w-full items-center justify-center rounded-2xl ring-1 ring-[var(--accent)] px-4 py-3 text-[15px] font-semibold text-[var(--accent)]"
          >
            写批注给总指挥转派
          </button>
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="3"}
          title="终端"
          badge={orca.terminalCount >= 0 ? `${orca.terminalCount} 条记录` : "暂无记录"}
          summary={
            orca.terminalCount >= 0
              ? `Orca 里有 ${orca.terminalCount} 条终端记录。服务版没有实时画面，干活的人说什么看聊天回报。`
              : "暂时没有终端记录；服务版没有实时画面，干活的人说什么看聊天回报。"
          }
        >
          <DetailLine
            label="为什么"
            value="这台机器上装的是 Orca 服务版，没有图形窗格；干活的人在说什么，看聊天里的消息和回报。视觉验收走截图。"
          />
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="4"}
          title="预览"
          badge={previews.length > 0 ? `${previews.length} 个能看` : "暂无预览"}
          summary={
            previews.length > 0
              ? `${previews.length} 件任务带预览地址，点开任务就能看。`
              : "暂无预览。"
          }
        >
          {previews.length > 0 ? (
            <div className="space-y-2">
              {previews.slice(0, previewList.limit).map((t) => (
                <a
                  key={t.id}
                  href={t.previewUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="flex min-h-[48px] items-center rounded-2xl bg-[var(--surface-alt)] px-3.5 py-2.5 text-[15px] font-medium text-[var(--text)]"
                >
                  {plainTaskTitle(t)} 的预览
                </a>
              ))}
              <ListMoreFooter label="预览" total={previews.length} list={previewList} />
            </div>
          ) : (
            <DetailLine
              label="以后"
              value="有预览地址的任务会出现在这里"
            />
          )}
        </ApprovedOrcaDetail>
        <ApprovedOrcaDetail active={section==="5"}
          title="状态出口"
          badge={orca.connected ? "已连接" : "未连接"}
          summary={`${serverText}。`}
        >
          <div className="space-y-1.5">
            <DetailLine
              label="数据从哪来"
              value={
                orca.connected
                  ? `直接读 Orca 自己的编排记录${orca.readAt ? `，这次读于 ${clockText(orca.readAt)}` : ""}；不靠谁自述在跑`
                  : "Orca 记录还读不到，分支和改动暂时看不到"
              }
            />
            <DetailLine
              label="版本和规矩"
              value="制度钉 v1.4.309 服务版，只绑本机、不开公网、限堆 256MB；启动约 45 秒，适合批量派活"
            />
            <DetailLine
              label="卡住怎么算"
              value="10 分钟内有活动才算在干；10–30 分钟标可能卡住；超 30 分钟是已停/旧记录，不算在干"
            />
          </div>
        </ApprovedOrcaDetail>
      </div>
    </section>
  );
}

export function GitSection({ snap }: { snap: Snapshot }) {
  const [gitTab,setGitTab]=useState("branch"); const repos = snap.git.repos;
  const gitRepos = repos.filter((r) => r.isRepo);
  const nonRepos = repos.filter((r) => r.exists && !r.isRepo);
  const unmerged = gitRepos.flatMap((r) =>
    r.unmerged.map((b) => ({ repo: r.name, branch: b })),
  );
  const worktreeBranches = new Set(
    gitRepos.flatMap((r) => r.worktrees.map((w) => w.branch)),
  );
  const cleanable = gitRepos.flatMap((r) =>
    r.branches
      .filter(
        (b) =>
          b !== r.branch &&
          !r.unmerged.includes(b) &&
          !worktreeBranches.has(b),
      )
      .map((b) => ({ repo: r.name, branch: b })),
  );
  const dirtyWorktrees = gitRepos.flatMap((r) =>
    r.worktrees
      .filter((w) => w.dirty > 0)
      .map((w) => ({ repo: r.name, ...w })),
  );
  return (
    <section
      aria-label="Git 标准"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">Git 标准</h2>
      <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
        分支、工作间、合并、回滚、清理，状态都是刚从 git
        本身读的{snap.git.readAt ? `（${clockText(snap.git.readAt)}）` : ""}。
      </p>
      <ApprovedTabs label="Git 状态分类" value={gitTab} onChange={setGitTab} items={[{id:"branch",label:"分支"},{id:"work",label:"工作间"},{id:"maint",label:"维护"}]}/>
      {gitTab==="branch"&&<div className="space-y-3">{gitRepos.map(r=><div key={r.key} style={{borderBottom:"1px solid var(--border)",padding:"10px 0"}}><b>{r.name}</b><p className="wx3-meta">当前分支：{r.branch||"未记录"}</p>{r.branches.map(b=><div key={b} style={{display:"flex",alignItems:"center",gap:8,padding:"5px 0"}}><span style={{width:8,height:8,borderRadius:8,background:b===r.branch?"var(--accent)":"var(--dim)"}}/><span style={{flex:1,overflowWrap:"anywhere"}}>{b}</span><small>{b===r.branch?"当前":r.unmerged.includes(b)?"待合并":"未列入待合并"}</small></div>)}</div>)}          <div className="space-y-1.5">
            {repos.map((r) => (
              <DetailLine
                key={r.key}
                label={r.name}
                value={
                  !r.exists
                    ? "目录读不到"
                    : !r.isRepo
                      ? `还不是 git 仓（${r.pathLabel}）`
                      : `分支 ${r.branches.join("、") || "未记录"}；${gitShort(r)}${r.lastCommit ? `；最近提交 ${r.lastCommit}` : ""}`
                }
              />
            ))}
            <DetailLine
              label="起名规矩"
              value="任务分支 task/线路/序号-短名，合并目标 main 或 line/线路"
            />
          </div>
        </div>}
      {gitTab==="work"&&<div className="space-y-2"><p className="wx3-meta">未提交改动的工作间 {dirtyWorktrees.length} 个</p>          <div className="space-y-1.5">
            {gitRepos.flatMap((r) =>
              r.worktrees.map((w) => (
                <DetailLine
                  key={`${r.key}-${w.pathLabel}`}
                  label={`${r.name} · ${w.branch || "没分支名"}`}
                  value={`${w.pathLabel}，${
                    w.dirty < 0
                      ? "改动数读不到"
                      : w.dirty === 0
                        ? "干净"
                        : `${w.dirty} 个文件改了还没提交`
                  }`}
                />
              )),
            )}
            {nonRepos.length > 0 && (
              <DetailLine
                label="还没建仓的"
                value={`${nonRepos.map((r) => r.name).join("、")} 还不是 git 仓，用不了工作间隔离，按制度先用文件租约加备份`}
              />
            )}
          </div>
        </div>}
      {gitTab==="maint"&&<div className="space-y-3"><DetailLine label="待合并分支" value={unmerged.map(x=>`${x.repo}: ${x.branch}`).join("、")||"无"}/><DetailLine label="符合列表清理条件" value={cleanable.map(x=>`${x.repo}: ${x.branch}`).join("、")||"无"}/><h3>合并规则</h3>          <DetailLine
            label="规矩"
            value="先看 diff 审查，再合并赢的那条；冲突由总指挥裁决，保留你最新的决定；合并后跑构建再推站"
          />
        <h3>回滚规则</h3>          <div className="space-y-1.5">
            <DetailLine
              label="规矩"
              value="合并前留备份（打包或分支）；正式线、副本、测试站分清，副本只作参照不能直接改"
            />
            <DetailLine
              label="未连接"
              value="暂无备份记录"
            />
          </div>
        <h3>清理规则</h3>          <DetailLine
            label="规矩"
            value="活完即删工作间和已合并分支；没合并的分支登记保留原因，不乱删"
          />
        </div>}

    </section>
  );
}

export function InstitutionSection({ snap }: { snap: Snapshot }) {
  const text = snap.institution.text;
  const parts = text
    ? text.split(/^## /m).filter((p) => p.trim())
    : [];
  return (
    <section
      aria-label="工程制度"
      className="obs-item scroll-mt-3 rounded-[24px] bg-[var(--surface)] px-4 py-3"
    >
      <h2 className="text-base font-semibold text-[var(--text)]">工程制度</h2>
      <p className="mt-1 text-[15px] leading-6 text-[var(--dim)]">
        {text
          ? `工作规范${snap.institution.readAt ? `（${clockText(snap.institution.readAt)}）` : ""}。`
          : "暂无制度文件。"}
      </p>
      {parts.length > 0 && (
        <div className="mt-2">
          {parts.map((part, i) => {
            const nl = part.indexOf("\n");
            const heading =
              i === 0
                ? "开头和你的原话"
                : (nl > 0 ? part.slice(0, nl) : part).trim();
            const body = i === 0 ? part : nl > 0 ? part.slice(nl + 1) : "";
            return (
              <FoldRow
                key={`${heading}-${i}`}
                title={heading}
                page={body.length>240}
                summary={summaryOf(body, 90)}
              >
                <ExpandableText text={body.trim()} />
              </FoldRow>
            );
          })}
        </div>
      )}
    </section>
  );
}