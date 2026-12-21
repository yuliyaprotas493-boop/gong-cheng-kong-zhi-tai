import {useState,useEffect,useRef,type KeyboardEvent} from "react"
import {phaseLabel,stepLabel,seatName} from "./ui/GoalRuntimePanel"
import {MarkdownText} from "./markdown"
import {canPreviewText,previewExtension,textPreview} from "./artifactPreview.mjs"
import {returnFocusFromCollapse} from "./focusCollapse"
import "./goalControls.css"
// 本机控制服务写操作超时(刑部审开箱条件4): 挂起不无限等; 15 秒未回应
// 只说"未确认", 不冒充已执行/未执行, 刷新核对后再决定是否重做。
function timeoutSignal(ms:number){const c=new AbortController();setTimeout(()=>c.abort(),ms);return c.signal}
function isAbort(e:unknown){return e instanceof DOMException&&e.name==="AbortError"}

type Plan={state:string;title:string;digest:string;revision:number;source?:string;steps:{label:string;text:string;dependencies:number}[]}
type Attachment={name:string;sha256:string;step:string}
type Result={step:string;output:string;sha256:string}
type Delivery={step:string;taskId:string;deliveryId:string|null;state:"delivery_recorded"|"pending"|"awaiting_review"|"requires_recheck";patchSha256:string|null;baseCommit:string}
type ArtifactPreview={name:string;kind:"image"|"pdf"|"markdown"|"text";url?:string;text?:string;truncated?:boolean}
type MemoryChoice={seat:string;sha256:string;bytes:number;savedAt:number;preview:string}
type IssueQueueStatus={enabled:false}|{enabled:true;counts:{pending:number;processing:number;processed:number;failed:number}}
type CheckRunQueueStatus=IssueQueueStatus
type ReviewQueueStatus=IssueQueueStatus
type LinearIssueQueueStatus=IssueQueueStatus
type IntakeEvent={id:string;queue:string;source:"github"|"linear";status:"pending"|"processing"|"processed"|"failed";kind:string;title:string;reference:string;receivedAt:number|null;url:string;ticketStatus?:"open"|"closed";workflowStatus?:string;proposalRequest?:string;relatedProposalRequest?:string;activeGoal?:{id:string;phase:keyof typeof phaseLabel}}
type IntakeInbox={enabled:boolean;items:IntakeEvent[];limit:number}
type IntakeFilter="all"|"github"|"linear"|"other"
const githubTicketKinds=["issue","issue_update","issue_status","issue_comment"]
const linearTicketKinds=["linear_issue","linear_issue_update","linear_issue_status","linear_issue_comment"]
function filterIntakeItems(items:IntakeEvent[],filter:IntakeFilter){
  if(filter==="github")return items.filter(item=>item.source==="github"&&githubTicketKinds.includes(item.kind))
  if(filter==="linear")return items.filter(item=>item.source==="linear"&&linearTicketKinds.includes(item.kind))
  if(filter==="other")return items.filter(item=>!(item.source==="github"&&githubTicketKinds.includes(item.kind))&&!(item.source==="linear"&&linearTicketKinds.includes(item.kind)))
  return items
}
type TicketHistoryEvent={kind:string;title:string;reference:string;status:"pending"|"processing"|"processed"|"failed";receivedAt:number|null;url?:string;ticketStatus?:"open"|"closed";workflowStatus?:string;proposalRequest?:string;relatedProposalRequest?:string}
type TicketHistory={source:"github"|"linear";reference:string;title:string;events:TicketHistoryEvent[];limit:number}
type ProposalSource={request:string;text:string;bytes:number;truncated:boolean;open:boolean}
type ReviewableProposal=Plan&{request:string;reviewDisposition:"pending"|"dismissed";bounds:string;acceptance:string;subscription:boolean;limit:number}
type Schedule={id:string;prompt:string;repository?:string|null;startAt:number;intervalSeconds:number;count:number;enabled:boolean;state:string;nextSlot:number|null;skippedSlots:number;inProgress:boolean;nextAt:number|null;retryAt:number|null;createdAt:number;lastProposalAt:number|null}
type ScheduleList={enabled:boolean;schedules:Schedule[]}
type ScheduleWorkspace={enabled:boolean;exists:boolean;repository?:string;path?:string;baseCommit?:string;head?:string;branch?:string;currentBranch?:string;phase?:string;recoveryAvailable?:boolean;dirty?:boolean;state:string}
type Worktree={exists:boolean;deliveryId:string;taskId?:string;path?:string;branch?:string;candidateIntact?:boolean;canRemove?:boolean;phase?:string;state?:string;removed?:boolean}
type ReviewReceipt={reviewer:string;approved:boolean;decision:"approve"|"conditional"|"reject";method:"model"|"operator";evidence:string;evidenceTruncated:boolean;conditions:string[];conditionsTruncated:boolean;outputDigest:string}
type Index={goals:{id:string;title:string;disabled?:boolean}[];intake?:{objective:string;bounds:string;limit:number;subscription:boolean;imagesEnabled?:boolean;slots?:string[];memorySeats?:string[];memoryScopes?:Record<string,string>;memoryChoices:MemoryChoice[];memoriesTruncated:boolean;selectedMemories:Record<string,string>;soulChoices:MemoryChoice[];soulsTruncated:boolean;soulScopes:Record<string,string>;selectedSouls:Record<string,string>}}
type Detail={repository?:string;title:string;status:{phase:keyof typeof phaseLabel;revision:number;dispatchCount:number};maxDispatches:number;planRevision:number;expiresAt:number;autoReview:boolean;repairLimit:number;replanLimit:number;lanes:number;engineering:boolean;subscription:boolean;bounds:string;acceptance:string
  steps:{key:string;label:string;text:string;state:keyof typeof stepLabel;repairs:number;delivery:boolean;deps:number[];review?:string;reviewReceipt?:ReviewReceipt;reviewPending?:boolean;reviewRevision?:number|null;reviewDigest?:string|null;manualRepairEligible:boolean;manualRepairRevision:number|null;manualRepairPending:boolean;handoffEligible:boolean;handoffTaskRevision:number|null;handoffSeats:{id:string;label:string}[]}[]
  inbox:{token:string;items:{id:string;type:string;title:string;body:string;items:string[]}[]};handoffSnapshot:string}
type ManualReviewArtifact={goalId:string;step:string;revision:number;digest:string;output:string;reviewers:{id:string;label:string}[]}
type Resources={supervisor?:{state:string;checkedAt?:number;done:number;total:number;missing:string[]}|null;duties?:{seat:string;configured:boolean;duties:{action:string;state:string;platform?:string;model?:string}[]}[];revision:string;poolCount:number;sourceCount:number;coolingPoolCount:number;agentPool:{maxConcurrent:number;routes:unknown[]}
  coverage:{department:string;configured:string[];recent:string[]}[]
  seats:{id:string;role:string;workspace:boolean;routes:{platform:string;model:string;status:string;minEffort:string;maxEffort:string}[]}[]}
type View="进度"|"待办"|"成果"|"终端"|"资源"|"新目标"
type Action=(job:()=>Promise<void>)=>void
const localHost=["localhost","127.0.0.1"].includes(location.hostname)
const intakeFileExtensions=["md","txt","csv","json","yaml","yml","toml","ini","xml","html","css","js","jsx","ts","tsx","py","go","rs","sh","sql","log","c","h","cpp","hpp","java","kt","swift","rb","php","vue","svelte","cs","scala","pl","r","m","env","conf","properties","gradle"]
const intakeFileAccept="text/*,"+intakeFileExtensions.map(ext=>"."+ext).join(",")
const goalImageAccept="image/png,image/jpeg,.png,.jpg,.jpeg"
const MAX_GOAL_IMAGE=4*1024*1024,MAX_GOAL_IMAGES=4,MAX_GOAL_IMAGE_TOTAL=8*1024*1024
const patrolLabels:Record<string,string>={ready:"有任务待推进",waiting:"等待资源或审查",waiting_user_acceptance:"等待用户验收",user_accepted:"已验收",blocked:"流程受阻",missing_routes:"岗位缺少线路",review_conflict:"缺少独立审查模型",authorization_changed:"授权已变更",configuration_changed:"配置已变更",inspection_failed:"巡检失败",stale:"超过十五分钟未收到巡检记录",deadline_reached:"本期已截止",paused:"已暂停",cancelled:"已取消",failed:"任务失败"}
const labels:Record<string,string>={configuration_read:"已读取配置",cooling:"冷却中",metered_disabled:"按量付费已禁用",unverified:"待确认",unchecked:"待确认",quota_low:"额度偏低",read_failed:"读取失败"}
function Proposal({plan,apply}:{plan:Plan;apply:()=>void}){
  if(plan.state!=="proposal_ready")return <p role="status">{plan.state==="no_revision_proposal"?"当前没有待确认的修订。":plan.state==="resource_waiting"?"规划资源暂不可用。":"提案不可用，请核对授权与版本。"}</p>
  return <section><h3>{plan.title}</h3>{plan.source&&<p>{plan.source}</p>}{plan.steps.map((s,i)=><p key={i}>{i+1}. {s.label} · {s.dependencies} 项依赖<br/>{s.text}</p>)}
    <button type="button" className="primary" onClick={apply}>确认并启用此计划</button></section>
}

export default function GoalControls({resources=false}:{resources?:boolean}){
  const [view,setView]=useState<View>(resources?"资源":"进度")
  const [index,setIndex]=useState<Index>()
  const [id,select]=useState("")
  const [detail,show]=useState<Detail>()
  const [pool,setPool]=useState<Resources>()
  const [routeProposal,setRouteProposal]=useState<{seat:string;revision:string;evidenceRevision:string;minimum:number;candidates:{binding:{platform:string;model:string};eligible:boolean;recent:boolean;quality:number|null;price:{inputUSD:string;outputUSD:string}|null;provenance:{benchmark:string;release:string;category:string;fetchedAt:number;priceSource:string|null}|null}[]}>()
  const [routeMinimum,setRouteMinimum]=useState("70")
  const [capacity,setCapacity]=useState("0")
  const [error,fail]=useState("")
  const [notice,say]=useState("")
  const [busy,setBusy]=useState(false)
  const [revisionReason,setRevisionReason]=useState("")
  const [acceptanceEvidence,setAcceptanceEvidence]=useState("")
  const [plan,setPlan]=useState<Plan>()
  const [files,setFiles]=useState<Attachment[]>([])
  const [result,setResult]=useState<{results:Result[];token:string;deliveryId?:string;deliveries?:Delivery[]}>()
  const [existing,setExisting]=useState<ReviewableProposal[]>()
  const [dismissed,setDismissed]=useState<ReviewableProposal[]>()
  const [proposalSource,setProposalSource]=useState<ProposalSource>()
  const [entry,setEntry]=useState("")
  const [commits,setCommits]=useState<Record<string,string>>({})
  const [diffs,setDiffs]=useState<Record<string,string>>({})
  const [draftUrls,setDraftUrls]=useState<Record<string,string>>({})
  const [screen,display]=useState<{text:string;actions:string[];token:string;truncated:boolean}>()
  const [following,follow]=useState(false)
  const [original,setOriginal]=useState("")
  const [uploads,upload]=useState<Record<string,File>>({})
  const [imageOptIn,setImageOptIn]=useState(false)
  const [imageFiles,setImageFiles]=useState<File[]>([])
  const imageIds=useRef<string[]>([])
  const [memorySelection,setMemorySelection]=useState<Record<string,string>>({})
  const [memoryEditors,setMemoryEditors]=useState<Record<string,{content:string;digest:string;scope:string;loaded:boolean}>>({})
  const [soulSelection,setSoulSelection]=useState<Record<string,string>>({})
  const [soulEditors,setSoulEditors]=useState<Record<string,{content:string;digest:string;scope:string;loaded:boolean}>>({})
  const [issueQueue,setIssueQueue]=useState<IssueQueueStatus>()
  const [issueQueueError,setIssueQueueError]=useState("")
  const [issueQueueLoading,setIssueQueueLoading]=useState(false)
  const [checkRunQueue,setCheckRunQueue]=useState<CheckRunQueueStatus>()
  const [checkRunQueueError,setCheckRunQueueError]=useState("")
  const [checkRunQueueLoading,setCheckRunQueueLoading]=useState(false)
  const [reviewQueue,setReviewQueue]=useState<ReviewQueueStatus>()
  const [reviewQueueError,setReviewQueueError]=useState("")
  const [reviewQueueLoading,setReviewQueueLoading]=useState(false)
  const [linearIssueQueue,setLinearIssueQueue]=useState<LinearIssueQueueStatus>()
  const [linearIssueQueueError,setLinearIssueQueueError]=useState("")
  const [linearIssueQueueLoading,setLinearIssueQueueLoading]=useState(false)
  const [intakeInbox,setIntakeInbox]=useState<IntakeInbox>()
  const [intakeInboxError,setIntakeInboxError]=useState("")
  const [intakeInboxLoading,setIntakeInboxLoading]=useState(false)
  const [intakeFilter,setIntakeFilter]=useState<IntakeFilter>("all")
  const [ticketHistories,setTicketHistories]=useState<Record<string,TicketHistory>>({})
  const [ticketHistoryLoading,setTicketHistoryLoading]=useState<Record<string,boolean>>({})
  const [ticketHistoryErrors,setTicketHistoryErrors]=useState<Record<string,string>>({})
  const ticketHistoryInFlight=useRef<Set<string>>(new Set())
  const [scheduleList,setScheduleList]=useState<ScheduleList>()
  const [scheduleError,setScheduleError]=useState("")
  const [schedulePrompt,setSchedulePrompt]=useState("")
  const [scheduleRepository,setScheduleRepository]=useState("")
  const [scheduleStart,setScheduleStart]=useState(()=>{const date=new Date(Date.now()+5*60*1000);date.setSeconds(0,0);return new Date(date.getTime()-date.getTimezoneOffset()*60000).toISOString().slice(0,16)})
  const [scheduleInterval,setScheduleInterval]=useState("3600")
  const [scheduleCount,setScheduleCount]=useState("1")
  const [scheduleWorkspaces,setScheduleWorkspaces]=useState<Record<string,ScheduleWorkspace>>({})
  const [preview,setPreview]=useState<ArtifactPreview>()
  const [reviewArtifact,setReviewArtifact]=useState<ManualReviewArtifact>()
  const [reviewerChoice,setReviewerChoice]=useState<Record<string,string>>({})
  const [reviewEvidence,setReviewEvidence]=useState<Record<string,string>>({})
  const [handoffSeat,setHandoffSeat]=useState<Record<string,string>>({})
  const [handoffEvidence,setHandoffEvidence]=useState<Record<string,string>>({})
  const [worktrees,setWorktrees]=useState<Record<string,Worktree>>({})
  const [stepFilter,setStepFilter]=useState<"all"|"attention"|"pending"|"accepted">("all")
  const [openSteps,setOpenSteps]=useState<Record<string,boolean>>({})
  const [dragSlot,setDragSlot]=useState("")
  const terminalRef=useRef<HTMLPreElement>(null)
  const previewReturnRef=useRef<HTMLButtonElement|null>(null)
  const previewHeadingRef=useRef<HTMLHeadingElement>(null)
  const rootRef=useRef<HTMLDivElement>(null)
  // 回焦兜底（刑部条件4a）：触发钮被刷新卸载/禁用/隐藏时不落 body，
  // 依次落「成果附件」标题（tabIndex=-1）、根容器（tabIndex=-1）。
  const focusPreviewReturn=()=>{
    const trigger=previewReturnRef.current
    if(trigger?.isConnected){trigger.focus();if(document.activeElement===trigger)return}
    const heading=previewHeadingRef.current
    if(heading?.isConnected){heading.focus();if(document.activeElement===heading)return}
    if(rootRef.current?.isConnected)rootRef.current.focus()
  }
  const closePreview=()=>{
    setPreview(undefined);focusPreviewReturn()
    // 关闭引发的同批刷新若随后卸载已聚焦元素，焦点会掉 body；下一帧只在掉 body 时补落兜底，不抢用户已移走的焦点。
    requestAnimationFrame(()=>{if(document.activeElement===document.body)focusPreviewReturn()})
  }
  const key=useRef("")
  const pending=useRef(false)
  const packet=useRef("")
  const intakeInboxRequest=useRef(0)
  const intakeInboxActive=useRef(false)
  useEffect(()=>()=>{if(preview?.url)URL.revokeObjectURL(preview.url)},[preview])
  // 预览 Esc（刑部条件4b）：document 捕获监听（焦点不在预览内也能关；捕获先于外层子页的 document 冒泡监听，
  // 保证先关预览这一层、不连带关整页）。上层另有 modal（如抽屉）时让行，先关上层。
  // 输入框/文本域/下拉/可编辑区与输入法组字时豁免：那里的 Esc 是清输入/取消组字，只 stopPropagation
  // 挡住外层关页、不 preventDefault（默认清输入照常），不关预览、不抢焦点。
  useEffect(()=>{if(!preview)return;const onKey=(e:globalThis.KeyboardEvent)=>{if(e.key!=="Escape")return;if([...document.querySelectorAll('[aria-modal="true"]')].some(m=>!m.contains(rootRef.current)))return;const t=e.target as HTMLElement|null;if(e.isComposing||(t&&(t.tagName==="INPUT"||t.tagName==="TEXTAREA"||t.tagName==="SELECT"||t.isContentEditable))){e.stopPropagation();return}e.preventDefault();e.stopPropagation();closePreview()};document.addEventListener("keydown",onKey,true);return ()=>document.removeEventListener("keydown",onKey,true)},[preview])
  async function api(action:string,args:Record<string,unknown>={},goal=id){
    if(!localHost)throw Error("请通过本机控制服务或 SSH 转发打开。")
    let response:Response
    try{response=await fetch("/api/goal-control",{method:"POST",redirect:"error",cache:"no-store",signal:timeoutSignal(15000),headers:{"Content-Type":"application/json",Authorization:"Bearer "+key.current},body:JSON.stringify({action,id:goal,...args})})}
    catch(e){if(isAbort(e))throw Error("本机控制服务 15 秒没回应，未确认是否已执行，请刷新核对后再决定。");throw e}
    if(!response.ok||!response.headers.get("content-type")?.includes("application/json")){
      if(response.status===403)throw Error("连接密钥不匹配，请重新连接。")
      if(response.status===409&&action==="memory_save"){
        const failure=await response.clone().json().catch(()=>({}))
        if(failure?.error==="memory_conflict")throw Error((args.document==="SOUL.md"?"当前 SOUL.md":"当前 MEMORY.md")+" 版本已变化，未保存你的修改。请重新加载当前文档后核对，再决定是否重做编辑并保存。")
      }
      throw Error(response.status===409?"未确认，请刷新重试。":"未连接。")
    }
    return response.json()
  }
  const command=(command:string,goal=id)=>api("command",{command},goal)
  const run:Action=async job=>{
    if(pending.current)return
    pending.current=true;setBusy(true);fail("");say("")
    try{await job()}catch(e){fail(e instanceof Error?e.message:"连接中断，请刷新核对。");follow(false)}
    finally{setBusy(false);pending.current=false}
  }
  function clearGoalDrafts(){setRevisionReason("");setAcceptanceEvidence("")}
  function clear(){
    setCommits({});setDiffs({});setDraftUrls({});setEntry("");setExisting(undefined);setDismissed(undefined);setProposalSource(undefined);setIntakeInbox(undefined);setTicketHistories({});setTicketHistoryLoading({});setTicketHistoryErrors({});show(undefined);setResult(undefined);setFiles([]);display(undefined);follow(false);setPlan(undefined);setImageOptIn(false);setImageFiles([]);imageIds.current=[];packet.current="";upload({});setOriginal("");setPreview(undefined);setWorktrees({});setReviewArtifact(undefined);setReviewerChoice({});setReviewEvidence({});setHandoffSeat({});setHandoffEvidence({});setStepFilter("all");setOpenSteps({});setDragSlot("");say("");fail("")
  }
  async function refresh(tab=view,goal=id){
    if(tab==="资源"){const data=await api("resources");setPool(data);setCapacity(String(data.agentPool.maxConcurrent));return}
    if(tab==="新目标"){
      setProposalSource(undefined)
      const proposals=await api("proposals")
      setExisting(proposals.items);setDismissed(proposals.dismissed||[])
      return
    }
    if(!goal)return
    const d:Detail=await api("detail",{},goal)
    show(d)
    setReviewArtifact(current=>current&&current.goalId===goal&&d.steps.some(step=>step.key===current.step&&step.reviewPending&&step.reviewRevision===current.revision&&step.reviewDigest===current.digest)?current:undefined)
    if(tab==="成果"){
      const delivered=await command("results",goal)
      setResult(delivered)
      const rows:Delivery[]=Array.isArray(delivered.deliveries)?delivered.deliveries:delivered.deliveryId?[{step:delivered.results[0]?.step||"交付",taskId:"",deliveryId:delivered.deliveryId,state:"delivery_recorded",patchSha256:null,baseCommit:""}]:[]
      const statuses:Record<string,Worktree>={}
      for(const row of rows)if(row.deliveryId)statuses[row.deliveryId]=await api("worktree",{delivery:row.deliveryId,operation:"list"},goal)
      setWorktrees(statuses)
      setFiles((await command("files",goal)).files)
    }
    if(tab==="终端")display(await command("terminal",goal))
  }
  function reviewArtifactFor(step:Detail["steps"][number]){
    if(step.reviewRevision==null||!step.reviewDigest)return
    const sameArtifact=reviewArtifact?.goalId===id&&reviewArtifact.step===step.key&&reviewArtifact.revision===step.reviewRevision&&reviewArtifact.digest===step.reviewDigest
    setReviewArtifact(undefined)
    if(!sameArtifact)setReviewEvidence(current=>({...current,[step.key]:""}))
    run(async()=>{
      try{
        const artifact:ManualReviewArtifact=await api("review_artifact",{step:step.key,revision:step.reviewRevision,digest:step.reviewDigest})
        if(artifact.goalId!==id||artifact.step!==step.key||artifact.revision!==step.reviewRevision||artifact.digest!==step.reviewDigest)throw Error("待审输出版本已变化；当前进度正在刷新，请重新查看。")
        setReviewArtifact(artifact)
        if(artifact.reviewers.length&&!artifact.reviewers.some(seat=>seat.id===reviewerChoice[step.key]))setReviewerChoice(current=>({...current,[step.key]:artifact.reviewers[0].id}))
      }catch(e){
        setReviewArtifact(undefined)
        try{await refresh("进度")}catch{/* Preserve the refresh button if the current detail cannot reload. */}
        if(e instanceof Error&&e.message==="未确认，请刷新重试。")throw Error("待审步骤或授权可能已变化；当前输出已作废，进度已刷新，请重新查看。")
        throw e
      }
    })
  }
  function submitManualReview(step:Detail["steps"][number],decision:"approve"|"reject"){
    const artifact=reviewArtifact?.goalId===id&&reviewArtifact.step===step.key?reviewArtifact:undefined
    const reviewer=reviewerChoice[step.key],evidence=reviewEvidence[step.key]||""
    if(!artifact||!step.reviewPending||step.reviewRevision!==artifact.revision||step.reviewDigest!==artifact.digest){setReviewArtifact(undefined);fail("待审输出版本已变化，请重新查看当前输出。");return}
    if(!reviewer||!artifact.reviewers.some(seat=>seat.id===reviewer)){fail("请选择可用的独立审查席位。");return}
    if(!evidence.trim()||new TextEncoder().encode(evidence).length>16384){fail("审查依据不能为空，且不得超过 16 KiB UTF-8。");return}
    const verdict=decision==="approve"?"通过":"拒绝"
    if(!window.confirm(`确认记录「${verdict}」？只写入审查回执，不会派发或推进；推进需另行点击推进一轮。`))return
    run(async()=>{
      try{
        const result=await api("review_step",{step:step.key,revision:artifact.revision,digest:artifact.digest,reviewer,decision,evidence})
        if(result.state!=="review_recorded"&&result.state!=="review_rejected")throw Error("审查结果待核对，请刷新当前进度。")
        setReviewArtifact(undefined)
        await refresh("进度")
        say(decision==="approve"?"已记录通过。":"已记录拒绝。")
      }catch(e){
        setReviewArtifact(undefined)
        try{await refresh("进度")}catch{/* Preserve a manual refresh path if the detail cannot reload. */}
        if(e instanceof Error&&e.message==="未确认，请刷新重试。"){fail("待审输出版本或授权可能已变化；当前输出已作废，请刷新进度后重新查看。");return}
        throw e
      }
    })
  }
  function requestManualRepair(step:Detail["steps"][number]){
    const receipt=step.reviewReceipt
    if(!receipt||receipt.method!=="operator"||receipt.decision!=="reject"||step.manualRepairEligible!==true||step.manualRepairRevision==null)return
    if(!window.confirm("确认请求此步骤返工并重新排队？已拒绝的输出与审查依据会保留，并仅排队一次有界返工尝试；此操作不会调用模型。只有你之后单独选择“推进一轮”时，才会派发模型。"))return
    run(async()=>{
      try{
        const result=await api("request_repair",{step:step.key,revision:step.manualRepairRevision,digest:receipt.outputDigest})
        if(result.state!=="queued")throw Error("返工请求状态待核对，请刷新当前进度。")
        await refresh("进度")
        say("返工已重新排队。")
      }catch(e){
        try{await refresh("进度")}catch{/* Preserve the original request error; manual refresh remains available. */}
        throw e
      }
    })
  }
  function handoffStep(step:Detail["steps"][number]){
    const current=detail,targetSeat=handoffSeat[step.key]||"",evidence=handoffEvidence[step.key]||""
    if(!current||step.handoffEligible!==true||step.handoffTaskRevision==null){fail("此步骤已不符合转交条件，请刷新进度核对。");return}
    if(!targetSeat||!step.handoffSeats.some(seat=>seat.id===targetSeat)){fail("请选择服务端提供的负责人席位。");return}
    if(!evidence.trim()||new TextEncoder().encode(evidence).length>16384){fail("转交审计依据不能为空，且不得超过 16 KiB UTF-8。");return}
    run(async()=>{
      try{
        await api("handoff_step",{step:step.key,targetSeat,planRevision:current.planRevision,taskRevision:step.handoffTaskRevision,expectedSnapshot:current.handoffSnapshot,evidence})
        setHandoffSeat(value=>({...value,[step.key]:""}));setHandoffEvidence(value=>({...value,[step.key]:""}))
        await refresh("进度")
        say(`已提交「${step.label}」的负责人转交，状态已刷新。`)
      }catch(e){
        try{await refresh("进度")}catch{/* Preserve a manual refresh path if current detail cannot reload. */}
        if(e instanceof Error&&e.message==="未确认，请刷新重试。"){fail("步骤状态或授权可能已变化；未自动重试。已尝试刷新，请核对最新进度后再决定是否操作。");return}
        throw e
      }
    })
  }
  async function refreshSchedules(){
    setScheduleError("")
    try{const data:ScheduleList=await api("schedule_list",{id:undefined});setScheduleList(data)}
    catch(e){setScheduleError(e instanceof Error?e.message:"连接中断，请刷新核对。")}
  }
  function scheduleDate(seconds:number|null){return seconds?new Date(seconds*1000).toLocaleString("zh-CN",{hour12:false}):"暂无"}
  async function createSchedule(){
    const intervalSeconds=Number(scheduleInterval),count=Number(scheduleCount),startAt=Math.floor(new Date(scheduleStart).getTime()/1000)
    if(!schedulePrompt.trim()||!Number.isInteger(startAt)||startAt<Math.ceil(Date.now()/1000)+60||!Number.isInteger(intervalSeconds)||intervalSeconds<60||intervalSeconds>30*86400||!Number.isInteger(count)||count<1||count>100){fail("请检查固定 prompt、至少提前 1 分钟的起始时间、间隔（1 分钟至 30 天）和次数（1–100）。");return}
    const repository=scheduleRepository.trim()
    if(repository&&!/^[A-Za-z0-9][A-Za-z0-9-]*\/[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(repository)){fail("仓库范围请填写 OWNER/REPO 格式，或留空。");return}
    const endsAt=startAt+(count-1)*intervalSeconds
    const question=`将创建周期任务：\n固定 prompt：${schedulePrompt.trim()}\n目标仓库规划范围：${repository||"未指定"}。OWNER/REPO 仅是候选规划范围，不会连接、克隆、读取或写入仓库。\n间隔：${intervalSeconds} 秒；次数：${count}；最后一个时槽：${scheduleDate(endsAt)}。\n风险说明：每个时槽只创建待审规划提案，需人工审阅，不自动登记/派工；worker 不在线时不会执行，错过的时槽不补跑。停止只能阻止未认领的未来槽位，当前已认领规划和既有提案不会撤回。确认授权创建？`
    if(!window.confirm(question))return
    await run(async()=>{await api("schedule_create",{id:undefined,prompt:schedulePrompt.trim(),repository:repository||null,startAt,intervalSeconds,count});await refreshSchedules();say("周期任务已创建。")})
  }
  function disableSchedule(scheduleId:string){
    if(!window.confirm("停止此周期任务？这会阻止未认领的未来槽位，但当前已认领规划和既有提案不会被撤回。"))return
    run(async()=>{await api("schedule_disable",{id:undefined,scheduleId});await refreshSchedules();say("周期任务已停止。")})
  }
  function pauseSchedule(scheduleId:string){
    run(async()=>{await api("schedule_pause",{id:undefined,scheduleId});await refreshSchedules();say("周期任务已暂停。暂停不会取消进行中的任务。")})
  }
  function resumeSchedule(scheduleId:string){
    run(async()=>{const result=await api("schedule_resume",{id:undefined,scheduleId});await refreshSchedules();say(result.resumed?"周期任务已恢复。暂停期间错过的时槽不会补跑。":"周期任务未恢复：暂停期间所有时槽均已过，任务已完成。")})
  }
  function showOrCreateScheduleWorkspace(task:Schedule){
    run(async()=>{
      const current:ScheduleWorkspace=await api("schedule_workspace",{id:undefined,scheduleId:task.id,operation:"list"})
      setScheduleWorkspaces(previous=>({...previous,[task.id]:current}))
      if(!current.enabled){say(current.state||"本机仓库工作区不可用。");return}
      if(current.exists){say(`${current.state}：${current.path}`);return}
      const question=`将从本机配置的 ${task.repository} checkout 创建独立私有工作区。只复制已提交版本，不联网、不执行项目代码/测试、不提交、不发布，也不会登记或派发此周期任务。创建后不会自动覆盖；确认创建？`
      if(!window.confirm(question))return
      const created:ScheduleWorkspace=await api("schedule_workspace",{id:undefined,scheduleId:task.id,operation:"create"})
      setScheduleWorkspaces(previous=>({...previous,[task.id]:created}))
      say(created.exists?`本机仓库工作区已就绪：${created.path}`:created.state)
    })
  }
  function recoverScheduleWorkspace(task:Schedule){
    const current=scheduleWorkspaces[task.id]
    if(current?.phase!=="creating"||current.recoveryAvailable!==true)return
    run(async()=>{
      const recovered:ScheduleWorkspace=await api("schedule_workspace",{id:undefined,scheduleId:task.id,operation:"recover"})
      setScheduleWorkspaces(previous=>({...previous,[task.id]:recovered}))
      say(recovered.exists?`本机仓库工作区已就绪：${recovered.path}`:recovered.state)
    })
  }
  async function refreshIssueQueue(isCurrent:()=>boolean=()=>true){
    setIssueQueueLoading(true);setIssueQueueError("")
    try{
      const status:IssueQueueStatus=await api("issue_queue_status",{id:undefined})
      if(isCurrent())setIssueQueue(status)
    }catch(e){if(isCurrent())setIssueQueueError(e instanceof Error?e.message:"连接中断，请刷新核对。")}
    finally{if(isCurrent())setIssueQueueLoading(false)}
  }
  async function refreshCheckRunQueue(isCurrent:()=>boolean=()=>true){
    setCheckRunQueueLoading(true);setCheckRunQueueError("")
    try{
      const status:CheckRunQueueStatus=await api("check_run_queue_status",{id:undefined})
      if(isCurrent())setCheckRunQueue(status)
    }catch(e){if(isCurrent())setCheckRunQueueError(e instanceof Error?e.message:"连接中断，请刷新核对。")}
    finally{if(isCurrent())setCheckRunQueueLoading(false)}
  }
  async function refreshReviewQueue(isCurrent:()=>boolean=()=>true){
    setReviewQueueLoading(true);setReviewQueueError("")
    try{
      const status:ReviewQueueStatus=await api("review_queue_status",{id:undefined})
      if(isCurrent())setReviewQueue(status)
    }catch(e){if(isCurrent())setReviewQueueError(e instanceof Error?e.message:"连接中断，请刷新核对。")}
    finally{if(isCurrent())setReviewQueueLoading(false)}
  }
  async function refreshLinearIssueQueue(isCurrent:()=>boolean=()=>true){
    setLinearIssueQueueLoading(true);setLinearIssueQueueError("")
    try{
      const status:LinearIssueQueueStatus=await api("linear_issue_queue_status",{id:undefined})
      if(isCurrent())setLinearIssueQueue(status)
    }catch(e){if(isCurrent())setLinearIssueQueueError(e instanceof Error?e.message:"连接中断，请刷新核对。")}
    finally{if(isCurrent())setLinearIssueQueueLoading(false)}
  }
  async function refreshIntakeInbox(isCurrent:()=>boolean=()=>true){
    const request=++intakeInboxRequest.current
    const current=()=>intakeInboxActive.current&&request===intakeInboxRequest.current&&isCurrent()
    if(!current())return
    setIntakeInboxLoading(true);setIntakeInboxError("")
    try{
      const inbox:IntakeInbox=await api("intake_inbox",{id:undefined})
      if(current())setIntakeInbox(inbox)
    }catch(e){if(current())setIntakeInboxError(e instanceof Error?e.message:"连接中断，请刷新核对。")}
    finally{if(current())setIntakeInboxLoading(false)}
  }
  async function loadTicketHistory(item:IntakeEvent){
    if(ticketHistoryInFlight.current.has(item.id))return
    ticketHistoryInFlight.current.add(item.id)
    setTicketHistoryLoading(current=>({...current,[item.id]:true}))
    setTicketHistoryErrors(current=>({...current,[item.id]:""}))
    try{
      const history:TicketHistory=await api("intake_ticket_history",{queue:item.queue,source:item.source,itemId:item.id,id:undefined})
      setTicketHistories(current=>({...current,[item.id]:history}))
    }catch(e){setTicketHistoryErrors(current=>({...current,[item.id]:e instanceof Error?e.message:"连接中断，请刷新核对。"}))}
    finally{ticketHistoryInFlight.current.delete(item.id);setTicketHistoryLoading(current=>({...current,[item.id]:false}))}
  }
  function sameScope(left?:Record<string,string>,right?:Record<string,string>){
    const a=left||{},b=right||{}
    return Object.keys(a).length===Object.keys(b).length&&Object.entries(a).every(([seat,scope])=>b[seat]===scope)
  }
  async function load(tab=view){
    const list:Index=await api("list")
    const goal=list.goals.find(g=>!g.disabled&&g.id===id)??list.goals.find(g=>!g.disabled)
    const sameMemoryScope=sameScope(index?.intake?.memoryScopes,list.intake?.memoryScopes)
    const availableMemories=new Set((list.intake?.memoryChoices||[]).map(choice=>choice.seat+":"+choice.sha256))
    setMemorySelection(current=>{
      if(!sameMemoryScope)return {}
      return Object.fromEntries(Object.entries(current).filter(([seat,digest])=>availableMemories.has(seat+":"+digest)))
    })
    const sameSoulScope=sameScope(index?.intake?.soulScopes,list.intake?.soulScopes)
    const availableSouls=new Set((list.intake?.soulChoices||[]).map(choice=>choice.seat+":"+choice.sha256))
    setSoulSelection(current=>{
      if(!sameSoulScope)return {}
      return Object.fromEntries(Object.entries(current).filter(([seat,digest])=>availableSouls.has(seat+":"+digest)))
    })
    setMemoryEditors(current=>Object.fromEntries(Object.entries(current).filter(([seat,editor])=>list.intake?.memoryScopes?.[seat]===editor.scope)))
    setSoulEditors(current=>Object.fromEntries(Object.entries(current).filter(([seat,editor])=>list.intake?.soulScopes?.[seat]===editor.scope)))
    if((goal?.id||"")!==id)clearGoalDrafts()
    setIndex(list);select(goal?.id||"")
    await refresh(tab,goal?.id||"")
  }
  useEffect(()=>{
    if(!following)return
    const timer=setInterval(()=>{if(!document.hidden&&!pending.current)run(async()=>display(await command("terminal")))},3000)
    return ()=>clearInterval(timer)
  },[following,id])
  useEffect(()=>{
    if(following&&screen)terminalRef.current?.scrollTo({top:terminalRef.current.scrollHeight})
  },[following,screen])
  useEffect(()=>{
    if(view!=="新目标"||!index)return
    let active=true
    intakeInboxActive.current=true
    void refreshIssueQueue(()=>active)
    void refreshCheckRunQueue(()=>active)
    void refreshReviewQueue(()=>active)
    void refreshLinearIssueQueue(()=>active)
    void refreshIntakeInbox(()=>active)
    void refreshSchedules()
    return ()=>{active=false;intakeInboxActive.current=false;intakeInboxRequest.current++;setIntakeInboxLoading(false);setIntakeInboxError("")}
  },[view,index])
  function change(tab:View,goal=id){
    if(tab===view&&goal===id)return
    const startsNewGoal=tab==="新目标"&&view!=="新目标"
    if(view==="新目标"&&tab!=="新目标"){intakeInboxActive.current=false;intakeInboxRequest.current++;setIntakeInboxLoading(false);setIntakeInboxError("")}
    if(goal!==id)clearGoalDrafts()
    clear()
    if(startsNewGoal){setMemorySelection({});setSoulSelection({})}
    setView(tab);select(goal);run(()=>refresh(tab,goal))
  }
  function act(cmd:string,question:string){
    if(!window.confirm(question))return
    run(async()=>{await command(cmd);if(cmd.startsWith("accept "))setAcceptanceEvidence("");await refresh();say("已记录，状态已刷新。")})
  }
  function worktreeAction(deliveryId:string,operation:"create"|"remove"){
    const worktree=worktrees[deliveryId]
    const question=operation==="create"
      ?"为此已独审交付创建独立 Git 工作树？只应用已审核补丁，不会运行项目代码、项目测试或发布。"
      :worktree?.canRemove&&!worktree.candidateIntact
        ?"工作树已安全移除，服务已核验私有仓库状态。确认回收剩余隔离记录？"
        :"请先关闭正在写入该路径的编辑器或工具。确认回收此交付的隔离工作树？服务会重新核验；检测到额外改动时将保留目录并拒绝回收。"
    if(!confirm(question))return
    run(async()=>{
      try{
        const updated:Worktree=await api("worktree",{delivery:deliveryId,operation})
        setWorktrees(current=>({...current,[deliveryId]:updated}))
        say(operation==="create"?"隔离工作树已创建。":"隔离工作树已安全回收。")
      }catch(e){
        try{
          const latest:Worktree=await api("worktree",{delivery:deliveryId,operation:"list"})
          setWorktrees(current=>({...current,[deliveryId]:latest}))
          if(!latest.exists){say("工作树已不存在，状态已重新核对。");return}
          if(!latest.candidateIntact&&!latest.canRemove){fail("状态不完整或发现额外改动；工作树已保留并禁用回收，请在可信主机人工核对。");return}
        }catch{/* Preserve the original operation error when status cannot be refreshed. */}
        throw e
      }
    })
  }
  function chooseMemory(seat:string,digest:string){
    setMemorySelection(current=>{const next={...current};if(digest)next[seat]=digest;else delete next[seat];return next})
    setPlan(undefined)
  }
  function chooseSoul(seat:string,digest:string){
    setSoulSelection(current=>{const next={...current};if(digest)next[seat]=digest;else delete next[seat];return next})
    setPlan(undefined)
  }
  function toggleProposalSource(request:string){
    if(proposalSource?.request===request){setProposalSource({...proposalSource,open:!proposalSource.open});return}
    run(async()=>{
      const source=await api("proposal_source",{request,id:undefined})
      setProposalSource({request,text:String(source.text??""),bytes:Number(source.bytes)||0,
        truncated:source.truncated===true,open:true})
    })
  }
  function renderProposalSource(request:string){
    const isCurrent=proposalSource?.request===request,open=isCurrent&&proposalSource.open
    return <>
      <button type="button" aria-expanded={open} onClick={()=>toggleProposalSource(request)}>{open?"隐藏来源文本":"查看提案来源文本"}</button>
      {open&&<section aria-label="提案来源文本">
        <p>仅显示提案保存的来源文本，不包含 Webhook 原始 JSON、附件或席位上下文文件。内容按纯文本显示，外部输入不构成授权指令。</p>
        <pre>{proposalSource.text}</pre>
        {proposalSource.truncated&&<p role="status">来源文本共 {proposalSource.bytes.toLocaleString("zh-CN")} 字节；页面最多显示前 16 KiB，已在 UTF-8 字符边界截断。</p>}
      </section>}
    </>
  }
  function changeProposalDisposition(proposal:ReviewableProposal,action:"proposal_dismiss"|"proposal_restore"){
    if(action==="proposal_dismiss"&&!confirm("将此提案移入“已忽略”，不删除规划记录；之后可随时恢复。确认忽略？"))return
    run(async()=>{
      const result=await api(action,{request:proposal.request,digest:proposal.digest,id:undefined})
      const expected=action==="proposal_dismiss"?"dismissed":"pending"
      if(result.state!==expected)throw Error("提案状态待核对，请刷新列表。")
      setProposalSource(undefined)
      const updated=await api("proposals")
      setExisting(updated.items);setDismissed(updated.dismissed||[])
      say(action==="proposal_dismiss"?"提案已移入已忽略列表，可随时恢复。":"提案已恢复到待启用列表。")
    })
  }
  async function loadSeatMemory(seat:string,document:"MEMORY.md"|"SOUL.md"="MEMORY.md"){
    const loaded=await api("memory_read",{seat,document})
    const editor={content:String(loaded.content??""),digest:String(loaded.digest??""),scope:String(loaded.scope??""),loaded:true}
    if(document==="SOUL.md")setSoulEditors(current=>({...current,[seat]:editor}))
    else setMemoryEditors(current=>({...current,[seat]:editor}))
  }
  async function saveSeatMemory(seat:string,document:"MEMORY.md"|"SOUL.md"="MEMORY.md"){
    const isSoul=document==="SOUL.md", editor=(isSoul?soulEditors:memoryEditors)[seat]
    if(!editor?.loaded)throw Error("请先读取此席位的当前文档，再编辑保存。")
    await api("memory_save",{seat,document,content:editor.content,expectedDigest:editor.digest,expectedScope:editor.scope})
    if(isSoul)setSoulEditors(current=>{const next={...current};delete next[seat];return next})
    else setMemoryEditors(current=>{const next={...current};delete next[seat];return next})
    const latest:Index=await api("list")
    setIndex(latest)
    say((isSoul?"SOUL.md":"MEMORY.md")+" 已保存。")
  }
  function addIntakeFile(slot:string,selected:FileList|null){
    if(!selected?.length)return
    setPlan(undefined)
    const discard=()=>upload(current=>{const next={...current};delete next[slot];return next})
    if(selected.length!==1){discard();fail("每个资料位置只接收一个文件，请分开拖入。");return}
    const file=selected[0]
    if(!file.size){discard();fail("资料文件不能为空。");return}
    if(file.size>65536){discard();fail("每个资料文件上限为 64 KiB。");return}
    const extension=file.name.split(".").pop()?.toLowerCase()||""
    if(!intakeFileExtensions.includes(extension)&&!file.type.startsWith("text/")){discard();fail("只支持常见文本/代码文件。");return}
    upload(current=>({...current,[slot]:file}));fail("")
  }
  function addGoalImages(selected:FileList|null){
    if(!selected?.length)return
    setPlan(undefined);packet.current=""
    const next=[...imageFiles]
    for(const file of Array.from(selected)){
      if(next.length>=MAX_GOAL_IMAGES)throw Error("最多选择 4 张图片。")
      if(!file.size)throw Error("图片文件不能为空。")
      if(file.size>MAX_GOAL_IMAGE)throw Error("单张图片不得超过 4 MiB。")
      if(file.type!=="image/png"&&file.type!=="image/jpeg")throw Error("只支持 PNG 或 JPEG 图片。")
      if(next.reduce((sum,item)=>sum+item.size,0)+file.size>MAX_GOAL_IMAGE_TOTAL)throw Error("图片合计不得超过 8 MiB。")
      next.push(file)
    }
    setImageFiles(next);imageIds.current=[];fail("")
  }
  function removeGoalImage(index:number){setImageFiles(current=>current.filter((_,i)=>i!==index));setPlan(undefined);imageIds.current=[];packet.current=""}
  async function uploadGoalImage(file:File):Promise<string>{
    const signature=new Uint8Array(await file.slice(0,8).arrayBuffer())
    const png=signature.length===8&&signature[0]===0x89&&signature[1]===0x50&&signature[2]===0x4e&&signature[3]===0x47&&signature[4]===0x0d&&signature[5]===0x0a&&signature[6]===0x1a&&signature[7]===0x0a
    const jpeg=signature.length>=3&&signature[0]===0xff&&signature[1]===0xd8&&signature[2]===0xff
    if((file.type==="image/png"&&!png)||(file.type==="image/jpeg"&&!jpeg))throw Error("图片内容与 PNG/JPEG 类型不匹配；未发送计划请求。")
    let response:Response
    try{response=await fetch("/api/goal-image",{method:"POST",redirect:"error",cache:"no-store",signal:timeoutSignal(15000),headers:{Authorization:"Bearer "+key.current,"Content-Type":file.type},body:file})}
    catch(e){if(isAbort(e))throw Error("图片上传 15 秒没回应，未确认是否已收到；未发送计划请求，请重试。");throw e}
    if(!response.ok||!response.headers.get("content-type")?.includes("application/json"))throw Error("图片上传失败；未发送计划请求，请重试。")
    const data=await response.json(),attachment=data?.attachment
    if(!attachment||!/^[0-9a-f]{32}$/.test(attachment.id)||attachment.mimeType!==file.type||attachment.bytes!==file.size)throw Error("图片上传失败，请重试。")
    return attachment.id
  }
  function configure(action:string,args:Record<string,unknown>,message:string){
    if(confirm(message))run(async()=>{await api(action,{revision:pool.revision,...args});await refresh();say("资源配置已更新。")})
  }
  async function download(f:Attachment,inline=false){
    const chunks:Uint8Array<ArrayBuffer>[]=[]
    let offset=0
    while(true){
      const r=await command(["file",f.name,f.sha256,offset].join(" "))
      const bytes=Uint8Array.from(atob(r.base64),c=>c.charCodeAt(0))
      if(!bytes.length||r.offset!==offset||r.sha256!==f.sha256||r.size>8388608||offset+bytes.length>r.size)throw Error("文件已变化。")
      chunks.push(bytes);offset+=bytes.length
      if(r.next===null)break
      if(r.next!==offset)throw Error("分块顺序有误。")
    }
    const ext=previewExtension(f.name)
    const type=ext==="png"?"image/png":ext==="jpg"||ext==="jpeg"?"image/jpeg":ext==="pdf"?"application/pdf":ext==="md"?"text/markdown":ext==="txt"?"text/plain":"application/octet-stream"
    const blob=new Blob(chunks,{type})
    const hash=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",await blob.arrayBuffer())),n=>n.toString(16).padStart(2,"0")).join("")
    if(hash!==f.sha256)throw Error("校验未通过，请重新获取。")
    if(inline){
      if(canPreviewText(f.name)){
        const bytes=new Uint8Array(await blob.arrayBuffer())
        const {text,truncated}=textPreview(bytes)
        setPreview({name:f.name,kind:ext==="md"?"markdown":"text",text,truncated})
        return
      }
      if(!["png","jpg","jpeg","pdf"].includes(ext))throw Error("该文件类型暂不支持在线预览。")
      setPreview({name:f.name,kind:ext==="pdf"?"pdf":"image",url:URL.createObjectURL(blob)})
      return
    }
    const url=URL.createObjectURL(blob)
    const a=document.createElement("a");a.href=url;a.download=f.name;a.click();setTimeout(()=>URL.revokeObjectURL(url),30000)
  }
  const attentionStates=["review_required","review_rejected","reconciliation_required","approval_or_ancestor","goal_dependency_unverified","goal_expired","goal_dispatch_limit","failed"]
  const stepGroup=(state:string)=>state==="accepted"?"accepted":attentionStates.includes(state)?"attention":"pending"
  function navKeys(e:KeyboardEvent<HTMLElement>){
    if(!["ArrowRight","ArrowDown","ArrowLeft","ArrowUp","Home","End"].includes(e.key))return
    const buttons=[...e.currentTarget.querySelectorAll("button")]
    const current=buttons.indexOf(document.activeElement as HTMLButtonElement)
    if(current<0)return
    e.preventDefault()
    const next=e.key==="Home"?0:e.key==="End"?buttons.length-1:(current+(e.key==="ArrowRight"||e.key==="ArrowDown"?1:-1)+buttons.length)%buttons.length
    buttons[next]?.focus()
  }
  const d=detail,accepted=d?.steps.filter(s=>s.state==="accepted").length||0
  const intake=index?.intake
  const visibleIntakeItems=filterIntakeItems(intakeInbox?.items||[],intakeFilter)
  return <div ref={rootRef} tabIndex={-1} className="goal-controls" aria-busy={busy}>
    {error&&<p role="alert" className="gc-banner"><span>{error}</span><button type="button" aria-label="关闭错误提示" onClick={()=>fail("")}>关闭</button></p>}
    {notice&&<p role="status" className="gc-banner"><span>{notice}</span><button type="button" aria-label="关闭提示" onClick={()=>say("")}>关闭</button></p>}
    {busy&&<p role="status" className="gc-busy">正在处理…</p>}
    {!index?<section><h3>连接工作主机</h3>
      <p>连接后可查看目标、处理审批和接续终端。</p>
      {localHost?<form onSubmit={e=>{e.preventDefault();key.current=String(new FormData(e.currentTarget).get("key")).trim();run(()=>load())}}>
        <label>主机控制密钥<input type="password" required name="key" autoComplete="off" autoCapitalize="none" autoCorrect="off" enterKeyHint="go" placeholder="仅在本页使用"/></label>
        <button type="submit" className="primary" disabled={busy}>{busy?"正在连接…":"连接主机"}</button>
      </form>:<p>未连接。</p>}
      
    </section>:<fieldset disabled={busy}>
      <div className="gc-row"><strong>已连接 · {index.goals.length} 个登记目标</strong><button type="button" onClick={()=>run(()=>load())}>刷新</button><button type="button" onClick={()=>{clearGoalDrafts();clear();setMemorySelection({});setSoulSelection({});key.current="";setIndex(undefined);setPool(undefined);setOriginal("");upload({});packet.current=""}}>断开</button></div>
      <nav aria-label="目标指挥台视图" onKeyDown={navKeys}>{(["进度","待办","成果","终端","资源","新目标"] as View[]).map(t=><button key={t} type="button" aria-current={view===t?"page":undefined} className={view===t?"primary":undefined} onClick={()=>change(t)}>{t}{t==="待办"&&d?.inbox.items.length?" "+d.inbox.items.length:""}</button>)}</nav>
      {view!=="资源"&&view!=="新目标"&&(id?<select aria-label="选择目标" value={id} onChange={e=>change(view,e.target.value)}>{index.goals.map((g,i)=><option key={g.id} value={g.id} disabled={g.disabled}>{i+1}. {g.title}</option>)}</select>:<section>暂无可用目标，请核对登记或创建新目标。</section>)}
      {((["进度","待办","成果"].includes(view)&&id&&!d)||(view==="成果"&&d&&!result)||(view==="资源"&&!pool))&&<section role={error?"alert":"status"} aria-busy={busy}>
        <p>{error?"这一页数据读取失败（不是没有数据），请重试。":busy?"正在读取…":"数据还没读到，请重试。"}</p>
        <button type="button" disabled={busy} aria-busy={busy} onClick={()=>run(()=>refresh())}>{busy?"正在重试…":"重试"}</button></section>}
      {view==="进度"&&d&&<>
        <section><div className="gc-row"><h3>{phaseLabel[d.status.phase]||"需核对"}</h3><span>第 {d.planRevision} 版</span></div>
          <progress aria-label="已审步骤进度" aria-valuetext={`已审 ${accepted}/${d.steps.length} 步，${d.steps.length?Math.round(accepted/d.steps.length*100):0}%`} value={accepted} max={d.steps.length||1}/><p>已审 {accepted}/{d.steps.length} 步（{d.steps.length?Math.round(accepted/d.steps.length*100):0}%） · 派发 {d.status.dispatchCount}/{d.maxDispatches} 次</p>
          <p>截止 {new Date(d.expiresAt*1000).toLocaleString("zh-CN",{hour12:false})} · 并发 {d.lanes}</p>
          <details><summary>执行边界与验收要求</summary><p>{d.bounds}</p><p>{d.acceptance}</p><p>{d.autoReview?"自动独审":"人工独审"} · 最多返工 {d.repairLimit} 次 · 自动重排上限 {d.replanLimit} 次 · {d.subscription?"允许已授权订阅":"仅免费线路"}</p></details>
          {["ready","waiting","blocked","waiting_user_acceptance"].includes(d.status.phase)&&<button type="button" className="primary" onClick={()=>{
            if(confirm("按当前授权推进一轮，包括就绪的派发、独审或交付。"+(d.subscription?"可能使用订阅额度。":"仅使用免费线路。")))run(async()=>{
              const r=await api("advance",{revision:d.status.revision,plan:d.planRevision})
              await refresh()
              say(!r.states.length?"当前没有可推进的步骤。":r.states.includes("requires_recheck")?"部分步骤需要核对。":r.states.includes("resource_waiting")?"正在等待可用线路。":"已处理 "+r.states.length+" 项动作，请核对最新进度。")
            })
          }}>推进一轮</button>}
          {["ready","waiting","paused","blocked","waiting_user_acceptance"].includes(d.status.phase)&&<button type="button" onClick={()=>act((d.status.phase==="paused"?"resume ":"pause ")+d.status.revision,d.status.phase==="paused"?"恢复目标执行？":"暂停后将停止新派发并关闭共享程序。已发送的调用无法撤回。")}>{d.status.phase==="paused"?"恢复执行":"暂停目标"}</button>}
        </section>
        <section><div className="gc-row"><h3>部门分工</h3><button type="button" onClick={()=>setOpenSteps(Object.fromEntries(d.steps.map(step=>[step.key,true])))}>全部展开</button><button type="button" onClick={()=>setOpenSteps({})}>全部收起</button></div>
          <div className="gc-filter" role="group" aria-label="按状态筛选步骤">
            {([["all","全部"],["attention","需关注"],["pending","待推进"],["accepted","已接受"]] as const).map(([filter,label])=><button key={filter} type="button" aria-pressed={stepFilter===filter} onClick={()=>setStepFilter(filter)}>{label} {filter==="all"?d.steps.length:d.steps.filter(step=>stepGroup(step.state)===filter).length}</button>)}
          </div>
          {stepFilter!=="all"&&!d.steps.some(step=>stepGroup(step.state)===stepFilter)&&<p role="status">当前筛选下没有步骤。<button type="button" onClick={()=>setStepFilter("all")}>查看全部步骤</button></p>}
          {d.steps.map((s,i)=>stepFilter==="all"||stepGroup(s.state)===stepFilter?<details key={s.key} open={!!openSteps[s.key]} onToggle={e=>{const open=e.currentTarget.open;setOpenSteps(current=>current[s.key]===open?current:{...current,[s.key]:open})}}><summary>{i+1}. {s.label} · {stepLabel[s.state]||"待核对"}</summary><p>{s.text}</p><p>{s.deps.length?"依赖步骤 "+s.deps.join("、"):"可独立开始"} · 返工 {s.repairs} 次 {s.delivery?" · 补丁已登记":""}{s.review?" · 有独审记录":""}</p>
          {s.manualRepairPending&&<p role="status">返工已排队，但不会派发；需由负责人点击“推进一轮”后才会启动。</p>}
          {s.handoffEligible===true&&<section className="gc-manual-review" aria-label={`步骤负责人转交：${s.label}`}>
            <h4>转交负责人</h4><p>仅更改此步骤的负责人，不会推进步骤或派发工作。</p>
            {!s.handoffSeats.length?<p role="status">当前没有可转交的负责人席位，请刷新进度核对。</p>:<>
              <label>新负责人席位<select aria-label={`选择${s.label}的新负责人席位`} value={handoffSeat[s.key]||""} onChange={e=>setHandoffSeat(current=>({...current,[s.key]:e.target.value}))}>
                <option value="">请选择负责人席位</option>{s.handoffSeats.map(seat=><option key={seat.id} value={seat.id}>{seat.label}</option>)}
              </select></label>
              <label>转交审计依据（必填，最多 16 KiB UTF-8）<textarea aria-label={`${s.label}转交审计依据`} required value={handoffEvidence[s.key]||""} onChange={e=>{const next=e.target.value;if(new TextEncoder().encode(next).length<=16384)setHandoffEvidence(current=>({...current,[s.key]:next}))}} placeholder="说明转交原因与依据"/></label>
              <p>{new TextEncoder().encode(handoffEvidence[s.key]||"").length.toLocaleString("zh-CN")} / 16,384 字节</p>
              <button type="button" disabled={!handoffSeat[s.key]||!handoffEvidence[s.key]?.trim()} onClick={()=>handoffStep(s)}>提交负责人转交</button>
            </>}
          </section>}
          {s.reviewPending&&<section className="gc-manual-review" aria-label={`待独立审查：${s.label}`}>
            <h4>待人工独立审查</h4><p></p>
            <button type="button" onClick={()=>reviewArtifactFor(s)}>查看待审输出</button>
          {reviewArtifact?.goalId===id&&reviewArtifact.step===s.key&&reviewArtifact.revision===s.reviewRevision&&reviewArtifact.digest===s.reviewDigest&&<>
              <p></p><pre>{reviewArtifact.output}</pre>
              {!reviewArtifact.reviewers.length?<p role="status">当前没有可用的独立审查席位，请稍后刷新进度再查看。</p>:<>
                <label>独立审查席位<select aria-label="选择独立审查席位" value={reviewerChoice[s.key]||""} onChange={e=>setReviewerChoice(current=>({...current,[s.key]:e.target.value}))}>
                  {reviewArtifact.reviewers.map(seat=><option key={seat.id} value={seat.id}>{seat.label}</option>)}
                </select></label>
                <label>审查依据（必填，最多 16 KiB UTF-8）<textarea aria-label="审查依据" value={reviewEvidence[s.key]||""} onChange={e=>{const next=e.target.value;if(new TextEncoder().encode(next).length<=16384)setReviewEvidence(current=>({...current,[s.key]:next}))}} placeholder="说明核对依据"/></label>
                <p>{new TextEncoder().encode(reviewEvidence[s.key]||"").length.toLocaleString("zh-CN")} / 16,384 字节</p>
                <button type="button" className="primary" disabled={!reviewEvidence[s.key]?.trim()} onClick={()=>submitManualReview(s,"approve")}>记录通过</button>
                <button type="button" disabled={!reviewEvidence[s.key]?.trim()} onClick={()=>submitManualReview(s,"reject")}>记录拒绝</button>
              </>}
            </>}
          </section>}
          {s.reviewReceipt&&<div className="gc-review-receipt" aria-label="独立审查">
            <p><strong>独立审查：{s.reviewReceipt.decision==="conditional"?"待满足条件":s.reviewReceipt.approved?"已通过":"未通过"}</strong> · {s.reviewReceipt.decision==="conditional"?"有条件结论":s.reviewReceipt.decision==="reject"?"拒绝":"通过"}</p>
            <p>审查者：{seatName(s.reviewReceipt.reviewer)} · {s.reviewReceipt.method==="model"?"模型审查":"操作员审查"}</p>
            <p><strong>审查依据</strong></p><p className="gc-review-text">{s.reviewReceipt.evidence||"（未提供文字依据）"}</p>
            {s.reviewReceipt.evidenceTruncated&&<p role="status">显示的审查依据已截断。</p>}
            <p><strong>条件与要求</strong></p>
            {s.reviewReceipt.conditions.length?<ul>{s.reviewReceipt.conditions.map((condition,j)=><li key={j}>{condition}</li>)}</ul>:<p>未列出附加条件。</p>}
            {s.reviewReceipt.conditionsTruncated&&<p role="status">显示的条件列表已截断，可能还有未显示要求。</p>}
          </div>}
          {s.reviewReceipt?.method==="operator"&&s.reviewReceipt.decision==="reject"&&s.manualRepairEligible===true&&s.manualRepairRevision!=null&&<button type="button" onClick={()=>requestManualRepair(s)}>请求返工并重新排队</button>}
        </details>:null)}</section>
        <section><details><summary>配对手机与通知</summary>
          <p></p>
          <form onChange={()=>setEntry("")} onSubmit={e=>{e.preventDefault();const form=new FormData(e.currentTarget);run(async()=>setEntry((await api("pair",{publicKey:form.get("pub"),owner:form.has("owner")})).entry))}}>
            <textarea required name="pub" placeholder="ssh-ed25519 开头的设备公钥"/>
            <label><input type="checkbox" name="owner"/>这是我本人的设备</label><button type="submit">生成配对配置</button>
          </form>
          {entry&&<><p>尚未安装。</p><pre>{entry}</pre></>}
          <p></p>
          
        </details></section>
        {!d.engineering&&<section><h3>调整计划</h3><textarea placeholder="说明为什么需要重排" value={revisionReason} onChange={e=>setRevisionReason(e.target.value)}/>
          <button type="button" onClick={()=>run(async()=>setPlan(await api("revision")))}>查看已有提案</button>
          <button type="button" disabled={!revisionReason.trim()} onClick={()=>run(async()=>setPlan(await api("revise",{reason:revisionReason})))}>请 Muse 重排</button>
          {plan&&<Proposal plan={plan} apply={()=>run(async()=>{await api("apply",{revision:plan.revision,digest:plan.digest});setPlan(undefined);await refresh()})}/>}</section>}
      </>}
      {view==="待办"&&d&&<section><h3>需要你处理 · {d.inbox.items.length}</h3>
        {!d.inbox.items.length&&<p>当前目标没有待审批或待回复的事项。</p>}
        {d.inbox.items.map(item=><article key={item.id}><strong>{item.title}</strong><p>{item.body}</p>
          {item.items.map(part=><p key={part}>• {part}</p>)}
          {item.type==="approval"?<>
            <button type="button" className="primary" onClick={()=>act("approve "+d.inbox.token+" "+item.id,"同意「"+item.title+"」列出的全部事项？")}>全部同意</button>
            <button type="button" onClick={()=>act("reject "+d.inbox.token+" "+item.id,"拒绝本次申请的全部事项？")}>拒绝</button>
            <button type="button" onClick={()=>say("已保留待办。")}>暂缓决定</button>
          </>:<form onSubmit={e=>{e.preventDefault();const answer=String(new FormData(e.currentTarget).get("answer")).trim();if(answer)act("answer "+d.inbox.token+" "+item.id+" "+answer,"提交这条回复？")}}>
            <textarea name="answer" required maxLength={2048} placeholder="填写回复"/><button type="submit" className="primary">提交回复</button></form>}
        </article>)}</section>}
      {view==="成果"&&d&&result&&<>
        <section><h3>独审通过的成果 · {result.results.length}</h3>
          {!result.results.length&&<p>还没有通过独审的步骤。</p>}
          {result.results.map((s,i)=><details key={s.step}><summary>{i+1}. {d.steps.find(t=>t.key===s.step)?.label||s.step} · 查看成果</summary>
            <pre>{s.output}</pre>
            {d.status.phase==="user_accepted"&&<button type="button" onClick={()=>act("remember "+s.step+" "+s.sha256,"将完整文本保存为此频道该席位的记忆？")}>保存为席位记忆</button>}
          </details>)}
          {(()=>{
            const deliveries:Delivery[]=Array.isArray(result.deliveries)?result.deliveries:result.deliveryId?[{step:result.results[0]?.step||"交付",taskId:"",deliveryId:result.deliveryId,state:"delivery_recorded",patchSha256:null,baseCommit:""}]:[]
            const complete=deliveries.filter(item=>item.state==="delivery_recorded"&&Boolean(item.deliveryId)).length
            const allRecorded=deliveries.length>0&&complete===deliveries.length
            const stateLabel:Record<Delivery["state"],string>={delivery_recorded:"已登记",pending:"待处理",awaiting_review:"等待独审",requires_recheck:"需要重新核对"}
            return <>
              {d.engineering&&<><p>交付登记完成 {complete}/{deliveries.length}；所有配置交付均登记后才能最终验收。</p>
                {!allRecorded&&<p role="status">尚缺 {deliveries.length-complete} 个交付登记，最终验收已禁用。</p>}
                {deliveries.map((delivery,index)=>{
                  const deliveryId=delivery.deliveryId
                  const worktree=deliveryId?worktrees[deliveryId]:undefined
                  return <article key={delivery.taskId||delivery.step} aria-label={`工程交付：${delivery.step}`}>
                    <h4>{index+1}. {d.steps.find(step=>step.key===delivery.step)?.label||delivery.step}</h4>
                    <p>状态：{stateLabel[delivery.state]}</p>
                    <p>Patch SHA-256：<code>{delivery.patchSha256||"尚无已登记补丁"}</code></p>
                    <p>Base commit：<code>{delivery.baseCommit||"待核对"}</code></p>
                    {deliveryId? <>
                      <button type="button" onClick={()=>run(async()=>{const r=await command("diff "+deliveryId);setDiffs(current=>({...current,[deliveryId]:r.diff}))})}>查看此交付补丁差异</button>
                      {diffs[deliveryId]&&<pre>{diffs[deliveryId]}</pre>}
                      <button type="button" disabled={delivery.state!=="delivery_recorded"} title={delivery.state!=="delivery_recorded" ? "交付登记完成后可用" : undefined} onClick={()=>run(async()=>{const r=await api("bundle",{delivery:deliveryId});setCommits(current=>({...current,[deliveryId]:r.commit}));say("已在席位工作区生成 Git 包，提交 "+r.commit+"。")})}>为此交付生成本地提交包</button>
                      {commits[deliveryId]&&<p>本地提交：<code>{commits[deliveryId]}</code> · <span></span></p>}
                      {commits[deliveryId]&&d.repository&&<button type="button" onClick={()=>{if(confirm("将已审补丁提交 "+commits[deliveryId]+" 推送至已有仓库范围 "+d.repository+" 并创建草稿 PR？不会自动发布。"))run(async()=>{const r=await api("draft",{delivery:deliveryId,repository:d.repository,commit:commits[deliveryId]});setDraftUrls(current=>({...current,[deliveryId]:r.url}));say("草稿 PR 已创建。")})}}>确认创建此交付草稿 PR</button>}
                      {draftUrls[deliveryId]&&<p>草稿 PR：<a href={draftUrls[deliveryId]} target="_blank" rel="noopener noreferrer">{draftUrls[deliveryId]}</a></p>}
                      <section aria-label={`隔离工作树：${delivery.step}`}>
                        <h4>此交付隔离 Git 工作树</h4><p></p>
                        {worktree?.exists?<><p role="status">{worktree.state||"工作树状态待核对"}</p><p>分支 <code>{worktree.branch}</code></p><p>路径 <code>{worktree.path}</code></p>
                          {worktree.candidateIntact||worktree.canRemove?<button type="button" onClick={()=>worktreeAction(deliveryId,"remove")}>{worktree.candidateIntact?"安全回收工作树":"完成安全回收"}</button>:<p>状态不完整或检测到额外内容；为保留数据，已禁用回收。</p>}
                        </>:<><p>此交付尚无隔离工作树。</p><button type="button" className="primary" disabled={delivery.state!=="delivery_recorded"} title={delivery.state!=="delivery_recorded" ? "交付登记完成后可用" : undefined} onClick={()=>worktreeAction(deliveryId,"create")}>为此交付创建工作树</button></>}
                      </section>
                    </>:<p>此交付尚无可操作的 deliveryId；请刷新并核对登记状态。</p>}
                  </article>
                })}
              </>}
              {!d.engineering&&result.deliveryId&&<p>旧版单交付 ID：<code>{result.deliveryId}</code></p>}
              {d.status.phase==="waiting_user_acceptance"&&(!d.engineering||allRecorded)&&<>
                <p>验收要求 · {d.acceptance}</p><textarea maxLength={2048} placeholder="写下核对结果与验收依据" value={acceptanceEvidence} onChange={e=>setAcceptanceEvidence(e.target.value)}/>
                <button type="button" className="primary" disabled={!acceptanceEvidence.trim()||(d.engineering&&!allRecorded)} onClick={()=>act("accept "+result.token+" "+acceptanceEvidence.trim(),"确认所有步骤符合要求并结束目标？")}>确认最终验收</button>
              </>}
              {d.status.phase==="waiting_user_acceptance"&&d.engineering&&!allRecorded&&<button type="button" className="primary" disabled title="尚缺交付登记，补齐后才能验收">确认最终验收</button>}
            </>
          })()}
        </section>
        <section><h3 ref={previewHeadingRef} tabIndex={-1}>成果附件</h3>{!files.length&&<p>暂无匹配当前成果的附件。</p>}
          {files.map(f=><article key={f.name}><b>{f.name}</b><br/><button type="button" onClick={()=>run(()=>download(f))}>校验并下载</button>
            {(/\.(png|jpe?g|pdf)$/i.test(f.name)||canPreviewText(f.name))&&<button type="button" aria-expanded={preview?.name===f.name} onClick={e=>{previewReturnRef.current=e.currentTarget;run(()=>download(f,true))}}>校验并预览</button>}</article>)}
          {preview&&<article className="gc-artifact-preview" aria-label={`预览 ${preview.name}`}>
            <div className="gc-row"><strong>{preview.name}</strong>
              {preview.kind==="pdf"&&preview.url&&<a href={preview.url} target="_blank" rel="noopener noreferrer">在新页面打开 PDF</a>}
              <button type="button" aria-label="关闭预览" onClick={closePreview}>关闭预览</button></div>
            {preview.kind==="image"&&preview.url&&<img src={preview.url} alt={preview.name}/>}
            {preview.kind==="pdf"&&<p>PDF 已完成哈希校验；使用浏览器内置阅读器打开。若当前浏览器不支持，可返回下载文件后用设备阅读器查看。</p>}
            {preview.kind==="markdown"&&<MarkdownText text={preview.text||""}/>}
            {preview.kind==="text"&&<pre className="gc-artifact-text">{preview.text}</pre>}
            {preview.truncated&&<p role="status">在线预览限前 64 KiB；下载文件可查看完整内容。</p>}
          </article>}</section>
      </>}
      {view==="终端"&&<section><h3>共享程序</h3>
        {screen?<><p>{screen.truncated?"最近输出 · 较早内容已截断":"当前输出"}</p><pre ref={terminalRef} className="gc-terminal" tabIndex={0} aria-label="共享程序输出">{screen.text||"等待程序输出"}</pre>
          <button type="button" aria-pressed={following} onClick={()=>follow(!following)}>{following?"停止跟踪":"跟踪输出"}</button>
          <button type="button" onClick={()=>{const el=terminalRef.current;if(el)el.scrollTo({top:el.scrollHeight,behavior:window.matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth"})}}>回到最新输出</button>
          <button type="button" onClick={()=>{if(!navigator.clipboard){fail("当前浏览器不支持复制，请长按输出手动复制。");return}navigator.clipboard.writeText(screen.text).then(()=>say("终端输出已复制。"),()=>fail("复制失败，请长按输出手动复制。"))}}>复制输出</button>
          {screen.actions.map(name=><button type="button" key={name} onClick={()=>{follow(false);if(confirm("向共享程序发送「"+name+"」？"))run(async()=>{await command("terminal-send "+screen.token+" "+name);display(await command("terminal"));say("输入已写入，请核对程序输出。")})}}>{name}</button>)}
        </>:<p>请先在电脑端启动共享程序，再点刷新。</p>}</section>}
      {view==="资源"&&pool&&<>
        {pool.supervisor&&<section><h3>Muse 空间巡检</h3>
          <p>{patrolLabels[pool.supervisor.state]||"待核对"} · 已复核 {pool.supervisor.done} / {pool.supervisor.total} 项</p>
          {pool.supervisor.checkedAt&&<p>最近检查 {new Date(pool.supervisor.checkedAt*1000).toLocaleString()}</p>}
          {pool.supervisor.missing.length>0&&<p>缺少线路的岗位：{pool.supervisor.missing.map(s=>seatName(s)).join("、")}</p>}
        </section>}
        <section><h3>关键岗位</h3>
          {(pool.duties||[]).map(row=><article key={row.seat}><b>{seatName(row.seat)}</b> · {row.configured?"已配置线路":"未绑定线路"}
            {row.duties.map(d=><p key={d.action}>{({communicate:"沟通",triage:"分拣",dispatch:"派发",patrol:"巡检",review:"审查",reject:"封驳"} as Record<string,string>)[d.action]} · {d.state==="recent_receipt"?"近期完成 · "+d.platform+" / "+d.model:"未确认"}</p>)}</article>)}
        </section>
        <section><h3>职能保底</h3><p>{pool.coverage.filter(r=>r.recent.length).length} / {pool.coverage.length} 个职能近 15 分钟有完成记录</p>
          <p>来源 {pool.sourceCount} 个 · 冷却池 {pool.coolingPoolCount}/{pool.poolCount} · 临时并发上限 {pool.agentPool.maxConcurrent}</p>
          <details><summary>临时执行池 · {pool.agentPool.routes.length} 条线路</summary>
            <label>并发上限（0 至 50）<input type="number" min={0} max={50} value={capacity} onChange={e=>setCapacity(e.target.value)}/></label>
            <button type="button" disabled={!capacity||!Number.isInteger(+capacity)||+capacity<0||+capacity>50||+capacity===pool.agentPool.maxConcurrent} onClick={()=>configure("capacity",{limit:+capacity},"新的并发上限为 "+capacity+"。不会中断已经发出的调用，确认保存？")}>保存上限</button>
          </details>
          {pool.coverage.map(c=><details key={c.department}><summary>{c.department} · {c.recent.length?c.recent.length+" 席近期成功":c.configured.length?"已配置，待确认":"缺少可用绑定"}</summary>
            {pool.seats.filter(s=>s.role===c.department).map(s=><article key={s.id}><b>{seatName(s.id)}</b><p>{s.workspace?"工作目录已建立":"工作目录待初始化"} · 线路 {s.routes.length} 条</p>
              <details><summary>公开评测与参考价格</summary>
                <p>按评测分数和近期记录排序。</p>
                <button type="button" onClick={()=>run(async()=>{const r=await api("route_refresh_evidence");setRouteProposal(undefined);say("公开数据已更新，评测版本 "+r.benchmarkRelease)})}>更新公开评测与报价</button>
                <label>岗位最低能力分数（0–100）<input type="number" min={0} max={100} value={routeMinimum} onChange={e=>{setRouteMinimum(e.target.value);setRouteProposal(undefined)}}/></label>
                <button type="button" disabled={!routeMinimum||!Number.isInteger(+routeMinimum)||+routeMinimum<0||+routeMinimum>100} onClick={()=>run(async()=>setRouteProposal(await api("route_recommend",{seat:s.id,minimum:+routeMinimum})))}>计算候选顺序</button>
                {routeProposal?.seat===s.id&&<><ol>{routeProposal.candidates.map((c,i)=><li key={i}>{i+1}. {c.binding.platform} / {c.binding.model} · {c.quality===null?"未找到精确评测":"LiveBench "+c.quality+" 分"} · {c.recent?"近期有记录":"暂无记录"} · {c.price?"OpenRouter 参考每百万输入 $"+c.price.inputUSD+" / 输出 $"+c.price.outputUSD:"暂无价格"}{c.provenance&&<p>评测类别 {c.provenance.category} · 版本 {c.provenance.release} · <a href={c.provenance.benchmark} target="_blank" rel="noreferrer">查看来源</a>{c.provenance.priceSource&&<> · <a href={c.provenance.priceSource} target="_blank" rel="noreferrer">查看报价</a></>}</p>}</li>)}</ol>
                  <button type="button" disabled={!routeProposal.candidates.some(c=>c.eligible)} title={!routeProposal.candidates.some(c=>c.eligible) ? "没有符合最低分数的候选线路" : undefined} onClick={()=>{if(confirm("按此顺序调整后续请求的候选线路？现有会话不迁移。"))run(async()=>{await api("route_order",{seat:s.id,minimum:routeProposal.minimum,revision:routeProposal.revision,evidenceRevision:routeProposal.evidenceRevision});setRouteProposal(undefined);await refresh();say("候选顺序已更新。")})}}>应用顺序</button></>}
              </details>
              {!s.workspace&&<button type="button" onClick={()=>configure("workspace",{seat:s.id},"为"+seatName(s.id)+"建立独立工作目录？")}>初始化工作区</button>}
              {s.routes.map((r,i)=><p key={i}>{i+1}. {r.platform} / {r.model} · {labels[r.status]||"待核对"} · {r.minEffort}–{r.maxEffort}<button type="button" onClick={()=>{if(confirm("测试此线路是否能返回短文本？订阅线路将使用已授权订阅额度。"))run(async()=>{const r=await api("route_probe",{seat:s.id,index:i,revision:pool.revision,subscription:true});await refresh();say(r.state==="completed"?"线路可用。":"线路未确认可用，请检查凭据与额度。")})}}>测试线路</button>{i>0&&<button type="button" onClick={()=>configure("promote",{seat:s.id,index:i},"将 "+r.model+" 设为后续请求首选？现有会话不迁移。")}>设为首选</button>}</p>)}</article>)}</details>)}
        </section></>}
      {view==="新目标"&&<>
        <section className="gc-issue-queue" aria-labelledby="gc-intake-inbox-title">
          <div className="gc-row"><h3 id="gc-intake-inbox-title">外部工单收件箱 · {intakeInbox?.items.length??"读取中"}</h3>
            <button type="button" onClick={()=>void refreshIntakeInbox()} disabled={intakeInboxLoading} aria-busy={intakeInboxLoading} aria-label="刷新外部工单收件箱">{intakeInboxLoading?"正在刷新…":"刷新"}</button></div>
          <p>外部工单汇总。以下为已收到并验签的外部事件记录，不轮询外部状态，可能不是当前状态，不代表外部状态同步；不展示 webhook 正文或签名。</p>
          {intakeInboxError&&<p role="alert">{intakeInboxError}{intakeInbox?"（下面是上次读到的缓存，可能已过期；点刷新重试。）":"（不是没有数据，点刷新重试。）"}</p>}
          {!intakeInboxError&&intakeInboxLoading&&!intakeInbox&&<p role="status">正在读取外部工单…</p>}
          {intakeInbox?.enabled===false&&<p>未启用。</p>}
          {intakeInbox?.enabled===true&&intakeInbox.items.length===0&&<p>暂无记录。</p>}
          {intakeInbox?.enabled===true&&intakeInbox.items.length>0&&<>
            <div role="group" aria-label="外部工单收件箱筛选">
              {([ ["all","全部"],["github","GitHub 工单"],["linear","Linear 工单"],["other","其他事件"] ] as [IntakeFilter,string][]).map(([filter,label])=><button key={filter} type="button" aria-pressed={intakeFilter===filter} onClick={()=>setIntakeFilter(filter)}>{label} {filterIntakeItems(intakeInbox.items,filter).length}</button>)}
            </div>
            <p role="status">显示 {visibleIntakeItems.length} / {intakeInbox.items.length} 条。</p>
            <p>筛选仅作用于当前返回的记录，不会请求更早事件。</p>
            {visibleIntakeItems.length===0?<p role="status">此分类暂无记录。</p>:<ol aria-label="最近外部工单">
            {visibleIntakeItems.map(item=>{
              const date=item.receivedAt===null?undefined:new Date(item.receivedAt*1000)
              const timestamp=date&&Number.isFinite(date.getTime())?date.toLocaleString("zh-CN",{hour12:false}):"时间未知"
              const proposalRequest=item.proposalRequest||item.relatedProposalRequest
              const linkedProposal=proposalRequest&&/^[0-9a-f]{64}$/.test(proposalRequest)
                &&[...(existing||[]),...(dismissed||[])].some(p=>p.request===proposalRequest)?proposalRequest:""
              const localGoal=item.activeGoal
              const linkedGoal=localGoal&&index?.goals.some(g=>g.id===localGoal.id&&!g.disabled)?localGoal:undefined
              const kind:Record<string,string>={issue:"GitHub Issue",issue_update:"GitHub Issue 内容更新",issue_status:"GitHub Issue 状态更新",issue_comment:"GitHub Issue 评论",check_run:"GitHub Check Run",pull_request_review:"GitHub PR 审查",pull_request_review_comment:"GitHub PR 行评论",linear_issue:"Linear Issue",linear_issue_update:"Linear Issue 更新",linear_issue_status:"Linear Issue 状态更新",linear_issue_comment:"Linear Issue 评论"}
              const status:Record<string,string>={pending:"待处理",processing:"处理中",processed:"已处理",failed:"失败"}
              const ticketStatus:Record<string,string>={open:"开放",closed:"已关闭"}
              const ticketKind=item.source==="github"?["issue","issue_update","issue_status","issue_comment"].includes(item.kind):["linear_issue","linear_issue_update","linear_issue_status","linear_issue_comment"].includes(item.kind)
              const history=ticketHistories[item.id]
              const historyStatus:Record<string,string>={pending:"待处理",processing:"处理中",processed:"已处理",failed:"失败"}
              return <li key={item.queue+":"+item.id}><strong>{item.source==="github"?"GitHub":"Linear"} · {kind[item.kind]||"外部事件"}{item.reference?" · "+item.reference:""}</strong>
                <p>{item.title||"（无标题）"}</p><small>{status[item.status]||item.status} · {timestamp}</small>
                {item.ticketStatus&&<p>外部 Issue 状态：{ticketStatus[item.ticketStatus]||"未知"}</p>}
                {item.kind==="linear_issue_status"&&item.workflowStatus&&<p>Linear 工作流状态：{item.workflowStatus}</p>}
                {ticketKind&&<>
                  <button type="button" aria-expanded={Boolean(history)} aria-busy={ticketHistoryLoading[item.id]||undefined} onClick={(e)=>{if(ticketHistoryLoading[item.id])return;if(history)returnFocusFromCollapse(e.currentTarget);history?setTicketHistories(current=>{const next={...current};delete next[item.id];return next}):void loadTicketHistory(item)}}>{ticketHistoryLoading[item.id]?"正在读取…":history?"收起记录":"查看记录"}</button>
                  {ticketHistoryErrors[item.id]&&<p role="alert">{ticketHistoryErrors[item.id]}（不是没有记录）<button type="button" aria-busy={ticketHistoryLoading[item.id]||undefined} onClick={(e)=>{if(ticketHistoryLoading[item.id])return;e.currentTarget.closest("li")?.querySelector<HTMLButtonElement>("button[aria-expanded]")?.focus();void loadTicketHistory(item)}}>重试</button></p>}
                  {history&&<section data-collapse-panel aria-label="工单记录">
                    
                    {!history.events.length&&<p>暂无记录。</p>}
                    <ol>{history.events.map((event,i)=>{
                      const received=event.receivedAt===null?undefined:new Date(event.receivedAt*1000)
                      const when=received&&Number.isFinite(received.getTime())?received.toLocaleString("zh-CN",{hour12:false}):"时间未知"
                      const eventProposalRequest=event.proposalRequest||event.relatedProposalRequest
                      const linkedEventProposal=eventProposalRequest&&/^[0-9a-f]{64}$/.test(eventProposalRequest)
                        &&[...(existing||[]),...(dismissed||[])].some(p=>p.request===eventProposalRequest)?eventProposalRequest:""
                      return <li key={i}><strong>{kind[event.kind]||"工单事件"}</strong> · {historyStatus[event.status]||"待核对"} · {when}<p>{event.title||"（无标题）"}</p>
                        {event.ticketStatus&&<p>外部 Issue 状态：{ticketStatus[event.ticketStatus]||"未知"}</p>}
                        {event.workflowStatus&&<p>Linear 工作流状态：{event.workflowStatus}</p>}
                        {linkedEventProposal&&<p><a href={`#proposal-${linkedEventProposal}`} onClick={()=>document.getElementById(`proposal-${linkedEventProposal}`)?.setAttribute("open","")}>查看关联提案</a></p>}
                        {event.url&&<p><a href={event.url} target="_blank" rel="noopener noreferrer">打开来源</a></p>}
                      </li>
                    })}</ol>
                    {history.events.length>=history.limit&&<p role="note">仅显示最近 {history.limit} 条。</p>}
                  </section>}
                </>}
                {linkedProposal&&<p><a href={`#proposal-${linkedProposal}`} onClick={()=>document.getElementById(`proposal-${linkedProposal}`)?.setAttribute("open","")}>{item.source==="github"&&item.kind==="issue_status"&&item.relatedProposalRequest?"查看关联提案":item.source==="linear"&&item.kind==="linear_issue_status"&&item.relatedProposalRequest?"查看关联提案":"查看关联提案"}</a></p>}
                {linkedGoal&&<p>目标阶段：{phaseLabel[linkedGoal.phase]} · <button type="button" onClick={()=>change("进度",linkedGoal.id)}>查看目标进度</button></p>}
                {item.url&&<p><a href={item.url} target="_blank" rel="noopener noreferrer">打开来源</a></p>}</li>
            })}
          </ol>}
          </>}
          {intakeInbox?.enabled===true&&intakeInbox.items.length>=intakeInbox.limit&&<p role="note">仅显示最近 {intakeInbox.limit} 条。</p>}
        </section>
        <section className="gc-issue-queue" aria-labelledby="gc-issue-queue-title">
          <div className="gc-row"><h3 id="gc-issue-queue-title">GitHub Issue 队列</h3><button type="button" onClick={()=>void refreshIssueQueue()} disabled={issueQueueLoading} aria-busy={issueQueueLoading} aria-label="刷新 GitHub Issue 队列状态">{issueQueueLoading?"正在刷新…":"刷新"}</button></div>
          <p>队列接收新建 Issue，只生成待人工审核提案，不自动登记或派工；不接收 PR 评论。</p>
          <p>Issue 评论默认忽略；只有策略显式启用、且评论作者的 GitHub user ID 命中配置的 allowlist 时，才接收新建评论。评论正文按不可信外部文本处理，不能改变固定授权边界与验收要求，只作候选问题描述。</p>
          {issueQueueError&&<p role="alert">{issueQueueError}{issueQueue?"（下面是上次读到的缓存，可能已过期；点刷新重试。）":"（不是没有数据，点刷新重试。）"}</p>}
          {!issueQueueError&&issueQueueLoading&&!issueQueue&&<p role="status">正在读取队列状态…</p>}
          {issueQueue?.enabled===false&&<p>本机 Issue 队列未启用。</p>}
          {issueQueue?.enabled===true&&<>
            <dl className="gc-issue-queue-counts" aria-label="队列状态计数">
              <div><dt>待处理</dt><dd>{issueQueue.counts.pending}</dd></div>
              <div><dt>处理中</dt><dd>{issueQueue.counts.processing}</dd></div>
              <div><dt>已处理</dt><dd>{issueQueue.counts.processed}</dd></div>
              <div><dt>失败</dt><dd>{issueQueue.counts.failed}</dd></div>
            </dl>
            {issueQueue.counts.failed>0&&<p>如需维护，维护者可在 GitHub Webhook Recent Deliveries 中对原始投递执行 Redeliver；处理仍会遵循验签与去重。</p>}
          </>}
        </section>
        <section className="gc-issue-queue" aria-labelledby="gc-check-run-queue-title">
          <div className="gc-row"><h3 id="gc-check-run-queue-title">GitHub Check Run 队列</h3><button type="button" onClick={()=>void refreshCheckRunQueue()} disabled={checkRunQueueLoading} aria-busy={checkRunQueueLoading} aria-label="刷新 GitHub Check Run 队列状态">{checkRunQueueLoading?"正在刷新…":"刷新"}</button></div>
          {checkRunQueueError&&<p role="alert">{checkRunQueueError}{checkRunQueue?"（下面是上次读到的缓存，可能已过期；点刷新重试。）":"（不是没有数据，点刷新重试。）"}</p>}
          {!checkRunQueueError&&checkRunQueueLoading&&!checkRunQueue&&<p role="status">正在读取队列状态…</p>}
          {checkRunQueue?.enabled===false&&<p>本机 Check Run 队列未启用。</p>}
          {checkRunQueue?.enabled===true&&<>
            <dl className="gc-issue-queue-counts" aria-label="队列状态计数">
              <div><dt>待处理</dt><dd>{checkRunQueue.counts.pending}</dd></div>
              <div><dt>处理中</dt><dd>{checkRunQueue.counts.processing}</dd></div>
              <div><dt>已处理</dt><dd>{checkRunQueue.counts.processed}</dd></div>
              <div><dt>失败</dt><dd>{checkRunQueue.counts.failed}</dd></div>
            </dl>
            {checkRunQueue.counts.failed>0&&<p>如需维护，维护者可在 GitHub Webhook Recent Deliveries 中对原始投递执行 Redeliver；处理仍会遵循验签与去重。</p>}
          </>}
        </section>
        <section className="gc-issue-queue" aria-labelledby="gc-review-queue-title">
          <div className="gc-row"><h3 id="gc-review-queue-title">GitHub PR 反馈队列</h3><button type="button" onClick={()=>void refreshReviewQueue()} disabled={reviewQueueLoading} aria-busy={reviewQueueLoading} aria-label="刷新 GitHub PR 反馈队列状态">{reviewQueueLoading?"正在刷新…":"刷新"}</button></div>
          {reviewQueueError&&<p role="alert">{reviewQueueError}{reviewQueue?"（下面是上次读到的缓存，可能已过期；点刷新重试。）":"（不是没有数据，点刷新重试。）"}</p>}
          {!reviewQueueError&&reviewQueueLoading&&!reviewQueue&&<p role="status">正在读取队列状态…</p>}
          {reviewQueue?.enabled===false&&<p>本机 PR 反馈队列未启用。</p>}
          {reviewQueue?.enabled===true&&<>
            <dl className="gc-issue-queue-counts" aria-label="队列状态计数">
              <div><dt>待处理</dt><dd>{reviewQueue.counts.pending}</dd></div>
              <div><dt>处理中</dt><dd>{reviewQueue.counts.processing}</dd></div>
              <div><dt>已处理</dt><dd>{reviewQueue.counts.processed}</dd></div>
              <div><dt>失败</dt><dd>{reviewQueue.counts.failed}</dd></div>
            </dl>
            {reviewQueue.counts.failed>0&&<p>如需维护，维护者可在 GitHub Webhook Recent Deliveries 中对原始投递执行 Redeliver；处理仍会遵循验签与去重。</p>}
          </>}
        </section>
        <section className="gc-issue-queue" aria-labelledby="gc-linear-issue-queue-title">
          <div className="gc-row"><h3 id="gc-linear-issue-queue-title">Linear Issue 队列</h3><button type="button" onClick={()=>void refreshLinearIssueQueue()} disabled={linearIssueQueueLoading} aria-busy={linearIssueQueueLoading} aria-label="刷新 Linear Issue 队列状态">{linearIssueQueueLoading?"正在刷新…":"刷新"}</button></div>
          <p>来源：Linear。</p>
          <p>默认接收新建 Issue；标题或描述更新只有策略显式启用才接收。评论默认忽略，只有策略显式启用且评论作者的 Linear user ID 命中配置的 allowlist 才接收。其余字段变化忽略。所有事件只生成待审提案，仍需人工确认。</p>
          {linearIssueQueueError&&<p role="alert">{linearIssueQueueError}{linearIssueQueue?"（下面是上次读到的缓存，可能已过期；点刷新重试。）":"（不是没有数据，点刷新重试。）"}</p>}
          {!linearIssueQueueError&&linearIssueQueueLoading&&!linearIssueQueue&&<p role="status">正在读取队列状态…</p>}
          {linearIssueQueue?.enabled===false&&<p>本机 Linear Issue 队列未启用。</p>}
          {linearIssueQueue?.enabled===true&&<>
            <dl className="gc-issue-queue-counts" aria-label="队列状态计数">
              <div><dt>待处理</dt><dd>{linearIssueQueue.counts.pending}</dd></div>
              <div><dt>处理中</dt><dd>{linearIssueQueue.counts.processing}</dd></div>
              <div><dt>已处理</dt><dd>{linearIssueQueue.counts.processed}</dd></div>
              <div><dt>失败</dt><dd>{linearIssueQueue.counts.failed}</dd></div>
            </dl>
            {linearIssueQueue.counts.failed>0&&<p>失败投递请在 Linear Webhook delivery 页面检查详情并重试。</p>}
          </>}
        </section>
        <section>
        <h3>待启用提案 · {existing?.length??"读取中"}</h3>
        {!existing&&error&&<p role="alert">待启用提案读取失败（不是没有提案）。<button type="button" disabled={busy} aria-busy={busy} onClick={()=>run(()=>refresh())}>重试</button></p>}
        {existing?.length===0&&<p role="status">当前没有待启用提案。</p>}
        {existing?.map(p=><details id={"proposal-"+p.request} key={p.request}><summary>{p.title}{p.source&&<small className="gc-proposal-source">来源：{p.source}</small>}</summary><p>执行边界 · {p.bounds}</p><p>验收 · {p.acceptance}</p>
          <p>最多 {p.limit} 次派发 · {p.subscription?"允许已授权订阅":"仅免费线路"} · 人工独审</p>
          {renderProposalSource(p.request)}
          <button type="button" onClick={()=>changeProposalDisposition(p,"proposal_dismiss")}>忽略此提案</button>
          <Proposal plan={p} apply={()=>{if(confirm("按人工独审方式启用，调度器可开始派活。确认？"))run(async()=>{
            const r=await api("enroll",{request:p.request,digest:p.digest})
            if(r.state!=="enrolled")throw Error("登记待核对，请检查主机配置。")
            setIndex(await api("list"));clearGoalDrafts();clear();select(r.goalId);setView("进度");await refresh("进度",r.goalId)
          })}}/></details>)}
        <section aria-labelledby="gc-dismissed-proposals-title">
          <h4 id="gc-dismissed-proposals-title">已忽略提案 · {dismissed?.length??"读取中"}</h4>
          {dismissed?.map(p=><details id={"proposal-"+p.request} key={p.request}><summary>{p.title}{p.source&&<small className="gc-proposal-source">来源：{p.source}</small>}</summary>
            <p>此提案已从待启用列表移出，规划记录仍保留；恢复后可再次人工核对并启用。</p>
            {renderProposalSource(p.request)}
            <button type="button" onClick={()=>changeProposalDisposition(p,"proposal_restore")}>恢复到待启用列表</button>
          </details>)}
          {dismissed?.length===0&&<p>当前没有已忽略提案。</p>}
        </section>
        <section aria-labelledby="gc-schedules-title">
          <div className="gc-row"><h3 id="gc-schedules-title">Orca 周期任务</h3><button type="button" onClick={()=>void refreshSchedules()}>刷新周期任务</button></div>
          <p>到点生成待审提案。</p>
          {scheduleError&&<p role="alert">{scheduleError}{scheduleList?"（下面是上次读到的缓存，可能已过期；点刷新周期任务重试。）":"（不是没有周期任务，点刷新周期任务重试。）"}</p>}
          {scheduleList?.enabled===false&&<p>周期任务入口未启用；已有任务仍会显示，创建不可用。</p>}
          {!scheduleList&&!scheduleError&&<p role="status">正在读取周期任务…</p>}
          {scheduleList&&scheduleList.schedules.length===0&&<p role="status">暂无周期任务。</p>}
          {scheduleList?.schedules.map(task=><article key={task.id}>
            <strong>{task.prompt}</strong><p>状态：{task.state} · {task.enabled?"活跃":task.state==="paused"?"已暂停":"已停止"}{task.inProgress?" · 正在规划":""}</p>
            <p>仓库：{task.repository||"未指定"}</p>
            {task.repository&&<>
              <button type="button" onClick={()=>showOrCreateScheduleWorkspace(task)}>查看/创建本机仓库工作区</button>
            {scheduleWorkspaces[task.id]&&<section role="status" aria-label="本机仓库工作区状态">
              <p>{scheduleWorkspaces[task.id].state}</p>
              {scheduleWorkspaces[task.id].repository&&<p>绑定仓库：{scheduleWorkspaces[task.id].repository}</p>}
              {scheduleWorkspaces[task.id].phase&&<p>阶段：{scheduleWorkspaces[task.id].phase}</p>}
              {scheduleWorkspaces[task.id].phase==="creating"&&scheduleWorkspaces[task.id].recoveryAvailable===true&&<button type="button" disabled={busy} onClick={()=>recoverScheduleWorkspace(task)}>尝试安全续建</button>}
              {scheduleWorkspaces[task.id].path&&<p>本机路径：<code>{scheduleWorkspaces[task.id].path}</code></p>}
              {(scheduleWorkspaces[task.id].branch||scheduleWorkspaces[task.id].currentBranch)&&<p>分支：{scheduleWorkspaces[task.id].branch||scheduleWorkspaces[task.id].currentBranch}{scheduleWorkspaces[task.id].currentBranch&&scheduleWorkspaces[task.id].currentBranch!==scheduleWorkspaces[task.id].branch?`（当前 ${scheduleWorkspaces[task.id].currentBranch}）`:""}</p>}
              {scheduleWorkspaces[task.id].baseCommit&&<p>基线提交：<code>{scheduleWorkspaces[task.id].baseCommit}</code></p>}
              {scheduleWorkspaces[task.id].head&&<p>当前提交：<code>{scheduleWorkspaces[task.id].head}</code></p>}
              {scheduleWorkspaces[task.id].dirty&&<p>含本地修改，已保留</p>}
            </section>}
            </>}
            <p>下次槽位：{task.nextSlot<task.count?`${task.nextSlot+1} / ${task.count}`:"已无后续槽位"} · 下次尝试：{scheduleDate(task.nextAt)} · 错过槽位：{task.skippedSlots}</p>
            <p>间隔 {task.intervalSeconds} 秒 · 共 {task.count} 次 · 起始 {scheduleDate(task.startAt)}{task.retryAt?" · 重试 "+scheduleDate(task.retryAt):""}</p>
            {task.enabled&&<>
              <button type="button" disabled={task.inProgress} title={task.inProgress?"有已认领或重试槽位时不能暂停":""} onClick={()=>pauseSchedule(task.id)}>暂停周期任务</button>
              {task.inProgress&&<p>有已认领或重试槽位时不能暂停；暂停不会取消进行中的任务。</p>}
              <button type="button" onClick={()=>disableSchedule(task.id)}>停止周期任务</button>
            </>}
            {!task.enabled&&task.state==="paused"&&<>
              <button type="button" disabled={!scheduleList?.enabled} title={!scheduleList?.enabled?"需要有效的原手机 intake 授权才能恢复":""} onClick={()=>resumeSchedule(task.id)}>恢复周期任务</button>
              {!scheduleList?.enabled&&<p>需要有效的原手机 intake 授权才能恢复周期任务。</p>}
            </>}
          </article>)}
          <h4>创建周期任务</h4>
          <label>固定 prompt<textarea aria-label="固定 prompt" value={schedulePrompt} onChange={e=>setSchedulePrompt(e.target.value)} required rows={3}/></label>
          <label>目标仓库规划范围（可选，OWNER/REPO）<input aria-label="目标仓库规划范围" type="text" value={scheduleRepository} onChange={e=>setScheduleRepository(e.target.value)} placeholder="例如 owner/repo" pattern="[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_][A-Za-z0-9_.-]*"/></label>
          <p>可选。留空表示未指定仓库。</p>
          <label>未来起始时间<input aria-label="起始时间" type="datetime-local" value={scheduleStart} onChange={e=>setScheduleStart(e.target.value)} required/></label>
          <label>固定间隔（秒，60–2,592,000）<input aria-label="间隔秒数" type="number" min={60} max={2592000} step={1} value={scheduleInterval} onChange={e=>setScheduleInterval(e.target.value)} required/></label>
          <label>有限次数（1–100）<input aria-label="执行次数" type="number" min={1} max={100} step={1} value={scheduleCount} onChange={e=>setScheduleCount(e.target.value)} required/></label>
          <button type="button" className="primary" disabled={!scheduleList?.enabled||!schedulePrompt.trim()} onClick={()=>void createSchedule()}>确认创建周期任务</button>
        </section>
        <h3>交给 Muse 规划</h3>
        {!intake?<p>未设置新目标入口。</p>:<>
          <strong>{intake.objective}</strong><p>{intake.bounds}</p><p>派发上限 {intake.limit} 次 · {intake.subscription?"允许已授权订阅":"仅免费线路"}</p>
          <details><summary>席位记忆与 SOUL.md · MEMORY 已选 {Object.keys(memorySelection).length}，SOUL 已选 {Object.keys(soulSelection).length}</summary>
            <p>选中后用于本次目标。</p>
            {!intake.memoryChoices.length&&<p>此频道暂无可选记忆。完成目标最终验收后，可在成果中保存步骤为席位记忆。</p>}
            {Array.from(new Set([...(intake.memorySeats||[]),...intake.memoryChoices.map(memory=>memory.seat),...(intake.soulChoices||[]).map(choice=>choice.seat)])).map(seat=>{
              const choices=intake.memoryChoices.filter(memory=>memory.seat===seat)
              const memoryBytes=memoryEditors[seat]?.loaded?new TextEncoder().encode(memoryEditors[seat].content).byteLength:0
              return <details key={seat}><summary>{seatName(seat)} · MEMORY {memorySelection[seat]?"已选择":"未选择"} · SOUL {soulSelection[seat]?"已选择":"未选择"}</summary>
                <section className="gc-memory-editor" aria-label={seatName(seat)+"当前记忆编辑器"}>
                  <h4>编辑当前席位记忆</h4>
                  <p>编辑后保存。</p>
                    {!memoryEditors[seat]?.loaded
                    ?<button type="button" disabled={busy} onClick={()=>run(()=>loadSeatMemory(seat))}>读取当前记忆</button>
                    :<>
                      <textarea aria-label={seatName(seat)+"记忆内容"} rows={8} value={memoryEditors[seat].content} onChange={e=>setMemoryEditors(current=>({...current,[seat]:{...current[seat],content:e.target.value}}))}/>
                      <p>{memoryBytes.toLocaleString("zh-CN")} / 65,536 字节{memoryBytes>65536?"，超过上限，无法保存。":""}</p>
                      <button type="button" disabled={busy} onClick={()=>run(()=>loadSeatMemory(seat))}>重新加载当前记忆</button>
                      <button type="button" disabled={busy||memoryBytes>65536} onClick={()=>run(()=>saveSeatMemory(seat))}>保存记忆</button>
                    </>}
                </section>
                <label className="gc-memory-choice"><input type="radio" name={"memory-"+seat} checked={!memorySelection[seat]} onChange={()=>chooseMemory(seat,"")}/><span>本次不复用</span></label>
                {choices.map(choice=><label className="gc-memory-choice" key={choice.sha256}>
                  <input type="radio" name={"memory-"+seat} checked={memorySelection[seat]===choice.sha256} onChange={()=>chooseMemory(seat,choice.sha256)}/>
                  <span>{new Date(choice.savedAt*1000).toLocaleDateString("zh-CN")} · {choice.bytes} 字节<br/><small>{choice.preview||"没有可显示的文字摘要"}</small></span>
                </label>)}
                <section className="gc-memory-editor gc-soul-editor" aria-label={seatName(seat)+"当前 SOUL.md 编辑器"}>
                  <h4>编辑用户管理的席位 SOUL.md</h4>
                  <p>选中后用于本次目标。</p>
                  {!soulEditors[seat]?.loaded
                    ?<button type="button" disabled={busy} onClick={()=>run(()=>loadSeatMemory(seat,"SOUL.md"))}>读取当前 SOUL.md</button>
                    :<>
                      <textarea aria-label={seatName(seat)+" SOUL.md 内容"} rows={8} value={soulEditors[seat].content} onChange={e=>setSoulEditors(current=>({...current,[seat]:{...current[seat],content:e.target.value}}))}/>
                      <p>{new TextEncoder().encode(soulEditors[seat].content).byteLength.toLocaleString("zh-CN")} / 65,536 字节{new TextEncoder().encode(soulEditors[seat].content).byteLength>65536?"，超过上限，无法保存。":""}</p>
                      <button type="button" disabled={busy} onClick={()=>run(()=>loadSeatMemory(seat,"SOUL.md"))}>重新加载当前 SOUL.md</button>
                      <button type="button" disabled={busy||new TextEncoder().encode(soulEditors[seat].content).byteLength>65536} onClick={()=>run(()=>saveSeatMemory(seat,"SOUL.md"))}>保存 SOUL.md</button>
                    </>}
                </section>
                <label className="gc-memory-choice"><input type="radio" name={"soul-"+seat} checked={!soulSelection[seat]} onChange={()=>chooseSoul(seat,"")}/><span>本次不注入 SOUL.md</span></label>
                {(intake.soulChoices||[]).filter(choice=>choice.seat===seat).map(choice=><label className="gc-memory-choice" key={choice.sha256}>
                  <input type="radio" name={"soul-"+seat} checked={soulSelection[seat]===choice.sha256} onChange={()=>chooseSoul(seat,choice.sha256)}/>
                  <span>{new Date(choice.savedAt*1000).toLocaleDateString("zh-CN")} · {choice.bytes} 字节<br/><small>{choice.preview||"没有可显示的文字摘要"}</small></span>
                </label>)}
              </details>
            })}
            {intake.memoriesTruncated&&<p role="status">列表已截断。</p>}
            {intake.soulsTruncated&&<p role="status">列表已截断。</p>}
          </details>
          {intake.imagesEnabled===true&&<section aria-label="目标图片输入">
            <label><input type="checkbox" checked={imageOptIn} onChange={e=>{setImageOptIn(e.target.checked);setPlan(undefined);imageIds.current=[];packet.current="";if(!e.target.checked)setImageFiles([])}}/>明确选择将图片用于本目标后续步骤</label>
            <p>图片用于本目标各步骤。图片会随步骤派发提供给当时获授权、支持图像的模型服务，不会发送给 Muse 规划模型；无合适图像线路时任务等待，不自动扩大授权。</p>
            {imageOptIn&&<><label>选择 PNG/JPEG 图片（最多 4 张）<input type="file" accept={goalImageAccept} multiple onChange={e=>{try{addGoalImages(e.currentTarget.files)}catch(error){fail(error instanceof Error?error.message:"图片无效。")}e.currentTarget.value=""}}/></label>
              <p>单张不超过 4 MiB，合计不超过 8 MiB。</p><ul>{imageFiles.map((file,i)=><li key={i}>{file.name} · {file.size} 字节 <button type="button" onClick={()=>removeGoalImage(i)}>移除图片</button></li>)}</ul></>}
          </section>}
          <textarea value={original} onChange={e=>{setOriginal(e.target.value);setPlan(undefined)}} placeholder="完整输入任务原文" rows={5}/>
          {intake.slots?.map(slot=><div key={slot} className={"gc-file-drop"+(dragSlot===slot?" gc-drag-over":"")} onDragOver={e=>{e.preventDefault();setDragSlot(slot)}} onDragLeave={()=>setDragSlot("")} onDrop={e=>{e.preventDefault();setDragSlot("");addIntakeFile(slot,e.dataTransfer.files)}}>
            <label>{slot}<input type="file" accept={intakeFileAccept} onChange={e=>addIntakeFile(slot,e.currentTarget.files)}/></label>
            <p>拖放或选择 UTF-8 文本/代码文件 · 单个文件不超过 64 KiB</p>
            {uploads[slot]&&<small role="status">已选择 {uploads[slot].name} · {uploads[slot].size} 字节</small>}
          </div>)}
          <button type="button" className="primary" disabled={!original.trim()} onClick={()=>{
            if(imageFiles.length&&!imageOptIn){fail("请先明确选择图片用途。");return}
            if(imageFiles.length&&!window.confirm("确认上传所选图片？"))return
            run(async()=>{
            const texts:Record<string,string>={}
            for(const slot of intake.slots||[]){
              const f=uploads[slot];if(!f||f.size>65536)throw Error("请为每个资料位置选择不超过 64 KiB 的文本文件。")
              try{const text=new TextDecoder("utf-8",{fatal:true}).decode(await f.arrayBuffer());if(text.includes("\0"))throw Error();texts[slot]=text}
              catch{upload(current=>{const next={...current};delete next[slot];return next});setPlan(undefined);throw Error("资料位置「"+slot+"」不是有效 UTF-8 文本，请重新选择。")}
            }
            let images:string[]=[]
            if(imageFiles.length){if(!imageOptIn)throw Error("请先明确选择图片用途。");images=[...imageIds.current.slice(0,imageFiles.length)];for(let i=images.length;i<imageFiles.length;i++){images.push(await uploadGoalImage(imageFiles[i]));imageIds.current=[...images]}}
            if(images.length||intake.slots){
              const payload:Record<string,unknown>={kind:"orca.mobile-intake",version:1,originalInput:original}
              if(images.length)payload.images=images
              if(intake.slots)payload.files=texts
              packet.current=JSON.stringify(payload)
            }else packet.current=original
            setPlan(await api("plan",{text:packet.current,memories:memorySelection,souls:soulSelection}))
          })}}>生成计划提案</button>
          {plan&&<Proposal plan={plan} apply={()=>{
            if(imageIds.current.length&&!window.confirm("确认并启用？"))return
            run(async()=>{const r=await api("activate",{text:packet.current,digest:plan.digest,memories:memorySelection,souls:soulSelection});if(r.state!=="enrolled")throw Error("未确认登记，请刷新核对。");clearGoalDrafts();clear();setOriginal("");upload({});setIndex(await api("list"));select(r.goalId);setView("进度");await refresh("进度",r.goalId)})}}/>}
        </>}</section></>}
    </fieldset>}
  </div>
}
