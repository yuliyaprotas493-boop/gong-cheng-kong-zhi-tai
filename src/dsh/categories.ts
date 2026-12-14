// Host adapter for dsh-context src/client/categories.ts (commit 3bf5525,
// Apache-2.0). PartsPart and the part-anchoring helpers are copied
// verbatim. CATS upstream lists context-composition categories
// (system/tools/user/...); this console has no context-token data, so
// CATS lists the workstation functions instead and the Agent graph's
// legend/bar segments read as function colors. See README.md.
import type { Snapshot } from './shared/types'

export interface PartsPart {
  key: string
  color: string
  value: number
  raw?: number
  label?: string
  group?: string
}

export const CATS: { key: string; color: string }[] = [
  { key: '总控调度', color: 'var(--bt-ink-deepseek)' },
  { key: '首席科学家·K3', color: 'var(--bt-ink-violet)' },
  { key: '首席科学家·K3外', color: 'var(--bt-ink-cobalt)' },
  { key: '审美呈现', color: 'var(--bt-ink-rose)' },
  { key: '提示词缩减', color: 'var(--bt-ink-orange)' },
  { key: '独立审判', color: 'var(--bt-ink-red)' },
  { key: '修复验收', color: 'var(--bt-ink-green)' },
  { key: '接入移植', color: 'var(--bt-ink-cyan)' },
  { key: '工程控制台', color: 'var(--bt-ink-sky)' },
  { key: '其他职能', color: 'var(--bt-ink-gray)' },
]

export function anchoredParts(parts: PartsPart[], target: number | null): PartsPart[] {
  const sourced = parts.map(p => ({ ...p, raw: p.raw ?? p.value }))
  if (target === null || target <= 0) return sourced
  let total = 0
  for (const p of sourced) total += p.raw
  if (total <= 0) return sourced
  if (total === target) return sourced.map(p => ({ ...p, value: p.raw }))
  const scale = target / total
  return sourced.map(p => ({ ...p, value: Math.round(p.raw * scale) }))
}

// Kept for headlineOf's signature; the console never builds a context
// headline (no token data), so this only needs to typecheck upstream's
// call shape.
export function officialParts(
  current: Snapshot['current'],
  breakdown: { systemTokens: number; toolsTokens: number; messageTokens: number } | null,
): PartsPart[] {
  const system = breakdown?.systemTokens ?? current.system
  const tools = breakdown?.toolsTokens ?? current.tools
  return [
    { key: 'system', color: 'var(--color-indigo-500)', value: system },
    { key: 'tools', color: 'var(--color-amber-500)', value: tools },
    { key: 'user', color: 'var(--color-green-500)', value: current.user },
    { key: 'inject', color: 'var(--color-purple-500)', value: current.inject },
    { key: 'skill', color: 'var(--color-orange-500)', value: current.skill },
    { key: 'assistant', color: 'var(--color-blue-500)', value: current.assistant },
    { key: 'tool', color: 'var(--color-teal-500)', value: current.tool },
  ]
}
