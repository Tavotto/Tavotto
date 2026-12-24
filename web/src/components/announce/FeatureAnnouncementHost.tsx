import { Suspense, lazy, useEffect, useState, type ComponentType } from 'react'
import { useTranslation } from 'react-i18next'
import { useEffectiveTheme } from '@/lib/theme'
import { PRO_NAME } from '@/lib/brand'
import { markAnnouncementsSeen, pendingAnnouncements, type Announcement, type AnnouncementId } from '@/lib/featureAnnouncement'
import { useDialogLayerStore } from '@/store/dialogLayerStore'
import { useOnboardingStore } from '@/store/onboardingStore'
import { useTelemetryStore } from '@/store/telemetryStore'
import { useUiStore } from '@/store/uiStore'
import type { ConsentArtId } from '../telemetry/ConsentArt'
import { CONSENT_VARIANTS, ConsentAllow, ConsentBody, ConsentDecline, consentText, pickConsentVariant } from '../telemetry/ConsentParts'
import { Button } from '../ui/Button'
import { FeatureCard, FeatureSheet } from './FeatureCard'

/** 示意动画连同 vendor/stageshow 按需加载：不出卡的会话一个字节都不下 */
const SCENES: Record<AnnouncementId, ComponentType<{ theme: 'light' | 'dark' }>> = {
  gallery: lazy(() => import('../hints/GalleryScene')),
  origin: lazy(() => import('../hints/OriginScene')),
  preview: lazy(() => import('../hints/PreviewScene')),
  styleBrush: lazy(() => import('../hints/StyleBrushScene')),
  diagram: lazy(() => import('../hints/DiagramScene')),
}

const skipCard = () => useTelemetryStore.getState().skipCard()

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
 * 这次不出卡时，原本要并进卡里的统计询问改由独立弹窗问（`telemetryStore.skipCard`）。
 * 让位给别的对话框时等它关掉；在对话框里的点击不算动手。
 */
export function FeatureAnnouncementHost() {
  const { t } = useTranslation('dialogs')
  const theme = useEffectiveTheme()
  const [shown, setShown] = useState<Announcement[]>([])
  const [page, setPage] = useState(0)
  const [open, setOpen] = useState(false)
  // 隐私同意有新项时占最后一页。卡开着才并进来；作答后留在原地，退场时不跳页
  const askInCard = useTelemetryStore((s) => s.askInCard)
  const [consent, setConsent] = useState(false)
  const [variant] = useState<ConsentArtId>(() => pickConsentVariant())
  if (open && askInCard && !consent) setConsent(true)

  useEffect(() => {
    let settled = false
    const stops: (() => void)[] = []
    const stop = () => stops.splice(0).forEach((fn) => fn())
    const attempt = () => {
      if (!settled || blocked()) return
      const next = pendingAnnouncements(useOnboardingStore.getState().activeDays)
      stop()
      if (!next.length || !markAnnouncementsSeen(next)) return skipCard()
      // 自己出现的卡没有打开者：先把焦点落在画布上，关掉后还给它（否则落到顶栏第一颗按钮、弹出它的气泡）
      if (document.activeElement === document.body) {
        document.querySelector<HTMLElement>('[data-canvas-stage]')?.focus({ preventScroll: true })
      }
      setShown(next)
      setOpen(true)
    }
    const busy = (e: Event) => {
      if (blocked() || (e.target instanceof Element && e.target.closest('[role="dialog"]'))) return
      stop()
      // 等这一下点击 / 按键走完再放出独立询问：按下途中开弹窗会吞掉点击，回车还可能落到同意按钮上
      window.addEventListener(e.type === 'keydown' ? 'keyup' : 'pointerup', () => window.setTimeout(skipCard), {
        capture: true,
        once: true,
      })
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

  if (!shown.length) return null
  const count = shown.length + (consent ? 1 : 0)
  const close = () => setOpen(false)
  const pages = { index: page, count, onSelect: setPage }

  if (page === shown.length)
    return (
      <FeatureCard
        open={open}
        onClose={close}
        locked
        title={consentText('title')}
        body={consentText(CONSENT_VARIANTS[variant].lead)}
        pages={pages}
        buttons={
          <>
            <ConsentDecline onChosen={close} />
            <ConsentAllow onChosen={close} />
          </>
        }
      >
        <ConsentBody variant={variant} inset="px-6" />
      </FeatureCard>
    )

  const item = shown[page]
  const Scene = SCENES[item.id]
  const title = t(`announcement.${item.id}.title`)
  const body = t(`announcement.${item.id}.body`)
  // 多页只看动画、往下翻；只有一页时才带人去那个功能（维护者 2026-12-25）
  const jump = count === 1 ? item.open : undefined
  const usable = item.usable?.() ?? true
  const last = page === count - 1
  return (
    <FeatureCard
      open={open}
      onClose={close}
      title={title}
      body={body}
      pages={pages}
      buttons={
        jump ? (
          <>
            <Button variant="secondary" size="lg" data-feature-card-dismiss onClick={close}>
              {t('announcement.dismiss')}
            </Button>
            <Button
              variant="primary"
              size="lg"
              data-feature-card-action
              onClick={() => {
                close()
                if (usable) jump()
                else useUiStore.getState().setProOpen(true)
              }}
            >
              {usable ? t(`announcement.${item.id as 'styleBrush' | 'diagram'}.action`) : t('announcement.learnPro', { pro: PRO_NAME })}
            </Button>
          </>
        ) : (
          <Button variant="primary" size="lg" data-feature-card-next={last ? undefined : ''} data-feature-card-done={last ? '' : undefined} onClick={() => (last ? close() : setPage(page + 1))}>
            {t(last ? 'announcement.done' : 'announcement.next')}
          </Button>
        )
      }
    >
      <FeatureSheet
        title={title}
        body={body}
        badge={item.badge && t(`announcement.badge.${item.badge}`, { pro: PRO_NAME })}
        scene={
          <Suspense fallback={null}>
            <Scene key={item.id} theme={theme} />
          </Suspense>
        }
      />
    </FeatureCard>
  )
}
