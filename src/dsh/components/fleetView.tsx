// Copied from dsh-context (https://github.com/bowenliang123/dsh-context),
// src/client/components/fleetView.tsx, commit 3bf5525, version 0.78.2.
// Apache License 2.0 — see ../LICENSE and ../README.md.
//
// This is the one component whose wiring is adapted rather than copied
// line-for-line: upstream makeFleetView(ctx, kit, heads) pulls the
// forest/team/details/comms from DeepSeek Harness host services
// (useContextSession, useFleetModel, useFleetDetails, model prices,
// session navigation, upgrade gate). Here the same shapes arrive as
// props from the console adapter (comms log + task pool), and opening a
// member opens its console conversation. Everything else — the shared
// hover/pin/owner-filter/focus-task state, the select/pinToggle
// linkage, the graph-height column sync, and the summary → graph |
// members+tasks → comms layout — is upstream's logic unchanged.
import { useEffect, useMemo, useRef, useState, type ReactElement } from 'react'
import type { AgentForest } from '../agentTree'
import type { CommsAgent } from '../commsModel'
import type { CommsRow } from '../fleetDetail'
import type { FleetDetailState } from '../fleetModel'
import { teamMemberOf, type FleetTeam } from '../fleetTeam'
import type { ViewKit } from '../viewkit'
import type { FleetDetail } from '../shared/types'
import { AgentGraph } from './agentGraph'
import { CommsPanel } from './commsPanel'
import type { RichKit } from './richText'
import { FleetSummary } from './fleetSummary'
import { MemberBoard } from './memberBoard'
import { TaskBoard } from './taskBoard'

export interface FleetViewProps {
  forest: AgentForest
  team: FleetTeam
  details: FleetDetailState
  comms: CommsRow[]
  agents: ReadonlyMap<string, CommsAgent>
  titles: ReadonlyMap<string, string>
  attested: ReadonlyMap<string, string>
  anchorId?: string
  onOpenBot: (id: string) => void
  rich: RichKit
  kit: ViewKit
}

export function FleetView(props: FleetViewProps): ReactElement {
  const { t } = props.kit
  const { forest, team, details, comms, agents, titles, attested } = props
  const rootRef = useRef<HTMLDivElement | null>(null)
  const [hoverId, setHoverId] = useState<string | null>(null)
  const [pinnedId, setPinnedId] = useState<string | null>(null)
  const colsRef = useRef<HTMLDivElement | null>(null)
  // Upstream column-height sync: measure the graph card so the tasks
  // board in the right column matches its height.
  useEffect(() => {
    const row = colsRef.current
    if (row === null || typeof ResizeObserver !== 'function') return
    const graph = row.querySelector<HTMLElement>('.lc-col-graph')
    const members = row.querySelector<HTMLElement>('.lc-members')
    const write = (): void => {
      let graphH = 0
      const card = graph?.firstElementChild as HTMLElement | undefined
      if (card !== undefined) {
        const cardRect = card.getBoundingClientRect()
        const canvas = card.querySelector<HTMLElement>('.lc-agents-canvas')
        const stage = canvas?.closest<HTMLElement>('.lc-agents-stage') ?? null
        const stageRect = stage?.getBoundingClientRect() ?? null
        const canvasRect = canvas?.getBoundingClientRect() ?? null
        const top = stageRect?.top ?? canvasRect?.top
        const basis = stage !== null ? window.parseFloat(window.getComputedStyle(stage).flexBasis) : Number.NaN
        const visible = Number.isFinite(basis) ? basis : canvasRect?.height ?? 0
        if (top !== undefined) {
          const pad = window.parseFloat(window.getComputedStyle(card).paddingBottom)
          graphH = top - cardRect.top + visible + pad
        }
      }
      row.style.setProperty('--lc-graph-h', `${Math.ceil(graphH)}px`)
      row.style.setProperty('--lc-members-h', members !== null ? `${Math.ceil(members.getBoundingClientRect().height)}px` : '0px')
    }
    write()
    const observer = new ResizeObserver(write)
    if (graph !== null) observer.observe(graph)
    if (members !== null) observer.observe(members)
    return () => { observer.disconnect() }
  }, [forest, team])
  const [ownerFilter, setOwnerFilter] = useState<string | null>(null)
  const [focusTaskId, setFocusTaskId] = useState<string | null>(null)

  const byId = useMemo(
    () => new Map(forest.nodes.map(n => [n.id, n])),
    [forest],
  )

  useEffect(() => {
    if (pinnedId !== null && !byId.has(pinnedId)) setPinnedId(null)
  }, [pinnedId, byId])

  const leadId = team.members[0]?.id
  const leadDetail = leadId !== undefined
    ? (details.landed.get(leadId)?.detail ?? null) as FleetDetail | null
    : null

  const open = (id: string): void => {
    props.onOpenBot(id)
  }
  const enter = open

  const select = (id: string): void => {
    const next = pinnedId === id ? null : id
    setPinnedId(next)
    const member = teamMemberOf(team, id)
    if (next !== null) setOwnerFilter(member?.name ?? id)
    else if (ownerFilter === id || (member !== null && ownerFilter === member.name)) setOwnerFilter(null)
  }

  const pickId = useMemo(() => {
    if (ownerFilter === null) return null
    return team.members.find(m => m.name === ownerFilter)?.id ?? ownerFilter
  }, [ownerFilter, team])

  const pinToggle = (id: string | null): void => {
    const releasing = pinnedId === id
    setPinnedId(releasing ? null : id)
    if (releasing && id !== null) {
      const member = teamMemberOf(team, id)
      const key = member?.name ?? id
      if (ownerFilter === key) setOwnerFilter(null)
    }
  }
  const taskBoard = (
    <TaskBoard
      team={team}
      forest={forest}
      detailOf={id => details.landed.get(id)}
      fullOf={id => ({ detail: details.fullLanded.get(id) ?? null, pending: details.fullPending.has(id) })}
      onOpenOwner={(id) => { details.requestFull(id) }}
      ownerFilter={ownerFilter}
      onOwnerFilter={setOwnerFilter}
      focusTaskId={focusTaskId}
      onFocusTask={setFocusTaskId}
      pinnedId={pinnedId}
      hoverId={hoverId}
      onPinMember={pinToggle}
      onHoverMember={setHoverId}
      rich={props.rich}
      t={t}
      fmt={props.kit.fmt}
    />
  )
  const boardsColumn = (
    <div className="lc-col lc-col-boards flex-1 min-w-[min(360px,100%)]">
      <MemberBoard
        team={team}
        forest={forest}
        leadDetail={leadDetail}
        detailOf={id => details.landed.get(id)}
        pinnedId={pinnedId}
        hoverId={hoverId}
        onPin={select}
        onHover={setHoverId}
        onEnter={enter}
        onOpen={open}
        ownerFilter={ownerFilter}
        onOwnerFilter={setOwnerFilter}
        t={t}
        fmt={props.kit.fmt}
      />
      {taskBoard}
    </div>
  )
  return (
    <div
      className="lc-root"
      ref={rootRef}
      onKeyDown={(ev) => {
        if (ev.key !== 'Escape' || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return
        if (ev.target instanceof HTMLInputElement || ev.target instanceof HTMLSelectElement || ev.target instanceof HTMLTextAreaElement) return
        if (focusTaskId !== null) { ev.preventDefault(); setFocusTaskId(null) }
        else if (pinnedId !== null) { ev.preventDefault(); pinToggle(pinnedId) }
        else if (ownerFilter !== null) { ev.preventDefault(); setOwnerFilter(null) }
      }}
    >
      <FleetSummary forest={forest} team={team} book={null} currency="cny" t={t} fmt={props.kit.fmt} />
      <div className="lc-cols" ref={colsRef}>
        <div className="lc-col lc-col-graph flex-1 min-w-[min(420px,100%)]">
          <AgentGraph
            forest={forest}
            team={team}
            pinnedId={pinnedId}
            hoverId={hoverId}
            focusId={null}
            onHover={setHoverId}
            onSelect={select}
            onOpen={open}
            kit={props.kit}
          />
        </div>
        {boardsColumn}
      </div>
      <CommsPanel
        details={details}
        comms={comms}
        agents={agents}
        titles={titles}
        attested={attested}
        anchorId={props.anchorId}
        pickId={pickId}
        pinnedId={pinnedId}
        onSelect={select}
        onPickClear={() => {
          setOwnerFilter(null)
          setPinnedId(null)
        }}
        onOpen={open}
        onEnter={enter}
        rich={props.rich}
        t={t}
      />
      <div className="lc-foot">{t('footer')}</div>
    </div>
  )
}
