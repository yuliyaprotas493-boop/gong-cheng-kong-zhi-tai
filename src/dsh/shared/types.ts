// Host adapter: the subset of dsh-context src/shared/types.ts (commit
// 3bf5525, Apache-2.0) that the transplanted Fleet components reference.
// Interface shapes are copied verbatim; host-only types (session
// projections, timeline records) are trimmed to the fields the copied
// code reads. See ../README.md.
export type Category = 'user' | 'inject' | 'skill' | 'assistant' | 'tool'

export interface FleetDescriptor {
  mode: 'one-shot' | 'continuable'
  label?: string
  provider?: string
  agentProvider?: string
  agentModel?: string
  agentReasoningEffort?: string
  persona?: string
}

export interface FleetMessage {
  seq: number
  time: number
  kind: 'relay' | 'mailbox' | 'settled'
  from?: string
  fromName?: string
  text: string
  clipped?: boolean
  summary?: string
  report?: string
  structured?: string
  diagnostic?: string
}

export interface FleetMemberInfo {
  name: string
  description: string
  provider?: string
  context?: 'fresh' | 'fork'
}

export interface FleetDetail {
  descriptor?: FleetDescriptor
  initialPrompt?: string
  lastReply?: { time: number; text: string }
  roster?: FleetMemberInfo[]
  messages: FleetMessage[]
  messagesTotal?: number
  truncated: boolean
}

export interface ContextPressure {
  pressureTokens?: number
  projectedTokens?: number
  contextWindow?: number
}

export interface ContextBreakdown {
  systemTokens: number
  toolsTokens: number
  messageTokens: number
}

export interface TokenUsage {
  uncachedInputTokens: number
  outputTokens: number
  cacheReadTokens: number
  cacheWriteTokens: number
}

export interface CostModelUsage {
  uncached: number
  cacheRead: number
  cacheWrite: number
  output: number
}

export interface SessionCostUsage {
  [provider: string]: { [model: string]: CostModelUsage }
}

export interface TimelineCounts {
  turns: number
  steps: number
  injects: number
  compactions: number
  prunes: number
  skills?: number
}

export interface TimelineLast {
  seq: number
  total: number
  prompt?: number
}

export interface RequestRecord {
  prompt?: number
  total: number
}

export interface TimingTotals {
  wallMs: number
  idleMs?: number
}

// Upstream ContextTimeline is the full session Snapshot; only the fields
// the copied Fleet code reads are kept here.
export interface Snapshot {
  model?: string
  reasoningEffort?: string
  contextWindow?: number
  maxOutputTokens?: number
  current: {
    system: number
    tools: number
    user: number
    inject: number
    skill: number
    assistant: number
    tool: number
    total: number
  }
  counts?: TimelineCounts
  last?: TimelineLast
  requests: RequestRecord[]
  cost?: SessionCostUsage
  timing?: TimingTotals
}

export type ContextTimeline = Snapshot
