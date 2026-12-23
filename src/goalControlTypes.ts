// Response shapes shared by the authenticated goal controls.
export type Plan={advice?:import("./ui/DecisionRooms").Advice
  mandate?:{project:string;unit:"CNY"|"USD"|"CREDIT";cap:string;expires:number;actions:string[];acceptance:string}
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
