import { normalizeGoalRuntime } from "./goalRuntimePolicy";
// Only normalize data read through the existing organization snapshot endpoint.
// A missing file or invalid ledger is not evidence of zero work.
export type LedgerStatus = "loaded" | "missing" | "invalid" | "unknown" | "legacy" | "demo";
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
  return state === "loaded" || state === "legacy" || state === "demo";
}

export function normalizeOrganizationSnapshot(value: unknown) {
  if (!record(value) || value.schema !== "console-sansheng/v1" || typeof value.demo !== "boolean") throw new Error("组织快照格式不正确");
  const arrays = ["roles","departments","stages","tasks","rejections","patrol"] as const;
  if (arrays.some(key => !Array.isArray(value[key]) || !(value[key] as unknown[]).every(record))) throw new Error("组织快照字段不完整");
  const status: LedgerStatus = value.demo ? "demo" : value.ledgerStatus === undefined ? "legacy" :
    value.ledgerStatus === "loaded" || value.ledgerStatus === "missing" || value.ledgerStatus === "invalid" ? value.ledgerStatus : "unknown";
  const observed = ledgerHasEvidence(status);
  const stages = (value.stages as Record<string, unknown>[]).map(s => ({...s,count:observed && integer(s.count) ? s.count : null}));
  return {...value,ledgerStatus:status,stages,resources:resourceSummary(value.resources),
          goalRuntime:normalizeGoalRuntime(value.demo ? undefined : value.goalRuntime,value.generatedAt),
          tasks:observed ? value.tasks : [],rejections:observed ? value.rejections : [],patrol:observed ? value.patrol : []};
}

export function unavailableOrganization(reason: string) {
  return {schema:"console-sansheng/v1",generatedAt:"",demo:false,wired:false,ledgerStatus:"unknown" as const,
          roles:[],departments:[],stages:[],tasks:[],rejections:[],patrol:[],resources:unknownResources(),goalRuntime:normalizeGoalRuntime(undefined,undefined),readError:reason};
}
