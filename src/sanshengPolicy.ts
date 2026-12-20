import { normalizeGoalRuntime } from "./goalRuntimePolicy.ts"; // 带 .ts 扩展名：node --test 直跑 ESM 需可解析（邮箱意见P3 修 test-sansheng-policy 既有红），vite/tsc 同认
// Only normalize data read through the existing organization snapshot endpoint.
// A missing file or invalid ledger is not evidence of zero work.
export type LedgerStatus = "loaded" | "missing" | "invalid" | "unknown" | "legacy";
export type ResourceSummary = {
  state: "configured" | "unconfigured" | "unknown";
  sourceCount?: number; poolCount?: number; coolingPoolCount?: number;
  catalogFresh?: boolean; boundSeatCount?: number; agentLimit?: number; agentRouteCount?: number;
  promptVerified: false; billingVerified: false;
};
const unknownResources = (): ResourceSummary => ({state:"unknown",promptVerified:false,billingVerified:false});
const integer = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);

export function resourceSummary(value: unknown): ResourceSummary {
  if (!record(value) || (value.state !== "configured" && value.state !== "unconfigured")) return unknownResources();
  const {sourceCount,poolCount,coolingPoolCount,boundSeatCount,agentLimit,agentRouteCount,catalogFresh} = value;
  if (!integer(sourceCount) || !integer(poolCount) || !integer(coolingPoolCount) || !integer(boundSeatCount)
      || !integer(agentLimit) || !integer(agentRouteCount) || poolCount > sourceCount || coolingPoolCount > poolCount
      || boundSeatCount > 14 || agentLimit > 50 || typeof catalogFresh !== "boolean"
      || (value.state === "unconfigured") !== (sourceCount === 0)) return unknownResources();
  return {state:value.state,sourceCount,poolCount,coolingPoolCount,boundSeatCount,agentLimit,agentRouteCount,catalogFresh,
          promptVerified:false,billingVerified:false};
}

export function ledgerHasEvidence(state: LedgerStatus | undefined): boolean {
  return state === "loaded" || state === "legacy";
}

export function normalizeOrganizationSnapshot(value: unknown) {
  if (!record(value) || value.schema !== "console-sansheng/v1") throw new Error("数据格式不正确");
  const arrays = ["roles","departments","stages","tasks","rejections","patrol"] as const;
  if (arrays.some(key => !Array.isArray(value[key]) || !(value[key] as unknown[]).every(record))) throw new Error("数据不完整");
  const status: LedgerStatus = value.ledgerStatus === undefined ? "legacy" :
    value.ledgerStatus === "loaded" || value.ledgerStatus === "missing" || value.ledgerStatus === "invalid" ? value.ledgerStatus : "unknown";
  const observed = ledgerHasEvidence(status);
  const stages = (value.stages as Record<string, unknown>[]).map(s => ({...s,count:observed && integer(s.count) ? s.count : null}));
  return {...value,ledgerStatus:status,stages,resources:resourceSummary(value.resources),
          goalRuntime:normalizeGoalRuntime(value.goalRuntime,value.generatedAt),
          tasks:observed ? value.tasks : [],rejections:observed ? value.rejections : [],patrol:observed ? value.patrol : []};
}

export function unavailableOrganization(reason: string) {
  return {schema:"console-sansheng/v1",generatedAt:"",wired:false,ledgerStatus:"unknown" as const,
          roles:[],departments:[],stages:[],tasks:[],rejections:[],patrol:[],resources:unknownResources(),goalRuntime:normalizeGoalRuntime(undefined,undefined),readError:reason};
}

// sansheng-live 过期判定（邮箱意见P2 条目16，P4 对齐周期）：阈值与后端
// sansheng.py STALE_AFTER_SEC=600 同口径（生产周期 120s 的 5 倍），
// 快照自带 staleAfterSec 时以快照为准但封顶 600（刑部审条件3：快照
// 阈值异常写大不得掩盖 stale，后端 600 为权威上限；旧快照写 1800
// 同样被封顶）。过期只标 stale 不丢数据，generatedAt 读不到或
// 在未来同样标 stale（没法判新鲜不冒充现况）。
export const SANSHENG_STALE_AFTER_SEC = 600;
export function sanshengStale(generatedAt: unknown, staleAfterSec: unknown, nowMs: number) {
  const limit = typeof staleAfterSec === "number" && staleAfterSec > 0 ? Math.min(staleAfterSec, SANSHENG_STALE_AFTER_SEC) : SANSHENG_STALE_AFTER_SEC;
  const genMs = typeof generatedAt === "string" ? Date.parse(generatedAt) : NaN;
  if (!Number.isFinite(genMs)) return {stale:true, staleReason:"generatedAt 读不到，没法判新鲜"};
  const ageSec = Math.round((nowMs - genMs) / 1000);
  if (ageSec < -5) return {stale:true, staleReason:`generatedAt 在未来 ${-ageSec} 秒，时间对不上`};
  if (ageSec > limit) return {stale:true, staleReason:`${ageSec} 秒没更新（超过 ${limit} 秒）`};
  return {stale:false, staleReason:""};
}
