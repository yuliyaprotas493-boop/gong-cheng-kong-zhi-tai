// Copied from dsh-context (https://github.com/bowenliang123/dsh-context),
// src/client/components/memberBoard.tsx, commit 3bf5525, version 0.78.2.
// Apache License 2.0 — see ../LICENSE and ../README.md for the exact
// adaptation log (host-API import substitutions and data-layer wiring).
import { createContext, useContext, useMemo, useState, type CSSProperties, type ReactElement } from 'react'
import { IconPanelLeftOutlineRegular, IconRightUpOutlineRegular, IconUserOutlineRegular, IconUsersOutlineRegular, StateDot } from '../host-primitives'
import type { AgentForest, AgentNode } from '../agentTree'
import { BRAND_HUE, familyHue, fmtDurationCompact, modelLabelOf } from '../agentTree'
import { familyOthersOf, tasksOfOwner, type FleetTeam } from '../fleetTeam'
import type { FleetDetail, FleetMemberInfo } from '../shared/types'
import type { ViewKit } from '../viewkit'
import { ClearableInput } from './clearableInput'

export interface MemberBoardProps {
  team: FleetTeam | null
  forest: AgentForest
  leadDetail: FleetDetail | null
  detailOf: (id: string) => { detail: FleetDetail | null } | undefined
  pinnedId: string | null
  hoverId?: string | null
  onPin: (id: string) => void
  onHover: (id: string | null) => void
  onEnter: (id: string) => void
  onOpen: (id: string) => void
  ownerFilter: string | null
  onOwnerFilter: (name: string | null) => void
  t: ViewKit['t']
  fmt: ViewKit['fmt']
}

// 真重试回调（加速前端5-C）：上层（adapter 的挂载方）把原查询的
// refetch 经此 context 传入，failure 态才显示重试钮；没传就不显示，
// 不加假钮。走 context 而非 props 透传，是因为中间的 fleetView 是
// 上游拷贝文件、本批文件范围外，不动它。context 定义在此文件：
// taskBoard 本就 import 本文件，adapter import 本文件无新环。
export const DshRetryContext = createContext<(() => void) | null>(null)

export function FleetFailureRetry(): ReactElement | null {
  const onRetry = useContext(DshRetryContext)
  if (onRetry === null) return null
  return (
    <button
      type="button"
      className="lc-gran-btn"
      style={{ minHeight: 44, minWidth: 44, marginTop: 8 }}
      onClick={onRetry}
    >
      重试读取
    </button>
  )
}

export function memberStyle(hue: string): CSSProperties {
  return { '--lc-member-hue': hue } as CSSProperties
}

export function runMetaOf(node: AgentNode, t: ViewKit['t']): string[] {
  const bits: string[] = []
  if (node.durationMs !== null) bits.push(fmtDurationCompact(node.durationMs))
  if (node.requests > 0) bits.push(t('agents.steps', { n: node.requests }))
  return bits
}

function memberMeta(node: AgentNode, t: ViewKit['t']): ReactElement | null {
  const bits = runMetaOf(node, t)
  if (bits.length === 0) return null
  return (
    <div className="lc-member-meta">
      <span className="lc-member-meta-text">{bits.join(' · ')}</span>
    </div>
  )
}

type StatusFilter = 'all' | 'running' | 'done' | 'idle'
type SortKey = 'spawn' | 'tokens' | 'duration' | 'steps' | 'recent'

function statusOf(node: AgentNode): Exclude<StatusFilter, 'all'> {
  if (node.running) return 'running'
  return node.completed ? 'done' : 'idle'
}

const SORTERS: Record<Exclude<SortKey, 'spawn'>, (a: AgentNode, b: AgentNode) => number> = {
  tokens: (a, b) => (b.head?.tokens ?? 0) - (a.head?.tokens ?? 0),
  duration: (a, b) => (b.durationMs ?? 0) - (a.durationMs ?? 0),
  steps: (a, b) => b.requests - a.requests,
  recent: (a, b) => b.updatedAt - a.updatedAt,
}

export function MemberBoard(props: MemberBoardProps): ReactElement {
  const { team, forest, t, fmt } = props
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState<StatusFilter>('all')
  const [sort, setSort] = useState<SortKey>('spawn')

  const nodeById = useMemo(() => new Map(forest.nodes.map(n => [n.id, n])), [forest])
  const roster = new Map<string, FleetMemberInfo>()
  for (const info of props.leadDetail?.roster ?? []) roster.set(info.name, info)

  const othersAll = useMemo(() => familyOthersOf(forest, team), [forest, team])
  const others = useMemo(() => {
    const needle = query.trim().toLowerCase()
    const out = othersAll.filter((node) => {
      if (status !== 'all' && statusOf(node) !== status) return false
      if (needle !== '' && !node.label.toLowerCase().includes(needle) && !node.id.toLowerCase().includes(needle)) return false
      return true
    })
    return sort === 'spawn' ? out : [...out].sort(SORTERS[sort])
  }, [othersAll, query, status, sort])

  const members = useMemo(() => {
    if (team === null) return []
    const needle = query.trim().toLowerCase()
    return team.members.filter((member) => {
      // Console: also match the node label (seat / function / model),
      // not only the member name.
      if (needle !== '' && !member.name.toLowerCase().includes(needle)
        && !(nodeById.get(member.id)?.label.toLowerCase().includes(needle) ?? false)) return false
      if (status === 'all') return true
      const node = nodeById.get(member.id)
      return node === undefined ? status === 'idle' : statusOf(node) === status
    })
  }, [team, query, status, nodeById])

  const counts = useMemo(() => {
    const c = { all: 0, running: 0, done: 0, idle: 0 }
    for (const n of forest.nodes) {
      if (n.isCurrent) continue
      c.all++
      c[statusOf(n)]++
    }
    return c
  }, [forest])

  const listTotal = (team?.members.length ?? 0) + othersAll.length
  const bare = query === '' && status === 'all'

  const opens = (id: string): ReactElement => (
    <span className="lc-member-opens">
      <button
        type="button"
        className="lc-inspector-btn lc-member-aside"
        style={{ minHeight: 44, minWidth: 44, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}
        title={t('fleet.openSidebar')}
        aria-label={t('fleet.openSidebar')}
        onClick={(ev) => {
          ev.stopPropagation()
          props.onOpen(id)
        }}
      >
        <IconPanelLeftOutlineRegular size={11} />
      </button>
      <button
        type="button"
        className="lc-inspector-btn lc-member-enter"
        style={{ minHeight: 44, minWidth: 44, display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}
        title={t('fleet.open')}
        aria-label={t('fleet.open')}
        onClick={(ev) => {
          ev.stopPropagation()
          props.onEnter(id)
        }}
      >
        <IconRightUpOutlineRegular size={11} />
      </button>
    </span>
  )

  return (
    <div
      className="lc-card lc-members"
      onKeyDown={(ev) => {
        if (ev.key !== 'Escape' || ev.altKey || ev.ctrlKey || ev.metaKey || ev.shiftKey) return
        if (ev.target instanceof HTMLInputElement || ev.target instanceof HTMLSelectElement || ev.target instanceof HTMLTextAreaElement) return
        if (status !== 'all') { ev.preventDefault(); ev.stopPropagation(); setStatus('all') }
      }}
    >
      <div className="lc-card-title">
        <span className="lc-card-title-text">
          <IconUsersOutlineRegular size={14} />
          {t('fleet.board.title')}
        </span>
        <span className="lc-agents-chip">{t('agents.chip.count', { n: forest.nodes.length })}</span>
        {team?.failure !== undefined ? (
          <span className="lc-agents-badge lc-agents-badge-err" role="alert" title={team.failure} aria-label={`${t('fleet.team.failureShort')}：${team.failure}`} style={{ overflowWrap: 'anywhere' }}>{t('fleet.team.failureShort')}</span>
        ) : null}
      </div>

      {listTotal > 1 || !bare ? (
        <div className="lc-fleet-toolbar">
          <ClearableInput
            type="search"
            className="lc-fleet-search"
            placeholder={t('fleet.list.search')}
            clearLabel={t('field.clear')}
            value={query}
            onChange={setQuery}
          />
          <div className="lc-fleet-filters" role="group" aria-label={t('fleet.list.filter')}>
            {(['all', 'running', 'done', 'idle'] as const).map(key => (
              <button
                key={key}
                type="button"
                className={'lc-gran-btn' + (status === key ? ' lc-gran-on' : '')}
                style={{ minHeight: 44, minWidth: 44 }}
                aria-pressed={status === key}
                aria-label={`${t(`fleet.filter.${key}`)} ${fmt(counts[key])}`}
                onClick={() => { setStatus(key) }}
              >
                {t(`fleet.filter.${key}`)}
                <span className="lc-kind-n">{fmt(counts[key])}</span>
              </button>
            ))}
          </div>
          <select
            style={{ minHeight: 44 }}
            className="lc-fleet-sort"
            value={sort}
            aria-label={t('fleet.list.sort')}
            onChange={(ev) => { setSort(ev.target.value as SortKey) }}
          >
            {(['spawn', 'tokens', 'duration', 'steps', 'recent'] as const).map(key => (
              <option key={key} value={key}>{t(`fleet.sort.${key}`)}</option>
            ))}
          </select>
        </div>
      ) : null}

      {team !== null && members.length > 0 ? (
        <>
          <div className="lc-board-section-head">
            {t('fleet.members.title')}
            <span className="lc-kind-n">{fmt(members.length)}</span>
          </div>
          <div className="lc-members-grid">
            {members.map((member) => {
              const node = nodeById.get(member.id)
              const running = node?.running === true
              const info = roster.get(member.name)
              const detail = props.detailOf(member.id)?.detail ?? null
              const model = node?.model !== undefined
                ? modelLabelOf(node.model, node.reasoningEffort)
                : modelLabelOf(detail?.descriptor?.agentModel, detail?.descriptor?.agentReasoningEffort)
              const owned = tasksOfOwner(team, member.name)
              const activeTasks = owned.filter(task => task.status !== 'completed')
              const isCurrent = node?.isCurrent === true
              return (
                <div
                  key={member.id}
                  className={
                    'lc-member-card'
                      + (props.pinnedId === member.id ? ' lc-member-pinned' : '')
                      + (props.hoverId === member.id ? ' lc-member-hover' : '')
                      + (member.phase === 'failed' ? ' lc-member-failed' : '')
                  }
                  style={memberStyle(member.role === 'lead' ? BRAND_HUE : familyHue(team.members.indexOf(member)))}
                  onClick={(ev) => {
                    const target = ev.target
                    if (target instanceof Element && target.closest('button, a') !== null) return
                    props.onPin(member.id)
                  }}
                  onMouseEnter={() => { props.onHover(member.id) }}
                  onMouseLeave={() => { props.onHover(null) }}
                >
                  <button
                    type="button"
                    className="lc-member-select"
                    style={{ minHeight: 44, minWidth: 44 }}
                    aria-pressed={props.pinnedId === member.id}
                    onClick={() => { props.onPin(member.id) }}
                  >
                    <div className="lc-member-head">
                      <span className="lc-member-icon">
                        {member.role === 'lead' ? <IconUsersOutlineRegular size={13} /> : <IconUserOutlineRegular size={13} />}
                      </span>
                      <b className="lc-member-name" title={member.name} style={{ overflowWrap: 'anywhere' }}>{member.name}</b>
                      {isCurrent ? <span className="lc-agents-badge">{t('agents.self')}</span> : null}
                      <span className="lc-agents-badge">{t(member.role === 'lead' ? 'fleet.role.lead' : 'fleet.role.teammate')}</span>
                      <StateDot
                        state={member.phase === 'failed' ? 'error' : member.phase === 'provisioning' || running ? 'ongoing' : 'idle'}
                        size={9}
                        className="lc-member-dot"
                      />
                    </div>
                    <div className="lc-member-status">
                      {member.phase === 'failed'
                        ? t('fleet.phase.failed')
                        : member.phase === 'provisioning'
                          ? t('fleet.phase.provisioning')
                          : running ? t('agents.running') : t('fleet.memberInactive')}
                      {model !== undefined ? <span className="lc-member-model">{model}</span> : null}
                    </div>
                  </button>
                  {member.error !== undefined ? <div className="lc-inspector-error" role="alert" style={{ overflowWrap: 'anywhere' }}>{member.error}</div> : null}
                  {info !== undefined && info.description !== '' ? (
                    <div className="lc-member-desc" title={info.description}>{info.description}</div>
                  ) : null}
                  {detail?.lastReply !== undefined ? (
                    <div className="lc-member-reply" title={detail.lastReply.text}>
                      {t('fleet.members.reply')} {detail.lastReply.text}
                    </div>
                  ) : null}
                  <div className="lc-member-foot">
                    {node !== undefined ? memberMeta(node, t) : null}
                    {activeTasks.length > 0 ? (
                      <button
                        type="button"
                        className={'lc-member-tasks' + (props.ownerFilter === member.name ? ' lc-member-tasks-on' : '')}
                        style={{ minHeight: 44, minWidth: 44 }}
                        aria-pressed={props.ownerFilter === member.name}
                        title={t('fleet.members.tasksTip')}
                        onClick={(ev) => {
                          ev.stopPropagation()
                          props.onOwnerFilter(props.ownerFilter === member.name ? null : member.name)
                        }}
                      >
                        {t('fleet.members.tasks', { n: activeTasks.length })}
                      </button>
                    ) : <span className="lc-member-tasks-none">{t('fleet.members.noTasks')}</span>}
                    {!isCurrent && node !== undefined ? opens(member.id) : null}
                  </div>
                </div>
              )
            })}
          </div>
        </>
      ) : null}

      {team?.failure !== undefined && members.length === 0 && others.length === 0 ? (
        <div className="lc-empty" role="alert" style={{ overflowWrap: 'anywhere' }}>
          <div>{t('fleet.team.failureShort')}：{team.failure}</div>
          <FleetFailureRetry />
        </div>
      ) : null}
      {team === null && forest.solo ? (
        <div className="lc-empty" role="status">{t('fleet.board.solo')}</div>
      ) : null}
      {team === null && !forest.solo ? (
        <div className="lc-members-note" role="status">{t('fleet.board.noTeam')}</div>
      ) : null}

      {others.length > 0 ? (
        <>
          <div className="lc-board-section-head">
            {t('fleet.board.others')}
            <span className="lc-kind-n">{fmt(others.length)}</span>
          </div>
          <div className="lc-members-grid">
            {others.map((node) => {
              const detail = props.detailOf(node.id)?.detail ?? null
              const model = modelLabelOf(node.model, node.reasoningEffort)
              return (
                <div
                  key={node.id}
                  className={
                    'lc-member-card'
                      + (props.pinnedId === node.id ? ' lc-member-pinned' : '')
                      + (props.hoverId === node.id ? ' lc-member-hover' : '')
                  }
                  style={memberStyle(familyHue(node.family))}
                  onClick={(ev) => {
                    const target = ev.target
                    if (target instanceof Element && target.closest('button, a') !== null) return
                    props.onPin(node.id)
                  }}
                  onMouseEnter={() => { props.onHover(node.id) }}
                  onMouseLeave={() => { props.onHover(null) }}
                >
                  <button
                    type="button"
                    className="lc-member-select"
                    style={{ minHeight: 44, minWidth: 44 }}
                    aria-pressed={props.pinnedId === node.id}
                    onClick={() => { props.onPin(node.id) }}
                  >
                    <div className="lc-member-head">
                      <span className="lc-member-icon">
                        <IconUserOutlineRegular size={13} />
                      </span>
                      <b className="lc-member-name lc-member-name-wrap" title={node.label}>{node.label}</b>
                      <StateDot
                        state={node.running ? 'ongoing' : node.completed ? 'done' : 'idle'}
                        size={9}
                        className="lc-member-dot"
                      />
                    </div>
                    <div className="lc-member-status">
                      {node.running ? t('agents.running') : node.completed ? t('fleet.filter.done') : t('fleet.memberInactive')}
                      {model !== undefined ? <span className="lc-member-model">{model}</span> : null}
                    </div>
                  </button>
                  {detail?.lastReply !== undefined ? (
                    <div className="lc-member-reply" title={detail.lastReply.text}>
                      {t('fleet.members.reply')} {detail.lastReply.text}
                    </div>
                  ) : null}
                  <div className="lc-member-foot">
                    {memberMeta(node, t)}
                    {opens(node.id)}
                  </div>
                </div>
              )
            })}
          </div>
        </>
      ) : null}

      {!bare && members.length === 0 && others.length === 0 && team?.failure === undefined ? (
        <div className="lc-empty" role="status">
          <div>{t('fleet.list.empty')}</div>
          <button
            type="button"
            className="lc-gran-btn"
            style={{ minHeight: 44, minWidth: 44, marginTop: 8 }}
            onClick={() => { setQuery(''); setStatus('all') }}
          >
            清除筛选
          </button>
        </div>
      ) : null}
    </div>
  )
}
