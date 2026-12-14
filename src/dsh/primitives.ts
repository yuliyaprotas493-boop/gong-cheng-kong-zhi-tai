// Host adapter for dsh-context src/client/primitives.ts (commit
// 3bf5525, Apache-2.0). Upstream resolves icon components out of the
// host package at runtime (missing icons render null); here the same
// names bind directly to host-primitives. See README.md.
import type { ReactElement } from 'react'
import {
IconApiOutlineRegular,
IconBranchOutlineRegular,
IconBrowseOutlineRegular,
IconCheckOutlineRegular,
IconChevronDownOutlineMedium,
IconChevronUpOutlineMedium,
IconClockOutlineRegular,
IconCloseOutlineRegular,
IconCompareSplitOutlineRegular,
IconContextInjectionOutlineRegular,
IconCopyOutlineRegular,
IconDataOutlineRegular,
IconDatabaseOutlineRegular,
IconFolderOpenOutlineRegular,
IconGaugeOutlineRegular,
IconInspectOutlineRegular,
IconPluginPinwheelOutlineRegular,
IconPlusOutlineRegular,
IconSearchOutlineRegular,
IconSettingsOutlineMedium,
IconShareOutlineRegular,
IconSkillOutlineRegular,
type IconProps,
} from './host-primitives'

export type { IconProps }
export type IconComponent = (props: IconProps) => ReactElement | null

export const IconBranch = IconBranchOutlineRegular
export const IconPlus = IconPlusOutlineRegular
export const IconCheck = IconCheckOutlineRegular
export const IconCopy = IconCopyOutlineRegular
export const IconClose = IconCloseOutlineRegular
export const IconSettings = IconSettingsOutlineMedium
export const IconChevronDown = IconChevronDownOutlineMedium
export const IconChevronUp = IconChevronUpOutlineMedium
export const IconSearch = IconSearchOutlineRegular
export const IconShare = IconShareOutlineRegular
export const IconData = IconDataOutlineRegular
export const IconDatabase = IconDatabaseOutlineRegular
export const IconClock = IconClockOutlineRegular
export const IconGauge = IconGaugeOutlineRegular
export const IconCompareSplit = IconCompareSplitOutlineRegular
export const IconBrowse = IconBrowseOutlineRegular
export const IconContextInjection = IconContextInjectionOutlineRegular
export const IconFolderOpen = IconFolderOpenOutlineRegular
export const IconApi = IconApiOutlineRegular
export const IconInspect = IconInspectOutlineRegular
export const IconPlugin = IconPluginPinwheelOutlineRegular
export const IconSkill = IconSkillOutlineRegular
