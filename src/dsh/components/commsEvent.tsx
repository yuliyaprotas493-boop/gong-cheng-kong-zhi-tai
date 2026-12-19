// Copied from dsh-context (https://github.com/bowenliang123/dsh-context),
// src/client/components/commsEvent.tsx, commit 3bf5525, version 0.78.2.
// Apache License 2.0 — see ../LICENSE and ../README.md for the exact
// adaptation log (host-API import substitutions and data-layer wiring).
import { useEffect, useRef, type ReactElement, type ReactNode } from 'react'
import { StateDot } from '../host-primitives'
import { IconPanelLeftOutlineRegular, IconRightUpOutlineRegular } from '../host-primitives'
import { fromPartyOf, previewOf, settledToneOf, type CommsAgent } from '../commsModel'
import { settledVariantOf, type CommsRow } from '../fleetDetail'
import { fmtDateTime, fmtTime } from '../format'
import { IconChevronDown, IconChevronUp, IconClose } from '../primitives'
import { scrollIntoViewIfPossible } from '../revealScroll'
import type { ViewKit } from '../viewkit'
import type { FleetMessage } from '../shared/types'
import { AgentAvatar, channelStyle, roleTextOf } from './commsAgent'
import { jsonOf, type RichKit } from './richText'

export interface CommsEventProps {
  row: CommsRow
  agentOf: (party: string) => CommsAgent
  open: boolean
  onToggle: () => void
  full: FleetMessage | null
  children?: ReactNode
  t: ViewKit['t']
}

function detailIdOf(key: string): string {
  return 'lc-comms-detail-' + key.replace(/[^a-zA-Z0-9_-]+/g, '-')
}

export function CommsEvent(props: CommsEventProps): ReactElement {
  const { row, t } = props
  const from = props.agentOf(fromPartyOf(row))
  const to = props.agentOf(row.to)
  const fromRole = roleTextOf(from, t)
  const toRole = roleTextOf(to, t)
  const summary = row.kind === 'settled' ? row.summary ?? row.text : undefined
  const variant = summary !== undefined ? settledVariantOf(summary) : null
  const tone = settledToneOf(variant)
  const short = variant !== null ? t(`fleet.settledShort.${variant}`) : summary ?? ''
  const preview = row.kind === 'settled'
    ? row.report !== undefined ? previewOf(row.report) : ''
    : previewOf(props.full?.text ?? row.text)
  const kindClass = `lc-comms-kind-${row.kind}` + (variant !== null ? ` lc-comms-tone-${tone}` : '')
  const itemRef = useRef<HTMLLIElement | null>(null)

  useEffect(() => {
    if (!props.open) return
    scrollIntoViewIfPossible(itemRef.current, { block: 'nearest', behavior: 'smooth' })
  }, [props.open])

  return (
    <li
      ref={itemRef}
      className={`lc-comms-event ${kindClass}` + (props.open ? ' lc-comms-event-open' : '')}
      style={channelStyle(from.hue, to.hue)}
      data-comms-key={row.key}
      data-kind={row.kind}
    >
      <button
        type="button"
        className="lc-comms-hit"
        style={{ minHeight: 44, minWidth: 44 }}
        aria-expanded={props.open}
        aria-controls={props.open ? detailIdOf(row.key) : undefined}
        onClick={props.onToggle}
      >
        <span className="lc-comms-event-head">
          <time className="lc-comms-time" dateTime={Number.isFinite(row.time) && row.time > 0 ? new Date(row.time).toISOString() : undefined}>{fmtTime(row.time)}</time>
          <span className="lc-comms-flow">
            <span className="lc-comms-party">
              <AgentAvatar agent={from} t={t} />
              <span className="lc-comms-party-name" title={from.name}>{from.name}</span>
              {fromRole !== '' ? <span className="lc-comms-role">{fromRole}</span> : null}
            </span>
            <span className="lc-comms-arrow" aria-hidden="true">{row.kind === 'settled' ? '⇢' : '→'}</span>
            <span className="lc-comms-party">
              <AgentAvatar agent={to} t={t} />
              <span className="lc-comms-party-name" title={to.name}>{to.name}</span>
              {toRole !== '' ? <span className="lc-comms-role">{toRole}</span> : null}
            </span>
          </span>
          <span className="lc-comms-kind">
            {variant !== null ? <StateDot state={tone} size={8} /> : null}
            {t(`fleet.kind.${row.kind}`)}
          </span>
          <span className="lc-comms-chev" aria-hidden="true">
            {props.open ? <IconChevronUp size={12} /> : <IconChevronDown size={12} />}
          </span>
        </span>
        <span className="lc-comms-preview">
          {row.kind === 'settled'
            ? <span className={`lc-comms-outcome lc-comms-tone-${tone}`}>{short}</span>
            : null}
          {preview !== '' ? <span className="lc-comms-preview-text" title={preview} style={{ overflowWrap: 'anywhere' }}>{preview}</span> : null}
        </span>
      </button>
      {props.open ? props.children : null}
    </li>
  )
}

export interface CommsEventDetailProps {
  row: CommsRow
  agentOf: (party: string) => CommsAgent
  full: FleetMessage | null
  fullPending: boolean
  pinnedId: string | null
  onSelect: (id: string) => void
  onOpen: (id: string) => void
  onEnter: (id: string) => void
  onClose: () => void
  rich: RichKit
  t: ViewKit['t']
}

export function CommsEventDetail(props: CommsEventDetailProps): ReactElement {
  const { row, t } = props
  const from = props.agentOf(fromPartyOf(row))
  const to = props.agentOf(row.to)
  const resolvedSummary = props.full?.summary ?? row.summary
  const resolvedVariant = resolvedSummary !== undefined ? settledVariantOf(resolvedSummary) : null
  const resolvedTone = settledToneOf(resolvedVariant)
  const settledBody = props.full?.report ?? row.report ?? ''
  const body = row.kind === 'settled'
    ? settledBody !== '' ? settledBody : resolvedSummary === undefined ? props.full?.text ?? row.text : ''
    : props.full?.text ?? row.text
  const structured = props.full?.structured ?? row.structured
  const diagnostic = props.full?.diagnostic ?? row.diagnostic
  const copyText = body !== '' ? body : (resolvedSummary ?? row.text)
  const stillClipped = props.full !== null && props.full.clipped === true
  const excerptOnly = row.clipped === true && !props.fullPending && (props.full === null || stillClipped)
  const loadingNote = props.fullPending
    ? t('fleet.comms.detail.loading')
    : excerptOnly ? t('fleet.comms.detail.excerptOnly') : null
  const people = from.id === to.id ? [from] : [from, to]
  const kindClass = `lc-comms-kind-${row.kind}` + (resolvedVariant !== null ? ` lc-comms-tone-${resolvedTone}` : '')

  // 关闭回焦兜底（刑部条件4a）：触发行被刷新卸载/禁用/隐藏时 focus() 静默失败、焦点落 body；
  // 先判 isConnected、聚焦后验 activeElement，失效落通讯卡标题（补 tabIndex=-1）或卡内第一个可聚焦元素，
  // 卡也已卸载时落全页通讯卡标题/可聚焦元素，总之不落 body。Esc 与关闭钮共用。
  const closeAndRefocus = (fromEl: HTMLElement): void => {
    const hit = fromEl.closest('li')?.querySelector<HTMLElement>('.lc-comms-hit') ?? null
    const card = fromEl.closest('.lc-comms')
    const fallback = (): void => {
      const root: ParentNode = card?.isConnected ? card : document
      const next = root.querySelector<HTMLElement>('.lc-card-title-text, button:not([disabled]), input:not([disabled]), a[href], [tabindex="-1"]')
      if (next === null) return
      if (!next.matches('button, input, a, [tabindex]')) next.tabIndex = -1
      next.focus()
    }
    props.onClose()
    if (hit?.isConnected) { hit.focus(); if (document.activeElement !== hit) fallback() } else fallback()
    // 关闭同批刷新若随后卸载已聚焦行，焦点掉 body；下一帧只在掉 body 时补落兜底，不抢用户已移走的焦点。
    requestAnimationFrame(() => { if (document.activeElement === document.body) fallback() })
  }

  return (
    <div
      className={`lc-comms-detail ${kindClass}`}
      id={detailIdOf(row.key)}
      onKeyDown={(ev) => {
        if (ev.key !== 'Escape' || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return
        ev.preventDefault(); ev.stopPropagation()
        closeAndRefocus(ev.currentTarget)
      }}
      style={channelStyle(from.hue, to.hue)}
    >
      <div className="lc-comms-detail-meta">
        <span className="lc-agents-badge">{t(`fleet.kind.${row.kind}`)}</span>
        <time className="lc-comms-detail-time" dateTime={Number.isFinite(row.time) && row.time > 0 ? new Date(row.time).toISOString() : undefined}>{fmtDateTime(row.time)}</time>
        <span className="lc-comms-detail-log" title={t('fleet.comms.detail.originTip')}>
          {t('fleet.comms.detail.log', { name: to.name })}
        </span>
        <span className="lc-comms-detail-seq">{t('fleet.comms.detail.seq', { n: row.seq })}</span>
        <span className="lc-comms-detail-actions">
          <props.rich.RichCopy text={copyText} />
          <button
            type="button"
            className="lc-inspector-btn lc-comms-detail-close"
            style={{ minHeight: 44, minWidth: 44, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}
            title={t('fleet.collapse')}
            aria-label={t('fleet.collapse')}
            onClick={(ev) => { closeAndRefocus(ev.currentTarget) }}
          >
            <IconClose size={11} />
          </button>
        </span>
      </div>

      {row.kind === 'settled' ? (
        <div className="lc-comms-detail-note">{t('fleet.comms.detail.settledNote')}</div>
      ) : null}

      {resolvedVariant !== null ? (
        <div className={`lc-comms-outcome lc-comms-tone-${resolvedTone}`}>
          <StateDot state={resolvedTone} size={10} />
          <b>{t(`fleet.settled.${resolvedVariant}`)}</b>
        </div>
      ) : resolvedSummary !== undefined ? (
        <div className="lc-comms-outcome">{resolvedSummary}</div>
      ) : null}

      {loadingNote !== null ? <div className="lc-comms-detail-loading" role="status" aria-live="polite" style={{ overflowWrap: 'anywhere' }}>{loadingNote}</div> : null}

      <div className="lc-comms-detail-body">
        {body !== ''
          ? <props.rich.RichText text={body} mode="md" />
          : <div className="lc-comms-detail-empty">
            {t(row.kind === 'settled' ? 'fleet.comms.detail.noReport' : 'fleet.comms.detail.noBody')}
          </div>}
      </div>

      {structured !== undefined ? (
        <section className="lc-comms-detail-section">
          <div className="lc-comms-detail-caption">{t('fleet.comms.detail.structured')}</div>
          <props.rich.RichText text={structured} mode={jsonOf(structured) !== null ? 'json' : 'md'} />
        </section>
      ) : null}

      {diagnostic !== undefined ? (
        <section className="lc-comms-detail-section">
          <div className="lc-comms-detail-caption">{t('fleet.comms.detail.diagnostic')}</div>
          <pre className="lc-comms-detail-diagnostic">{diagnostic}</pre>
        </section>
      ) : null}

      <section className="lc-comms-detail-section">
        <div className="lc-comms-detail-caption">{t('fleet.comms.detail.participants')}</div>
        <div className="lc-comms-people">
          {people.map((person) => {
            const role = roleTextOf(person, t)
            return (
              <div className="lc-comms-person" key={person.id}>
                <AgentAvatar agent={person} size="lg" t={t} />
                <div className="lc-comms-person-main">
                  <div className="lc-comms-person-name">
                    <b title={person.name} style={{ minWidth: 0, overflowWrap: 'anywhere' }}>{person.name}</b>
                    {role !== '' ? <span className="lc-agents-badge">{role}</span> : null}
                    {person.self ? <span className="lc-agents-badge">{t('agents.self')}</span> : null}
                  </div>
                  {person.description !== undefined && person.description !== '' ? (
                    <div className="lc-comms-person-desc" title={person.description}>{person.description}</div>
                  ) : null}
                </div>
                <span className="lc-comms-person-actions">
                  {!person.self && person.role !== 'other' ? (
                    <button
                      type="button"
                      className={'lc-inspector-btn' + (props.pinnedId === person.id ? ' lc-comms-person-pin-on' : '')}
                      style={{ minHeight: 44, minWidth: 44 }}
                      aria-pressed={props.pinnedId === person.id}
                      title={t(props.pinnedId === person.id ? 'fleet.comms.detail.unfilter' : 'fleet.comms.detail.filter')}
                      onClick={() => { props.onSelect(person.id) }}
                    >
                      {t(props.pinnedId === person.id ? 'fleet.comms.detail.unfilter' : 'fleet.comms.detail.filter')}
                    </button>
                  ) : null}
                  {!person.self && person.role !== 'other' ? (
                    <>
                      <button
                        type="button"
                        className="lc-inspector-btn"
                        style={{ minHeight: 44, minWidth: 44, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}
                        title={t('fleet.openSidebar')}
                        aria-label={t('fleet.openSidebar')}
                        onClick={() => { props.onOpen(person.id) }}
                      >
                        <IconPanelLeftOutlineRegular size={11} />
                      </button>
                      <button
                        type="button"
                        className="lc-inspector-btn"
                        style={{ minHeight: 44, minWidth: 44, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}
                        title={t('fleet.open')}
                        aria-label={t('fleet.open')}
                        onClick={() => { props.onEnter(person.id) }}
                      >
                        <IconRightUpOutlineRegular size={11} />
                      </button>
                    </>
                  ) : null}
                </span>
              </div>
            )
          })}
        </div>
      </section>
    </div>
  )
}
