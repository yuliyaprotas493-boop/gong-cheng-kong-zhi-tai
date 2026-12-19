// Copied from dsh-context (https://github.com/bowenliang123/dsh-context),
// src/client/components/section.tsx, commit 3bf5525, version 0.78.2.
// Apache License 2.0 — see ../LICENSE and ../README.md for the exact
// adaptation log (host-API import substitutions and data-layer wiring).
import type { ReactElement, ReactNode } from 'react'

export function Section(props: {
  label: string
  labelClass?: string
  foldHead?: boolean
  headNote?: string
  count?: number
  actions?: ReactNode
  meta?: ReactNode
  children: ReactNode
}): ReactElement {
  const right = props.actions !== undefined || props.meta !== undefined
  return (
    <div className="lc-ts-card">
      <div className={'lc-ts-card-head' + (props.foldHead === true ? ' lc-ts-card-head-wrap' : '')}>
        <b className={props.labelClass} title={props.label} style={{ minWidth: 0, overflowWrap: 'anywhere' }}>{props.label}</b>
        {props.headNote ? <span className="lc-ts-card-head-note" title={props.headNote}>{props.headNote}</span> : null}
        {right ? <span className="lc-ts-card-right">{props.meta}{props.actions}</span> : null}
        {props.count !== undefined ? <span className="lc-ts-card-count" aria-label={`${props.label} ${props.count}`}>{props.count}</span> : null}
      </div>
      {props.children}
    </div>
  )
}
