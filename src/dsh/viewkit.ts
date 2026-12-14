// Host adapter for dsh-context src/client/viewkit.ts (commit 3bf5525,
// Apache-2.0). The ViewKit shape is upstream's; event-label helpers
// belong to the context-events view (not transplanted) and return the
// empty label, locale ticking is a no-op (the console is Chinese-only).
import { fmt, fmtDuration, fmtShare, fmtTime } from './format'
import type { Translate } from './i18n'

export interface ViewKit {
  t: Translate
  fmt: typeof fmt
  fmtTime: typeof fmtTime
  fmtDuration: typeof fmtDuration
  fmtShare: typeof fmtShare
  catLabel: (key: string) => string
  eventLabel: (ev: unknown) => string
  eventAt: (ev: unknown) => string | null
  useLocaleTick(): void
}

const noopLocaleTick = (): void => {}

export function makeViewKit(t: Translate): ViewKit {
  return {
    t,
    fmt,
    fmtTime,
    fmtDuration,
    fmtShare,
    catLabel: key => t('cat.' + key),
    eventLabel: () => '',
    eventAt: () => null,
    useLocaleTick: noopLocaleTick,
  }
}
