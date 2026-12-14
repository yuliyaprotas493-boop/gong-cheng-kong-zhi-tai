// Host adapter for dsh-context src/client/cost.ts (commit 3bf5525,
// Apache-2.0). Upstream prices sessions from a model price book; this
// console has no per-agent token/cost data and must not invent any, so
// estimates return null (the copied summary/graph then omit cost chips,
// exactly as upstream does when no price is known). formatCost is
// verbatim. See README.md.
import type { SessionCostUsage } from './shared/types'
import type { LocaleService } from './services'

export type CostCurrency = 'usd' | 'cny'

export interface ModelBook {
  prices: Record<string, unknown>
}

export function estimateSessionCost(
  _usage: SessionCostUsage | null | undefined,
  _book: ModelBook | null | undefined,
  _currency: CostCurrency,
): number | null {
  return null
}

export function billedTokensOf(usage: SessionCostUsage | null | undefined): number {
  if (usage === null || usage === undefined) return 0
  let total = 0
  for (const provider of Object.keys(usage)) {
    const models = usage[provider]
    if (models === undefined) continue
    for (const model of Object.keys(models)) {
      const bucket = models[model]
      if (bucket === undefined) continue
      total += bucket.uncached + bucket.cacheRead + bucket.cacheWrite + bucket.output
    }
  }
  return total
}

export function mergeCostUsage(
  ...usages: (SessionCostUsage | null | undefined)[]
): SessionCostUsage | null {
  const out: SessionCostUsage = {}
  let any = false
  for (const usage of usages) {
    if (usage === null || usage === undefined) continue
    for (const [provider, models] of Object.entries(usage)) {
      const target = out[provider] ?? (out[provider] = {})
      for (const [model, bucket] of Object.entries(models)) {
        const cur = target[model] ?? (target[model] = { uncached: 0, cacheRead: 0, cacheWrite: 0, output: 0 })
        cur.uncached += bucket.uncached
        cur.cacheRead += bucket.cacheRead
        cur.cacheWrite += bucket.cacheWrite
        cur.output += bucket.output
        any = true
      }
    }
  }
  return any ? out : null
}

export function formatCost(amount: number, currency: CostCurrency): string {
  const symbol = currency === 'cny' ? '¥' : '$'
  return symbol + (amount >= 1 ? amount.toFixed(2) : amount.toPrecision(2))
}

export function displayCurrencyOf(locale: LocaleService): CostCurrency {
  return typeof locale.getLocale === 'function' && locale.getLocale().active === 'zh' ? 'cny' : 'usd'
}
