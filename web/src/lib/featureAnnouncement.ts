/**
 * 「新功能」卡（ADR 0254）：升级后第一次进工作台时介绍一项新功能。**这一版介绍什么、该不该出**只在这里判，
 * 外观在 `components/announce/FeatureCard`，挂载与时机在 `components/announce/FeatureAnnouncementHost`。
 *
 *   * 一版至多介绍一项：`CURRENT` 只有一个位置，换介绍就换它，没有要介绍的写 null；
 *   * 每项只出一次，画出来那一刻就记账（本机 localStorage，不出网）；
 *   * 新用户不出：对他们来说没有「新」功能，记成看过，以后也不补。
 */
import { useStyleScopeStore } from '@/components/left/styleScope'
import { licenseVisible, useLicenseStore } from '@/store/licenseStore'
import { useUiStore } from '@/store/uiStore'

export type AnnouncementId = 'styleBrush'

export interface Announcement {
  /** 记账用的身份，也是文案键 `dialogs:announcement.<id>.*`；发布后不改名 */
  id: AnnouncementId
  /** 右上角标 Pro */
  pro?: boolean
  /** 入口此刻在不在界面上；不在就不介绍（也不记账） */
  available: () => boolean
  /** 主按钮：把用户带到功能那里，不替用户改任何东西 */
  open: () => void
}

export const CURRENT: Announcement | null = {
  id: 'styleBrush',
  pro: true,
  available: () => licenseVisible(useLicenseStore.getState().status),
  open: () => {
    useStyleScopeStore.getState().setScope('brush')
    useUiStore.getState().setLeftTab('style')
  },
}

const KEY = 'tavotto.announcement.seen'

function readSeen(): string[] {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(KEY) ?? '[]')
    return Array.isArray(raw) ? raw.filter((v): v is string => typeof v === 'string') : []
  } catch {
    return []
  }
}

/** 记成看过。存不下回 false：调用方据此不出卡，否则每次启动都会再出一遍 */
export function markAnnouncementSeen(id: string): boolean {
  try {
    localStorage.setItem(KEY, JSON.stringify([...new Set([...readSeen(), id])]))
    return true
  } catch {
    return false
  }
}

/** 这次启动该介绍的那一项；`activeDays` = 用过工作台的天数（含今天），第一天算新用户 */
export function pendingAnnouncement(activeDays: number, current: Announcement | null = CURRENT): Announcement | null {
  if (!current || readSeen().includes(current.id)) return null
  if (activeDays <= 1) {
    markAnnouncementSeen(current.id)
    return null
  }
  return current.available() ? current : null
}
