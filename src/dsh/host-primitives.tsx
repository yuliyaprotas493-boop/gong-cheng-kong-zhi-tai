// Host adapter for @deepseek-ai/dsh-client-ui-primitives, the DeepSeek
// Harness UI package the transplanted dsh-context components import
// (commit 3bf5525, Apache-2.0). That package is host-provided and not
// published for this console, so the same names are implemented here:
// outline icons (stroke SVGs), StateDot, a plain JSON tree, the
// console's ChatGPT-style MarkdownText, and clipboard writing.
// Component files keep their upstream import names; only the module
// path changed. See README.md.
import type { ReactElement } from 'react'
import { MarkdownText as ConsoleMarkdownText } from '../markdown'

export interface IconProps {
  size?: number
  className?: string
}

function icon(d: string): (props: IconProps) => ReactElement {
  return function Icon(props: IconProps): ReactElement {
    const size = props.size ?? 16
    return (
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="1.8"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
        className={props.className}
        style={{ flex: 'none' }}
      >
        <path d={d} />
      </svg>
    )
  }
}

export const IconWorkspaceTreeOutlineRegular = icon(
  'M12 6.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Zm-7 16a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Zm14 0a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5ZM12 6.5V11m0 0H5v6.5M12 11h7v6.5',
)
export const IconUsersOutlineRegular = icon(
  'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm13 10v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75',
)
export const IconUserOutlineRegular = icon(
  'M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8Z',
)
export const IconPanelLeftOutlineRegular = icon(
  'M4 4h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V5a1 1 0 0 1 1-1Zm5 0v16',
)
export const IconRightUpOutlineRegular = icon('M7 17 17 7M8 7h9v9')
export const IconChecklistOutlineRegular = icon(
  'm3 6 2 2 4-4M11 6h10m-18 6 2 2 4-4m2 4h10m-18 6 2 2 4-4m2 4h10',
)
export const IconSendOutlineRegular = icon('m22 2-7 20-4-9-9-4Z M22 2 11 13')
export const IconBranchOutlineRegular = icon(
  'M6 3v12M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm12-12a9 9 0 0 1-9 9',
)
export const IconPlusOutlineRegular = icon('M12 5v14M5 12h14')
export const IconCheckOutlineRegular = icon('M20 6 9 17l-5-5')
export const IconCopyOutlineRegular = icon(
  'M8 8h12v12H8zM4 4h12v12',
)
export const IconCloseOutlineRegular = icon('M18 6 6 18M6 6l12 12')
export const IconSettingsOutlineMedium = icon(
  'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm7.4 3a2 2 0 0 1-2.8 0l-1-1a8 8 0 0 1-1.7.7l-.3 1.4a2 2 0 0 1-3.9 0l-.3-1.4a8 8 0 0 1-1.7-.7l-1 1a2 2 0 0 1-2.8-2.8l1-1a8 8 0 0 1-.7-1.7L2.6 12a2 2 0 0 1 0-3.9l1.4-.3a8 8 0 0 1 .7-1.7l-1-1a2 2 0 0 1 2.8-2.8l1 1a8 8 0 0 1 1.7-.7l.3-1.4a2 2 0 0 1 3.9 0l.3 1.4a8 8 0 0 1 1.7.7l1-1a2 2 0 0 1 2.8 2.8l-1 1a8 8 0 0 1 .7 1.7l1.4.3a2 2 0 0 1 0 3.9l-1.4.3a8 8 0 0 1-.7 1.7l1 1a2 2 0 0 1 0 2.8Z',
)
export const IconChevronDownOutlineMedium = icon('m6 9 6 6 6-6')
export const IconChevronUpOutlineMedium = icon('m18 15-6-6-6 6')
export const IconSearchOutlineRegular = icon('M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14Zm10 17-4.35-4.35')
export const IconShareOutlineRegular = icon(
  'M12 3v13m0-13L8 7m4-4 4 4M5 12H4a1 1 0 0 0-1 1v7a1 1 0 0 0 1 1h16a1 1 0 0 0 1-1v-7a1 1 0 0 0-1-1h-1',
)
export const IconDataOutlineRegular = icon('M4 20V10m6 10V4m6 16v-7m4 7H2')
export const IconDatabaseOutlineRegular = icon(
  'M12 8c4.97 0 9-1.34 9-3s-4.03-3-9-3-9 1.34-9 3 4.03 3 9 3Zm9 0v8c0 1.66-4.03 3-9 3s-9-1.34-9-3V8m18 4c0 1.66-4.03 3-9 3s-9-1.34-9-3',
)
export const IconClockOutlineRegular = icon('M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20Zm0-14v6l4 2')
export const IconGaugeOutlineRegular = icon('M12 15l4-6M4 15a8 8 0 1 1 16 0')
export const IconCompareSplitOutlineRegular = icon('M12 3v18M5 8l-2 4 2 4m14-8 2 4-2 4')
export const IconBrowseOutlineRegular = icon(
  'M4 4h16v16H4zM4 9h16M8 6.5h.01M11 6.5h.01',
)
export const IconContextInjectionOutlineRegular = icon('M12 3v10m0 0 4-4m-4 4-4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2')
export const IconFolderOpenOutlineRegular = icon(
  'M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v1H5.6a2 2 0 0 0-1.9 1.4L2 18a2 2 0 0 0 2 2.6h14.6a2 2 0 0 0 1.9-1.4l1.6-6.2H3Z',
)
export const IconApiOutlineRegular = icon('m8 8-4 4 4 4m8-8 4 4-4 4')
export const IconInspectOutlineRegular = icon(
  'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14Zm10 17-4.35-4.35M11 8v6M8 11h6',
)
export const IconPluginPinwheelOutlineRegular = icon(
  'M12 2v4m0 12v4M2 12h4m12 0h4M5 5l3 3m8 8 3 3M19 5l-3 3M8 16l-3 3',
)
export const IconSkillOutlineRegular = icon(
  'M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9Z',
)

export type StateDotState = 'ongoing' | 'done' | 'idle' | 'error' | 'warning'

export function StateDot(props: {
  state: StateDotState
  size?: number
  className?: string
}): ReactElement {
  const size = props.size ?? 9
  const color =
    props.state === 'ongoing'
      ? 'var(--green)'
      : props.state === 'done'
        ? 'var(--green)'
        : props.state === 'error'
          ? 'var(--red)'
          : props.state === 'warning'
            ? 'var(--amber)'
            : 'var(--faint)'
  return (
    <span
      aria-hidden="true"
      className={`${props.state === 'ongoing' ? 'live-dot ' : ''}${props.className ?? ''}`}
      style={{
        display: 'inline-block',
        flex: 'none',
        width: size,
        height: size,
        borderRadius: '50%',
        background: color,
      }}
    />
  )
}

export interface JsonTreeLabels {
  copyValue: string
  copyJson: string
  copyPath: string
  copyPrettyJson: string
  copyCompactJson: string
  copied: string
  copyFailed: string
  collapseNode: string
  expandNode: string
  copyButtonTitle: (action: string) => string
}

export function JsonTree(props: {
  data: object | unknown[]
  label?: string
  labels?: JsonTreeLabels
}): ReactElement {
  return (
    <pre
      role="tree"
      aria-label={props.label}
      style={{
        margin: 0,
        padding: '8px 10px',
        fontSize: 12,
        lineHeight: 1.55,
        whiteSpace: 'pre-wrap',
        overflowWrap: 'anywhere',
        fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
      }}
    >
      {JSON.stringify(props.data, null, 2)}
    </pre>
  )
}

export function MarkdownText(props: {
  text: string
  labels?: { code: { copyLabel: string; copiedLabel: string }; footnotes: string }
}): ReactElement {
  return <ConsoleMarkdownText text={props.text} />
}

export async function writeClipboard(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    return false
  }
}
