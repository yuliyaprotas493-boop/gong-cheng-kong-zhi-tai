// Adapted from dsh-context src/client/i18n.ts (commit 3bf5525,
// Apache-2.0): the Translate type and the verbatim Chinese dictionary.
// makeTranslate is the console's lookup (dictionary + caller overrides
// for the labels whose data semantics differ here; see adapter.tsx).
import { DICT_ZH } from './i18nZh'

export type Translate = (key: string, params?: Record<string, string | number>) => string

export { DICT_ZH, type DictKey } from './i18nZh'

export function makeTranslate(overrides: Record<string, string> = {}): Translate {
  return (key, params) => {
    const template = overrides[key] ?? (DICT_ZH as Record<string, string>)[key] ?? key
    if (params === undefined) return template
    return template.replace(/\{(\w+)\}/g, (whole, name: string) =>
      params[name] !== undefined ? String(params[name]) : whole,
    )
  }
}
