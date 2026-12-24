import { Suspense, lazy, useEffect, useState, type ComponentType } from 'react'
import { useTranslation } from 'react-i18next'
import { useEffectiveTheme } from '@/lib/theme'
import { markAnnouncementSeen, pendingAnnouncement, type Announcement, type AnnouncementId } from '@/lib/featureAnnouncement'
import { useDialogLayerStore } from '@/store/dialogLayerStore'
import { useOnboardingStore } from '@/store/onboardingStore'
import { useTelemetryStore } from '@/store/telemetryStore'
import { FeatureCard } from './FeatureCard'

/** 示意动画连同 vendor/stageshow 按需加载：不出卡的会话一个字节都不下 */
const SCENES: Record<AnnouncementId, ComponentType<{ theme: 'light' | 'dark' }>> = {
  styleBrush: lazy(() => import('../hints/StyleBrushScene')),
}

/** 工作台先画稳再出卡 */
export const SETTLE_MS = 900

/** 别的模态、新手引导、统计询问在场时让位 */
const blocked = () =>
  useDialogLayerStore.getState().open > 0 ||
  useOnboardingStore.getState().surface !== 'none' ||
  useTelemetryStore.getState().askOpen

/**
 * 「新功能」卡的唯一挂载点（工作台里；主页没有可以带用户去的地方，不挂）。
 * 只在刚进工作台、用户还没动手时出：先在界面上点了或按了键，这次就不打断，下次启动再说。
 * 让位给别的对话框时等它关掉；在对话框里的点击不算动手。
 */
export function FeatureAnnouncementHost() {
  const { t } = useTranslation('dialogs')
  const theme = useEffectiveTheme()
  const [shown, setShown] = useState<Announcement | null>(null)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    let settled = false
    const stops: (() => void)[] = []
    const stop = () => stops.splice(0).forEach((fn) => fn())
    const attempt = () => {
      if (!settled || blocked()) return
      const next = pendingAnnouncement(useOnboardingStore.getState().activeDays)
      stop()
      if (!next || !markAnnouncementSeen(next.id)) return
      // 自己出现的卡没有打开者：先把焦点落在画布上，关掉后还给它（否则落到顶栏第一颗按钮、弹出它的气泡）
      if (document.activeElement === document.body) {
        document.querySelector<HTMLElement>('[data-canvas-stage]')?.focus({ preventScroll: true })
      }
      setShown(next)
      setOpen(true)
    }
    const busy = (e: Event) => {
      if (!blocked() && !(e.target instanceof Element && e.target.closest('[role="dialog"]'))) stop()
    }
    const timer = window.setTimeout(() => {
      settled = true
      attempt()
    }, SETTLE_MS)
    window.addEventListener('pointerdown', busy, true)
    window.addEventListener('keydown', busy, true)
    stops.push(
      () => window.clearTimeout(timer),
      () => window.removeEventListener('pointerdown', busy, true),
      () => window.removeEventListener('keydown', busy, true),
      useDialogLayerStore.subscribe(attempt),
      useOnboardingStore.subscribe(attempt),
      useTelemetryStore.subscribe(attempt),
    )
    return stop
  }, [])

  if (!shown) return null
  const Scene = SCENES[shown.id]
  return (
    <FeatureCard
      open={open}
      onClose={() => setOpen(false)}
      pro={shown.pro}
      title={t(`announcement.${shown.id}.title`)}
      body={t(`announcement.${shown.id}.body`)}
      action={t(`announcement.${shown.id}.action`)}
      onAction={() => {
        setOpen(false)
        shown.open()
      }}
      scene={
        <Suspense fallback={null}>
          <Scene theme={theme} />
        </Suspense>
      }
    />
  )
}
