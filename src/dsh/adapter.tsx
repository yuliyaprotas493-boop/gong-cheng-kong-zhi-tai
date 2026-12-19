// Data adapter: feeds the transplanted dsh-context Fleet components
// (see README.md) with this console's real records — the comms log
// (u05-comms.jsonl via getMessages), the task pool, and the workstation
// roster. It builds exactly the shapes upstream's host services would
// have produced (AgentForest / FleetTeam / FleetDetailState /
// CommsRow[] / CommsAgent map) and invents nothing: record counts are
// comms counts, the graph bar is a workstation's share of the busiest
// one's records, task status text is carried in the task description,
// and there are no token/cost figures because we have none.
import { useMemo, type ReactElement } from 'react'
import type { AgentForest, AgentNode } from './agentTree'
import { BRAND_HUE, familyHue } from './agentTree'
import { CATS } from './categories'
import type { CommsAgent } from './commsModel'
import type { CommsRow } from './fleetDetail'
import type { FleetDetailState } from './fleetModel'
import type { FleetTeam, FleetTeamTask } from './fleetTeam'
import { makeTranslate } from './i18n'
import type { FleetDetail } from './shared/types'
import { makeViewKit } from './viewkit'
import { FleetView } from './components/fleetView'
import { DshRetryContext } from './components/memberBoard'
import { makeRichText } from './components/richText'

export interface FleetBotInput {
  name: string
  displayName: string
  note: string
  seat: number
  fn: string
  modelLabel: string
  effortLabel: string
  count: number
  latest: string
  lastMs: number
  running: boolean
  failed: boolean
  thinking: string
  task: string
  sameModel: { index: number; total: number } | null
}

export interface FleetTaskInput {
  id: string
  title: string
  status: string
  statusLabel: string
  owner: string
  reviewer: string
  dependsOn: string[]
  writePaths: string[]
  acceptance: string
  evidence: string
}

export interface FleetMessageInput {
  id: string
  timeMs: number
  from: string
  to: string
  kind: string
  kindLabel: string
  text: string
  taskId: string
  causedBy: string
  evidence: string
  source: string
}

export interface DshFleetProps {
  bots: FleetBotInput[]
  chiefName: string
  fnOrder: string[]
  tasks: FleetTaskInput[]
  messages: FleetMessageInput[]
  totalMessages: number
  commSource: string
  onOpenBot: (name: string) => void
  // 上层查询失败真值与真重试（加速前端5-C）：挂载方把原查询的
  // error 文案与 refetch 传进来，failure 才进 team、重试钮才出现；
  // 不传则无 failure 无钮，不编造。adapter 本身无查询、纯 props，
  // 全仓暂无挂载方（全景页已由 MorePanels.FleetPanel 替代），
  // 接线到此为止，挂载与否是产品决定、记报告未闭环。
  failure?: string
  onRetry?: () => void
  // Chinese display name for any internal key (owners/senders who are
  // not on the roster still never render as raw codes).
  nameOf?: (key: string) => string
}

const FN_LABEL: Record<string, string> = {
  '首席科学家·K3': '首席科学家·表达内核',
  '首席科学家·K3外': '首席科学家·其他方向',
  mind研究: '想法研究',
}
const fnLabel = (fn: string) => FN_LABEL[fn] ?? fn
const fnColor = (fn: string) => CATS.find(c => c.key === fn)?.color ?? 'var(--bt-ink-gray)'

// Report-like records read as upstream "settled" （回报） rows; review
// requests as "mailbox"; everything else as direct messages （私信）.
// The real kind label is preserved on the row (summary / structured).
const SETTLED_KINDS = new Set(['report', 'done', 'finding', 'inventory-done', 'trial-done'])
const MAILBOX_KINDS = new Set(['review-request'])

function taskStatusOf(status: string): FleetTeamTask['status'] {
  if (status === 'DONE') return 'completed'
  if (status === 'RUNNING' || status === 'VERIFYING' || status === 'MERGING') return 'in_progress'
  return 'pending'
}

export function DshFleet(props: DshFleetProps): ReactElement {
  const data = useMemo(() => {
    const { bots, chiefName, fnOrder, tasks, messages } = props
    const chief = bots.find(b => b.name === chiefName) ?? bots[0]
    const ordered = [...bots].sort((a, b) => {
      if (a.name === chief?.name) return -1
      if (b.name === chief?.name) return 1
      const fa = fnOrder.indexOf(a.fn)
      const fb = fnOrder.indexOf(b.fn)
      return (fa === -1 ? 99 : fa) - (fb === -1 ? 99 : fb) || (a.seat || 9999) - (b.seat || 9999)
    })
    const displayOf = new Map(ordered.map(b => [b.name, b.displayName]))
    const nameOf = (key: string) => displayOf.get(key) ?? props.nameOf?.(key) ?? key

    // Per-sender record span from the real log (活跃跨度）.
    const spanOf = new Map<string, { first: number; last: number; sent: number }>()
    for (const m of messages) {
      if (m.timeMs <= 0) continue
      const cur = spanOf.get(m.from)
      if (cur === undefined) spanOf.set(m.from, { first: m.timeMs, last: m.timeMs, sent: 1 })
      else {
        cur.first = Math.min(cur.first, m.timeMs)
        cur.last = Math.max(cur.last, m.timeMs)
        cur.sent += 1
      }
    }
    const countOf = (b: FleetBotInput) => (b.count > 0 ? b.count : spanOf.get(b.name)?.sent ?? 0)
    const maxCount = Math.max(1, ...ordered.map(countOf))

    const nodes: AgentNode[] = ordered.map((b) => {
      const count = countOf(b)
      const span = spanOf.get(b.name)
      const durationMs = span !== undefined && span.last > span.first ? span.last - span.first : null
      const isChief = b.name === chief?.name
      // Seat numbers and internal keys stay private; she sees the
      // Chinese name, the cluster, model and thinking only.
      const duty = `${fnLabel(b.fn)} · ${b.modelLabel} · ${b.effortLabel}`
        + (b.sameModel !== null && b.sameModel.total > 1
          ? ` · 同模型还有 ${b.sameModel.total - 1} 个人`
          : '')
      return {
        id: b.name,
        label: isChief ? `${b.displayName} · ${duty}` : duty,
        ...(isChief || chief === undefined ? {} : { parentId: chief.name }),
        depth: isChief ? 0 : 1,
        family: Math.max(0, fnOrder.indexOf(b.fn)),
        isCurrent: isChief,
        running: b.running,
        completed: !b.running && count > 0,
        subagent: !isChief,
        updatedAt: b.lastMs || span?.last || 0,
        head: {
          tokens: count,
          pct: count > 0 ? Math.round((count / maxCount) * 100) : null,
          parts: [{ key: b.fn, color: fnColor(b.fn), value: count }],
        },
        requests: count,
        billed: count,
        costUsage: null,
        durationMs,
        identity: { mode: 'continuable' as const, label: b.displayName },
        model: b.modelLabel,
        reasoningEffort: b.effortLabel,
      }
    })
    const forest: AgentForest = {
      nodes,
      edges: chief === undefined
        ? []
        : ordered.filter(b => b.name !== chief.name).map(b => ({ from: chief.name, to: b.name })),
      solo: nodes.length <= 1,
    }

    const team: FleetTeam = {
      members: ordered.map(b => ({
        id: b.name,
        name: b.displayName,
        role: b.name === chief?.name ? 'lead' as const : 'teammate' as const,
        phase: b.failed ? 'failed' as const : 'active' as const,
      })),
      tasks: tasks.map((task): FleetTeamTask => {
        const warnings: string[] = []
        if (task.status === 'FAILED') warnings.push('失败')
        if (task.status === 'VERIFYING') warnings.push('待验收')
        if (task.status === 'MERGING') warnings.push('合流中')
        const descParts = [`状态：${task.statusLabel}`]
        if (task.reviewer) descParts.push(`验收：${nameOf(task.reviewer)}`)
        if (task.acceptance) descParts.push(`**验收标准**\n${task.acceptance}`)
        if (task.evidence) descParts.push(`**交付证据**\n${task.evidence}`)
        return {
          id: task.id,
          subject: task.title || '一件事',
          description: descParts.join('\n\n'),
          status: taskStatusOf(task.status),
          ...(task.owner ? { ownerName: nameOf(task.owner) } : {}),
          blockedBy: task.dependsOn.map(id => tasks.find(x => x.id === id)?.title || '前面的事'),
          writeScopes: task.writePaths,
          ready: task.status === 'READY',
          warnings,
        }
      }),
      ...(props.failure ? { failure: props.failure } : {}),
    }

    // Comms rows in upstream shape, newest first (mergeComms order).
    const chronological = [...messages].sort((a, b) => a.timeMs - b.timeMs)
    const rows: CommsRow[] = chronological.map((m, index) => {
      const kind = SETTLED_KINDS.has(m.kind)
        ? 'settled' as const
        : MAILBOX_KINDS.has(m.kind)
          ? 'mailbox' as const
          : 'relay' as const
      const structuredParts = [`类型：${m.kindLabel}`]
      if (m.source) structuredParts.push(`来源：${m.source}`)
      if (m.causedBy) structuredParts.push(`因：${m.causedBy}`)
      if (m.evidence) structuredParts.push(`证据：${m.evidence}`)
      return {
        key: `${m.to}:${index + 1}:${m.timeMs}:${kind}:${m.id}`,
        to: m.to,
        seq: index + 1,
        time: m.timeMs,
        kind,
        from: m.from,
        fromName: nameOf(m.from),
        text: m.text,
        ...(m.text.length >= 3999 ? { clipped: true } : {}),
        ...(kind === 'settled' ? { summary: m.kindLabel, report: m.text } : {}),
        structured: structuredParts.join('\n'),
      }
    })
    const comms = [...rows].reverse()

    // Per-workstation details (upstream FleetDetail): its incoming
    // messages, its latest word, and — on the lead — the roster.
    const landed = new Map<string, { detail: FleetDetail | null; updatedAt: number }>()
    const fullLanded = new Map<string, FleetDetail | null>()
    for (const b of ordered) {
      const incoming = rows.filter(r => r.to === b.name)
      const latestText = b.running && b.thinking ? b.thinking : b.latest
      const detail: FleetDetail = {
        descriptor: {
          mode: 'continuable',
          label: b.displayName,
          agentModel: b.modelLabel,
          agentReasoningEffort: b.effortLabel,
        },
        ...(latestText
          ? { lastReply: { time: b.lastMs || spanOf.get(b.name)?.last || 0, text: latestText } }
          : {}),
        ...(b.name === chief?.name
          ? {
              roster: ordered.map(other => ({
                name: other.displayName,
                description: other.note
                  || `做${fnLabel(other.fn)}这块`
                    + (other.sameModel !== null && other.sameModel.total > 1
                      ? ` · 同模型还有 ${other.sameModel.total - 1} 个人，各聊各的互不通`
                      : ''),
              })),
            }
          : {}),
        messages: incoming.map(({ key: _key, to: _to, ...message }) => message),
        messagesTotal: incoming.length,
        truncated: false,
      }
      landed.set(b.name, { detail, updatedAt: b.lastMs || 0 })
      fullLanded.set(b.name, detail)
    }
    const details: FleetDetailState = {
      landed,
      fullLanded,
      pending: new Set(),
      fullPending: new Set(),
      // Details are already complete locally; nothing to fetch.
      request: () => {},
      requestFull: () => {},
    }

    const agents = new Map<string, CommsAgent>()
    ordered.forEach((b, index) => {
      const lead = b.name === chief?.name
      agents.set(b.name, {
        id: b.name,
        name: b.displayName,
        role: lead ? 'lead' : 'teammate',
        self: false,
        hue: lead ? BRAND_HUE : familyHue(index),
        description: `${fnLabel(b.fn)} · ${b.modelLabel} · ${b.effortLabel}`,
      })
    })
    const titles = new Map(ordered.map(b => [b.name, b.displayName]))
    const attested = new Map(ordered.map(b => [b.name, b.displayName]))

    return { forest, team, comms, details, agents, titles, attested, chiefName: chief?.name }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.bots, props.chiefName, props.fnOrder, props.tasks, props.messages, props.failure])

  const kit = useMemo(() => makeViewKit(makeTranslate({
    'agents.sub': '大家的协作网络 · 点击节点打开他的对话',
    'agents.subSelect': '大家 · 点击节点高亮联动，任务与通讯只看他',
    'agents.chip.count': '{n} 个人',
    'agents.chip.tokens': '记录合计 {n}',
    'agents.solo': '还没有记录',
    'agents.self': '总指挥',
    'agents.legend.free': '相对最忙的人的余量',
    'agents.steps': '{n} 条记录',
    'fleet.teamChip': '编队 · {m} 人 · {n} 任务',
    'fleet.open': '打开它的对话',
    'fleet.openSidebar': '打开它的对话',
    'fleet.role.lead': '总指挥',
    'fleet.role.teammate': '成员',
    'fleet.role.subagent': '成员',
    'fleet.role.agent': '成员',
    'fleet.kind.relay': '消息',
    'fleet.kind.mailbox': '请复核',
    'fleet.members.title': '成员',
    'fleet.members.reply': '最新一句',
    'fleet.members.tasks': '{n} 项未完任务',
    'fleet.members.noTasks': '无未完任务',
    'fleet.summary.done': '{n} 已交活',
    'fleet.tasks.sub': '任务池 · 按负责人分组',
    'fleet.tasks.desc': '任务原文',
    'fleet.tasks.agent': '负责人',
    'fleet.tasks.reply': '负责人最新一句',
    'fleet.tasks.noTeam': '暂无任务',
    'fleet.filter.done': '没在跑',
    'fleet.filter.idle': '无记录',
    'fleet.sort.spawn': '编队顺序',
    'fleet.sort.tokens': '记录条数',
    'fleet.sort.duration': '活跃跨度',
    'fleet.sort.steps': '记录条数',
    'fleet.comms.sub': '通信流水 · {n} 条 · {c} 个通道',
    'fleet.comms.detail.log': '记录于 {name} 的通信流水',
    'fleet.comms.detail.originTip': '序号按通信流水时间顺序',
    'fleet.comms.detail.seq': '序号 {n}',
    'fleet.comms.detail.settledNote': '回报类记录（汇报 / 交活 / 发现）',
    'fleet.comms.empty': '还没有往来记录',
    'footer': `数据来自通信流水与任务池 · 已载入 ${props.messages.length} 条往来记录（流水共 ${props.totalMessages} 条，含传话副本）`
      + (props.commSource === 'stored' ? '' : props.commSource === 'workspace' ? '' : '')
      + ' · 记录条数与活跃跨度按流水实算，无 token/成本数据不显示',
    ...Object.fromEntries(CATS.map(c => [`cat.${c.key}`, fnLabel(c.key)])),
  })), [props.messages.length, props.totalMessages, props.commSource])
  const rich = useMemo(() => makeRichText(kit), [kit])

  return (
    <DshRetryContext.Provider value={props.onRetry ?? null}>
    <FleetView
      forest={data.forest}
      team={data.team}
      details={data.details}
      comms={data.comms}
      agents={data.agents}
      titles={data.titles}
      attested={data.attested}
      anchorId={data.chiefName}
      onOpenBot={props.onOpenBot}
      rich={rich}
      kit={kit}
    />
    </DshRetryContext.Provider>
  )
}
