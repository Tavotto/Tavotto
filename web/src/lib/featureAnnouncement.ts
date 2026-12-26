/**
 * 「新功能」卡（ADR 0254）：升级后第一次进工作台时介绍新功能。**这一版介绍什么、该不该出、单页时主按钮去哪里**只在这里判，
 * 外观在 `components/announce/FeatureCard`，挂载与时机在 `components/announce/FeatureAnnouncementHost`。
 *
 *   * 一张卡可以有几页，每页一项：`CURRENT` 按页序排，**人人能用的在前、Pro 的在后**，换介绍就换它，没有要介绍的写空数组；
 *   * 每项只出一次，卡片打开那一刻整张一起记账（本机 localStorage，不出网）——没看完就关掉的，后面几页也不再单独冒出来；
 *   * 新用户不出：对他们来说没有「新」功能，记成看过，以后也不补；
 *   * 多页时只放动画、不带跳转；只有一页时才有跳转按钮（没有 Pro 用不了的，改为去看 Pro 介绍）；
 *   * 有没有 Pro 都出。
 */
import { useStyleScopeStore } from '@/components/left/styleScope'
import { changePlanEnabled } from '@/lib/changePlanSwitch'
import { originEnabled } from '@/lib/originSwitch'
import { useAiStore } from '@/store/aiStore'
import { licenseHas, licenseVisible, useLicenseStore } from '@/store/licenseStore'
import { MECHANISM_FEATURE, mechanismAccess, openMechanismDraw } from '@/store/mechanismDrawStore'
import { useUiStore } from '@/store/uiStore'

export type AnnouncementId = 'gallery' | 'origin' | 'preview' | 'styleBrush' | 'diagram'

export interface Announcement {
  /** 记账用的身份，也是文案键 `dialogs:announcement.<id>.*`；发布后不改名 */
  id: AnnouncementId
  /** 标题旁的小标：Pro 功能 / Pro 超前体验 / 实验性 */
  badge?: 'pro' | 'early' | 'experimental'
  /** 入口此刻在不在界面上；不在就不介绍（也不记账） */
  available: () => boolean
  /** 这个人此刻能不能直接用；不能 = 主按钮改为「了解 Pro」。缺省 = 能（功能自己的界面里会说明） */
  usable?: () => boolean
  /** 只有这一页时的主按钮：把用户带到功能那里，不替用户改任何东西。缺省 = 单页也只有「完成」 */
  open?: () => void
}

const license = () => useLicenseStore.getState().status

/** 能力还没探测完（刚启动）时按授权和本机记着的修改方案卡开关判：开着的话入口随后就会出现，不因此少介绍一页 */
const canDraw = () => {
  const caps = useAiStore.getState().caps
  return caps ? mechanismAccess(caps, license()) !== 'hidden' : changePlanEnabled(null) && licenseHas(license(), MECHANISM_FEATURE)
}

const always = () => true

export const CURRENT: readonly Announcement[] = [
  { id: 'gallery', available: always },
  { id: 'origin', badge: 'experimental', available: originEnabled },
  { id: 'preview', available: always },
  {
    id: 'styleBrush',
    badge: 'pro',
    available: () => licenseVisible(license()),
    open: () => {
      useStyleScopeStore.getState().setScope('brush')
      useUiStore.getState().setLeftTab('style')
    },
  },
  {
    id: 'diagram',
    badge: 'early',
    // 有 Pro 却没有入口（修改方案卡被关掉）时不介绍：主按钮没有地方可去
    available: () => licenseVisible(license()) && (canDraw() || !licenseHas(license(), MECHANISM_FEATURE)),
    usable: canDraw,
    open: () => {
      openMechanismDraw()
      useUiStore.getState().setRightTab('assistant')
    },
  },
]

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
export function markAnnouncementsSeen(items: readonly Announcement[]): boolean {
  try {
    localStorage.setItem(KEY, JSON.stringify([...new Set([...readSeen(), ...items.map((a) => a.id)])]))
    return true
  } catch {
    return false
  }
}

/** 这个人还有没看过的介绍等着出（只判、不记账）；统计的重新询问据此决定要不要并进卡里 */
export function announcementsWaiting(activeDays: number, current: readonly Announcement[] = CURRENT): boolean {
  const seen = readSeen()
  return activeDays > 1 && current.some((a) => !seen.includes(a.id) && a.available())
}

/** 这次启动该介绍的几页，空 = 不出；`activeDays` = 用过工作台的天数（含今天），第一天算新用户 */
export function pendingAnnouncements(activeDays: number, current: readonly Announcement[] = CURRENT): Announcement[] {
  if (activeDays <= 1) {
    markAnnouncementsSeen(current)
    return []
  }
  const seen = readSeen()
  return current.filter((a) => !seen.includes(a.id) && a.available())
}
