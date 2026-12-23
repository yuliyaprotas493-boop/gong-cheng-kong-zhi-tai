// Redacted goal status from the existing organization snapshot, never a live-agent claim.
const phases = ["ready", "waiting", "blocked", "deadline_reached", "waiting_user_acceptance", "user_accepted", "completed", "cancelled", "failed", "paused", "authorization_changed"] as const;
const states = ["ready", "ready_finalize", "ready_recover", "accepted", "review_required", "review_rejected", "requires_recheck", "reconciliation_required", "approval_or_ancestor", "resource_backoff", "goal_expired", "goal_dispatch_limit", "goal_not_active", "goal_or_dependency_unverified", "failed", "paused", "cancelled"] as const;
export type GoalPhase = typeof phases[number];
export type StepState = typeof states[number];
export type GoalRuntime = { state: "loaded" | "unconfigured" | "missing" | "invalid" | "unknown" | "stale"; goals: {
  id: string; phase: GoalPhase; dispatchCount: number | null; maxDispatches: number | null;
  steps: { id: string; key: string; seat: string; state: StepState; deliveryRecorded: boolean }[];
}[] };
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const token = (v: unknown): v is string => typeof v === "string" && /^[A-Za-z0-9_.-]{1,100}$/.test(v);
const integer = (v: unknown): v is number => typeof v === "number" && Number.isSafeInteger(v) && v >= 0;
const includes = <T extends string>(values: readonly T[], v: unknown): v is T => typeof v === "string" && values.includes(v as T);
export function normalizeGoalRuntime(value: unknown, generatedAt: unknown, now = Date.now()): GoalRuntime {
  const empty = (state: GoalRuntime["state"]): GoalRuntime => ({ state, goals: [] });
  if (value === undefined) return empty("unknown");
  if (!record(value) || !Array.isArray(value.goals)) return empty("invalid");
  if (value.state === "unconfigured" || value.state === "missing" || value.state === "invalid") return empty(value.state);
  if (value.state !== "loaded" || value.goals.length > 100) return empty("invalid");
  const time = typeof generatedAt === "string" ? Date.parse(generatedAt) : NaN;
  if (!Number.isFinite(time) || now - time > 300000 || time - now > 60000) return empty("stale");
  const goals: GoalRuntime["goals"] = [];
  const ids = new Set<string>();
  for (const row of value.goals) {
    if (!record(row) || !token(row.id) || ids.has(row.id) || !includes(phases, row.phase) || !Array.isArray(row.steps) || row.steps.length > 100) return empty("invalid");
    const {id, phase, dispatchCount, maxDispatches} = row;
    if (phase === "authorization_changed") {
      if (dispatchCount !== null || maxDispatches !== null || row.steps.length) return empty("invalid");
    } else if (!integer(dispatchCount) || !integer(maxDispatches) || maxDispatches < 1 || maxDispatches > 10000 || dispatchCount > maxDispatches) return empty("invalid");
    const steps: GoalRuntime["goals"][number]["steps"] = [];
    const stepIds = new Set<string>();
    for (const step of row.steps) {
      if (!record(step) || !token(step.id) || stepIds.has(step.id) || !token(step.key) || !token(step.seat) || !includes(states, step.state) || typeof step.deliveryRecorded !== "boolean") return empty("invalid");
      stepIds.add(step.id);
      steps.push({id: step.id, key: step.key, seat: step.seat, state: step.state, deliveryRecorded: step.state === "accepted" && step.deliveryRecorded});
    }
    ids.add(id);
    goals.push({id, phase, dispatchCount: integer(dispatchCount) ? dispatchCount : null, maxDispatches: integer(maxDispatches) ? maxDispatches : null, steps});
  }
  return { state: "loaded", goals };
}
