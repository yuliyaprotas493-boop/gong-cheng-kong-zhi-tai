import type {Brain, Inbox} from "./ui/GoalBrief"
import type {phaseLabel, stepLabel} from "./ui/GoalRuntimePanel"
import type {GoalSpend} from "./ui/GoalProgress"

// Response shapes shared by the authenticated goal controls.
export type Plan={advice?:import("./ui/DecisionRooms").Advice
  mandate?:{project:string;unit:"CNY"|"USD"|"CREDIT";cap:string;expires:number;actions:string[];acceptance:string;repairLimit:number}
  state:string;title:string;digest:string;revision:number;source?:string;steps:{label:string;text:string;dependencies:number}[]}
export type Attachment={name:string;sha256:string;step:string}
export type Result={step:string;output:string;sha256:string}
export type Delivery={step:string;taskId:string;deliveryId:string|null;state:"delivery_recorded"|"pending"|"awaiting_review"|"requires_recheck";patchSha256:string|null;baseCommit:string}
export type ArtifactPreview={name:string;kind:"image"|"pdf"|"markdown"|"text";url?:string;text?:string;truncated?:boolean}
export type MemoryChoice={seat:string;sha256:string;bytes:number;savedAt:number;preview:string}
export type IssueQueueStatus={enabled:false}|{enabled:true;counts:{pending:number;processing:number;processed:number;failed:number}}
export type CheckRunQueueStatus=IssueQueueStatus
export type ReviewQueueStatus=IssueQueueStatus
export type LinearIssueQueueStatus=IssueQueueStatus

export type Proof={verified?:boolean;canAccept?:boolean;acceptanceSnapshot?:string|null}
export type Results=Proof&{
  results:Result[]; token:string; evidenceSnapshot?:string|null
  checks?:{line:number;step:string;criterion:string;verified:boolean}[]
  deliveryId?:string;deliveries?:Delivery[]
}
export type ReviewReceipt={reviewer:string;approved:boolean;decision:"approve"|"conditional"|"reject";method:"model"|"operator";evidence:string;evidenceTruncated:boolean;conditions:string[];conditionsTruncated:boolean;outputDigest:string}
export type Index={goals:{id:string;title:string;disabled?:boolean}[];intake?:{adviceOnly?:boolean;objective:string;bounds:string;limit:number;subscription:boolean;imagesEnabled?:boolean;slots?:string[];memorySeats?:string[];memoryScopes?:Record<string,string>;memoryChoices:MemoryChoice[];memoriesTruncated:boolean;selectedMemories:Record<string,string>;soulChoices:MemoryChoice[];soulsTruncated:boolean;soulScopes:Record<string,string>;selectedSouls:Record<string,string>}}
export type Detail={delegated?:boolean;repository?:string;title:string;status:Proof&{phase:keyof typeof phaseLabel;revision:number;dispatchCount:number;budget?:GoalSpend};maxDispatches:number;planRevision:number;expiresAt:number;autoReview:boolean;repairLimit:number;replanLimit:number;lanes:number;engineering:boolean;subscription:boolean;bounds:string;acceptance:string
  steps:{key:string;label:string;text:string;state:keyof typeof stepLabel;repairs:number;delivery:boolean;deps:number[];review?:string;reviewReceipt?:ReviewReceipt;reviewPending?:boolean;reviewRevision?:number|null;reviewDigest?:string|null;manualRepairEligible:boolean;manualRepairRevision:number|null;manualRepairPending:boolean;handoffEligible:boolean;handoffTaskRevision:number|null;handoffSeats:{id:string;label:string}[]}[]
  brain?:Brain;inbox:Inbox;handoffSnapshot:string}
export type ManualReviewArtifact={goalId:string;step:string;revision:number;digest:string;output:string;reviewers:{id:string;label:string}[]}
export type Resources={supervisor?:{state:string;checkedAt?:number;done:number;total:number;missing:string[]}|null;duties?:{seat:string;configured:boolean;duties:{action:string;state:string;platform?:string;model?:string}[]}[];revision:string;poolCount:number;sourceCount:number;coolingPoolCount:number;agentPool:{maxConcurrent:number;routes:unknown[]}
  coverage:{department:string;configured:string[];recent:string[]}[]
  seats:{id:string;role:string;workspace:boolean;routes:{platform:string;model:string;status:string;minEffort:string;maxEffort:string}[]}[]}
