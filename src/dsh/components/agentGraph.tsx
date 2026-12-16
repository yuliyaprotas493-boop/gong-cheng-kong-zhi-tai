// Copied from dsh-context (https://github.com/bowenliang123/dsh-context),
// src/client/components/agentGraph.tsx, commit 3bf5525, version 0.78.2.
// Apache License 2.0 — see ../LICENSE and ../README.md for the exact
// adaptation log (host-API import substitutions and data-layer wiring).
import { useEffect, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactElement } from 'react'
import { IconWorkspaceTreeOutlineRegular, StateDot } from '../host-primitives'
import { CATS } from '../categories'
import { containHorizontalOverscroll } from '../overscroll'
import { scrollIntoViewIfPossible } from '../revealScroll'
import type { ViewKit } from '../viewkit'
import { teammateNameOf, teamMemberOf, type FleetTeam } from '../fleetTeam'
import type { AgentForest, AgentNode } from '../agentTree'
import {
BRAND_HUE,
barSegments,
familyHue,
fmtDurationCompact,
layoutForest,
lineageOf,
} from '../agentTree'
import { memberStyle } from './memberBoard'

export interface AgentGraphProps {
  forest: AgentForest | null
  team: FleetTeam | null
  pinnedId?: string | null
  hoverId?: string | null
  focusId?: string | null
  onHover?: (id: string | null) => void
  onSelect?: (id: string) => void
  onOpen?: (id: string) => void
  kit: ViewKit
}

const STAGGER_CAP = 8
const STAGE_H = 560

function linkPath(x1: number, y1: number, x2: number, y2: number): string {
  const k = Math.min(96, Math.max(24, (y2 - y1) * 0.5))
  return `M ${x1} ${y1} C ${x1} ${y1 + k}, ${x2} ${y2 - k}, ${x2} ${y2}`
}

export function AgentGraph(props: AgentGraphProps): ReactElement | null {
    const { t, fmt, catLabel } = props.kit
    const forest = props.forest
    const team = props.team
    const members = team?.members ?? []

    const [internalHover, setInternalHover] = useState<string | null>(null)
    const [showAll, setShowAll] = useState(false)
    const hoverId = props.hoverId !== undefined ? props.hoverId : internalHover
    const focusId = hoverId ?? props.focusId ?? props.pinnedId ?? null
    const onHover = props.onHover ?? setInternalHover

    const stageRef = useRef<HTMLDivElement | null>(null)
    const heardFocus = props.focusId ?? null
    useEffect(() => {
      if (heardFocus === null) return
      /* v8 ignore next 1 */
      const card = stageRef.current?.querySelector<HTMLElement>(`[data-agent="${CSS.escape(heardFocus)}"]`) ?? null
      scrollIntoViewIfPossible(card, { block: 'center', behavior: 'smooth' })
    }, [heardFocus])
    const [stageWidth, setStageWidth] = useState(0)
    const [stageHeight, setStageHeight] = useState(0)
    useEffect(() => {
      /* v8 ignore start */
      const el = stageRef.current
      if (el === null || typeof ResizeObserver !== 'function') return
      const observer = new ResizeObserver(([entry]) => {
        if (entry === undefined) return
        setStageWidth(entry.contentRect.width)
        if (!showAll) setStageHeight(entry.contentRect.height)
      })
      observer.observe(el)
      return () => { observer.disconnect() }
      /* v8 ignore stop */
    }, [showAll])
    useEffect(() => {
      const el = stageRef.current
      /* v8 ignore next 1 */
      if (el === null) return
      return containHorizontalOverscroll(el)
    }, [])

    const layout = useMemo(() => (forest !== null ? layoutForest(forest, stageWidth) : null), [forest, stageWidth])

    const pointById = useMemo(() => new Map(layout?.points.map(p => [p.id, p]) ?? []), [layout])
    if (forest === null || layout === null) return null
    const tallFamily = layout.height > STAGE_H
    const overflowsStage = showAll || (tallFamily && layout.height > stageHeight)
    const hueOf = (node: AgentNode): string => {
      const member = teamMemberOf(team, node.id)
      return member?.role === 'lead' ? BRAND_HUE
        : member !== null ? familyHue(members.indexOf(member))
          : node.isCurrent ? BRAND_HUE : familyHue(node.family)
    }
    const hues = new Map(forest.nodes.map(node => [node.id, hueOf(node)]))
    const pinnedId = props.pinnedId ?? null
    const runningCount = forest.nodes.filter(n => n.running).length
    let totalTokens = 0
    for (const n of forest.nodes) totalTokens += n.head !== null ? n.head.tokens : 0

    const lit = lineageOf(forest, focusId)
    const inspected = forest.nodes.find(node => node.id === pinnedId) ?? null

    const open = (id: string): void => {
      props.onOpen?.(id)
    }
    const select = props.onSelect
    const keyOpen = (id: string) => (ev: KeyboardEvent) => {
      if (ev.key !== 'Enter' && ev.key !== ' ') return
      ev.preventDefault()
      if (select !== undefined) select(id)
      else open(id)
    }


    return (
      <div className="lc-card lc-agents">
        <div className="lc-card-title">
          <span className="lc-card-title-text">
            <IconWorkspaceTreeOutlineRegular size={14} />
            {t('agents.title')}
          </span>
          <span className="lc-card-sub">{t(select !== undefined ? 'agents.subSelect' : 'agents.sub')}</span>
        </div>

        <div className="lc-agents-chips">
          <span className="lc-agents-chip">{t('agents.chip.count', { n: forest.nodes.length })}</span>
          <span className={'lc-agents-chip' + (runningCount > 0 ? ' lc-agents-chip-on' : '')}>
            {t('agents.chip.running', { n: runningCount })}
          </span>
          {totalTokens > 0
            ? <span className="lc-agents-chip">{t('agents.chip.tokens', { n: fmt(totalTokens) })}</span>
            : null}
          {team !== null
            ? (
              <span className="lc-agents-chip lc-agents-chip-team">
                {t('fleet.teamChip', { m: team.members.length, n: team.tasks.length })}
              </span>
            )
            : null}
          {overflowsStage
            ? (
              <button
                type="button"
                className="lc-agents-chip lc-agents-toggle"
                aria-expanded={showAll}
                onClick={() => { setShowAll(v => !v) }}
              >
                {t(showAll ? 'agents.showLess' : 'agents.showAll')}
              </button>
            )
            : null}
        </div>

        <div className="lc-agents-legend">
          {CATS.map(c => (
            <span key={c.key} className="lc-agents-legend-item">
              <i style={{ background: c.color }} />
              {catLabel(c.key)}
            </span>
          ))}
          <span className="lc-agents-legend-item">
            <i className="lc-agents-legend-free" />
            {t('agents.legend.free')}
          </span>
          <span className="lc-agents-legend-item">
            <i className="lc-agents-legend-edge" />
            {t('agents.running')}
          </span>
        </div>

        <div className="lc-agents-split">
          <div className="lc-agents-main">
            <div className={'lc-agents-stage' + (tallFamily ? ' lc-agents-stage-tall' : '') + (showAll ? ' lc-agents-stage-all' : '')} ref={stageRef}>
              <div
                className={'lc-agents-canvas' + (lit !== null ? ' lc-agents-focus' : '')}
                style={{ width: layout.width, height: layout.height }}
              >
                <svg
                  className="lc-agents-links"
                  width={layout.width}
                  height={layout.height}
                  viewBox={`0 0 ${layout.width} ${layout.height}`}
                >
                  {layout.links.map((link) => {
                    const d = linkPath(link.x1, link.y1, link.x2, link.y2)
                    const on = lit !== null && lit.has(link.to)
                    const color = hues.get(link.to)
                    return (
                      <g key={link.to} className={on ? 'lc-agents-on' : undefined}>
                        <path
                          className={'lc-agents-link stroke-[1.5px]' + (link.running ? ' lc-agents-link-live' : '')}
                          d={d}
                          stroke={color}
                          fill="none"
                        />
                        {link.running
                          ? <path className="lc-agents-flow animate-lc-agent-flow fill-none stroke-2" d={d} stroke={color} />
                          : null}
                        <circle className="lc-agents-joint" cx={link.x1} cy={link.y1} r={2} fill={color} />
                        <circle className="lc-agents-joint" cx={link.x2} cy={link.y2} r={3} fill={color} />
                      </g>
                    )
                  })}
                </svg>
                {forest.nodes.map((node, index) => {
                  const point = pointById.get(node.id)
                  /* v8 ignore next 2 */
                  if (point === undefined) return null
                  return (
                    <AgentCard
                      key={node.id}
                      node={node}
                      x={point.x}
                      y={point.y}
                      width={layout.cardW}
                      hue={hueOf(node)}
                      index={index}
                      hovered={focusId === node.id}
                      on={lit !== null && lit.has(node.id)}
                      pinned={pinnedId === node.id}
                      onHover={onHover}
                      onOpen={open}
                      onSelect={select}
                      onKeyOpen={keyOpen(node.id)}
                      memberName={teammateNameOf(team, node)}
                      t={t}
                      fmt={fmt}
                    />
                  )
                })}
              </div>
            </div>

            {inspected && <section className="lc-agents-selection" aria-label="协作成员详情">
              <div className="lc-agents-selection-head"><span className="lc-agents-selection-mark" aria-hidden="true"/><div className="lc-agents-selection-name"><strong>{teammateNameOf(team, inspected) ?? inspected.label}</strong><span>{inspected.label}</span></div>{props.onOpen && <button type="button" onClick={()=>open(inspected.id)}>打开会话 ›</button>}</div>
              <div className="lc-agents-selection-meta"><span>记录状态</span><b>{inspected.running?"运行记录":inspected.completed?"完成记录":"未记录运行或完成"}</b><span>相关记录</span><b>{fmt(inspected.requests)} 条</b><span>活跃跨度</span><b>{inspected.durationMs!==null?fmtDurationCompact(inspected.durationMs):"未知"}</b><span>上级关系</span><b>{inspected.parentId?forest.nodes.find(n=>n.id===inspected.parentId)?.label??"上级未读到":"未记录上级"}</b></div>
              <p>只展示当前图的记录关系，不推断授权、真实在线或模型调用。</p>
            </section>}
            {forest.solo ? <div className="lc-empty lc-agents-solo">{t('agents.solo')}</div> : null}
          </div>

        </div>
      </div>
    )
}

interface CardProps {
  node: AgentNode
  x: number
  y: number
  width: number
  hue: string
  index: number
  hovered: boolean
  on: boolean
  pinned: boolean
  onHover: (id: string | null) => void
  onOpen: (id: string) => void
  onSelect?: (id: string) => void
  onKeyOpen: (ev: KeyboardEvent) => void
  memberName?: string
  t: ViewKit['t']
  fmt: ViewKit['fmt']
}

function AgentCard(props: CardProps): ReactElement {
  const { node, x, y, width } = props
  const pct = node.head !== null ? node.head.pct : null
  const segs = node.head !== null ? barSegments(node.head.parts, pct, props.hue) : []
  const metricBits: string[] = []
  if (node.requests > 0) metricBits.push(`${props.fmt(node.requests)} 条记录`)
  const meta: string[] = []
  if (node.durationMs !== null) meta.push(`活跃跨度 ${fmtDurationCompact(node.durationMs)}`)
  const selectable = props.onSelect !== undefined
  const cls = 'lc-agent-card animate-lc-agent-in motion-reduce:animate-none'
    + (node.isCurrent ? ' lc-agent-self' : '')
    + (props.hovered ? ' lc-agent-hover' : '')
    + (props.on ? ' lc-agent-on' : '')
    + (props.pinned ? ' lc-agent-pinned' : '')
    + (selectable || !node.isCurrent ? ' lc-agent-clickable' : '')
  return (
    <div
      className={cls}
      style={{ left: x - width / 2, top: y, width, ...memberStyle(props.hue), '--lc-i': Math.min(props.index, STAGGER_CAP) } as CSSProperties}
      data-agent={node.id}
      role={selectable || !node.isCurrent ? 'button' : undefined}
      tabIndex={selectable || !node.isCurrent ? 0 : undefined}
      aria-pressed={selectable ? props.pinned : undefined}
      onClick={() => {
        if (props.onSelect !== undefined) props.onSelect(node.id)
        else props.onOpen(node.id)
      }}
      onKeyDown={props.onKeyOpen}
      onMouseEnter={() => { props.onHover(node.id) }}
      onMouseLeave={() => { props.onHover(null) }}
      onFocus={() => { props.onHover(node.id) }}
      onBlur={() => { props.onHover(null) }}
    >
      <div className="lc-agent-card-head">
        {node.running || node.completed
          ? <StateDot state={node.running ? 'ongoing' : 'done'} size={11} className="lc-agent-state" />
          : null}
        <div className="lc-agent-label">
          {props.memberName === undefined
            ? node.label
            : (
              <>
                <b className="lc-agent-member">{props.memberName}</b>
                <span className="lc-agent-duty" title={node.label}>{node.label}</span>
              </>
            )}
        </div>
        {node.isCurrent ? <span className="lc-agents-badge lc-agent-self-badge">{props.t('agents.self')}</span> : null}
      </div>
      <div className="lc-agent-metric">
        <span className="lc-agent-tokens">{metricBits.length > 0 ? metricBits.join(' · ') : '—'}</span>
      </div>
      <div className="lc-agent-bar">
        {segs.filter(seg => !seg.free).map((seg, i) => (
          <i
            key={seg.key}
            className="lc-agent-bar-seg animate-lc-stacked-in motion-reduce:animate-none"
            style={{ width: `${seg.share * 100}%`, background: seg.color, '--lc-i': Math.min(i, STAGGER_CAP) } as CSSProperties}
          />
        ))}
      </div>
      {meta.length > 0 || pct !== null ? (
        <div className="lc-agent-meta">
          <span className="lc-agent-meta-text">{meta.join(' · ')}</span>
          {pct !== null ? <span className="lc-agent-pct" title="记录条数相对最忙的人">{pct}%</span> : null}
        </div>
      ) : null}
    </div>
  )
}
