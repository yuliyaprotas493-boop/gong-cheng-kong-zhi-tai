// Host adapter for dsh-context src/client/services.ts (commit 3bf5525,
// Apache-2.0). Upstream services.ts is the DeepSeek Harness host bridge
// (session projections, locale, navigation). This console feeds the
// Fleet components from its own comms log / task pool instead, so only
// the pure narrowing helpers the copied code calls are kept — asRecord
// and numOf verbatim, the projection parsers returning null because no
// host projection data exists here. See README.md.
import type {
ContextBreakdown,
ContextPressure,
ContextTimeline,
TimingTotals,
TokenUsage,
} from './shared/types'

export function asRecord(value: unknown): Record<string, unknown> | null {
  if (value === null || value === undefined || typeof value !== 'object') return null
  return value as Record<string, unknown>
}

export function numOf(value: unknown): number {
  return typeof value === 'number' && Number.isFinite(value) ? value : 0
}

export function timelineOf(_value: unknown): ContextTimeline | null {
  return null
}

export function contextPressureOf(_value: unknown): ContextPressure | null {
  return null
}

export function contextBreakdownOf(_value: unknown): ContextBreakdown | null {
  return null
}

export function tokenUsageOf(_value: unknown): TokenUsage | null {
  return null
}

export function activeMsOf(timing: TimingTotals | null | undefined): number {
  return timing !== null && timing !== undefined && Number.isFinite(timing.wallMs) && timing.wallMs > 0
    ? timing.wallMs
    : 0
}

export interface LocaleService {
  getLocale?: () => { active: string }
  subscribe?: (fn: () => void) => () => void
}

export interface ClientCtx {
  get(name: string): unknown
  locale: LocaleService
}

export interface SessionStandardProps {
  sessionId?: string
  [key: string]: unknown
}
