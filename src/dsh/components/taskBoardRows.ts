// Copied from dsh-context (https://github.com/bowenliang123/dsh-context),
// src/client/components/taskBoard.tsx, commit 3bf5525, version 0.78.2.
// Apache License 2.0 — see ../LICENSE and ../README.md for the exact
// adaptation log (host-API import substitutions and data-layer wiring).
// Local adaptation: extracted row projection and ordering for the board.
import type { AgentNode } from '../agentTree'
import type { FleetTeamTask } from '../fleetTeam'

type TaskStatus = 'in_progress' | 'pending' | 'completed'
export type StatusFilter = 'all' | TaskStatus

const STATUS_ORDER: readonly TaskStatus[] = ['in_progress', 'pending', 'completed']

export interface WorkRow {
  key: string
  kind: 'team' | 'agent'
  subject: string
  status: TaskStatus
  dot: 'done' | 'ongoing' | 'idle' | 'warning'
  ownerKey?: string
  ownerLabel?: string
  teamTask?: FleetTeamTask
  node?: AgentNode
}

export function rowOfTask(task: FleetTeamTask): WorkRow {
  return {
    key: task.id,
    kind: 'team',
    subject: task.subject,
    status: task.status,
    dot: task.status === 'completed' ? 'done' : task.status === 'in_progress' ? 'ongoing' : task.ready ? 'idle' : 'warning',
    ...(task.ownerName !== undefined ? { ownerKey: task.ownerName, ownerLabel: task.ownerName } : {}),
    teamTask: task,
  }
}

export function rowOfAgent(node: AgentNode): WorkRow {
  const status: TaskStatus = node.running ? 'in_progress' : node.completed ? 'completed' : 'pending'
  return {
    key: node.id,
    kind: 'agent',
    subject: node.label,
    status,
    dot: status === 'in_progress' ? 'ongoing' : status === 'completed' ? 'done' : 'idle',
    ownerKey: node.id,
    ownerLabel: node.label,
    node,
  }
}

export function orderRows(rows: WorkRow[]): WorkRow[] {
  return STATUS_ORDER.flatMap(key =>
    key === 'pending'
      ? rows.filter(row => row.status === 'pending').sort((a, b) => Number(b.teamTask?.ready === true) - Number(a.teamTask?.ready === true))
      : rows.filter(row => row.status === key))
}
