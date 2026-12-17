import { Suspense, lazy, useRef, useState, type ComponentType } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import { PRODUCT_NAME, PRO_NAME } from '@/lib/brand'
import { useEffectiveTheme } from '@/lib/theme'
import { cn } from '@/lib/utils'
import type { LicenseStatus } from '@/lib/api'
import { licenseHas } from '@/store/licenseStore'
import { ICON_SIZE, IconSlot } from '../ui/Icon'
import { LayoutGrid, ListChecks, MessageSquare, Sparkles, Upload } from '../ui/icons'
import { FieldGroup, FormSection } from '../ui/FormSection'
import { Popover } from '../ui/Popover'
import { SCENE_H, SCENE_W } from '@/lib/quickLayoutDemo'

const ps = (key: string, values?: Record<string, unknown>) =>
  translate(`pro.${key}`, { ns: 'dialogs', pro: PRO_NAME, product: PRODUCT_NAME, ...(values ?? {}) })

// 演示动画连同 vendor/stageshow 整块按需加载：不悬停就一个字节都不下（舞台只许由 components/hints 引用）
const QuickLayoutScene = lazy(() => import('@/components/hints/QuickLayoutScene'))

type Scene = { Comp: ComponentType<{ theme: 'light' | 'dark' }>; w: number; h: number }

/**
 * Pro 包含的功能（2026-12-17 用户：Pro 页太单调，买了的人不知道自己买到了什么）。
 * 名字与一句话与官网 Pro 页的「核心能力」同一份说法（website `src/premium/copy.ts` 的 `caps`）；功能键是引擎 `license.FEATURES` 的闭集，
 * 只列界面上已经有入口的（`mechanism-diagram` 还没有入口，不列）。有没有这项只问 `licenseHas`，前端不另写判据。
 * 有演示的行悬停 / 聚焦时浮出一段舞台动画（与「一键排版」预览浮层同一个场景，动作与真功能一致）。
 */
const FEATURES: { key: string; id: string; Icon: typeof Sparkles; scene?: Scene }[] = [
  { key: 'hosted-ai', id: 'agent', Icon: Sparkles },
  { key: 'quick-layout', id: 'quickLayout', Icon: LayoutGrid, scene: { Comp: QuickLayoutScene, w: SCENE_W, h: SCENE_H } },
  { key: 'change-plan-rerun', id: 'annotate', Icon: MessageSquare },
  { key: 'submission-pack', id: 'submission', Icon: ListChecks },
  { key: 'review-plus', id: 'review', Icon: Upload },
]

/** 悬停多久才浮出（划过列表时不闪） */
const HOVER_OPEN_MS = 250

export function ProFeatures({ status, owned }: { status: LicenseStatus; owned: boolean }) {
  useTranslation('dialogs')
  return (
    <FormSection title={ps('features.title', { pro: PRO_NAME })}>
      <FieldGroup data-pro-features>
        {FEATURES.map((f) => (
          <FeatureRow key={f.key} feature={f} included={owned ? licenseHas(status, f.key) : null} />
        ))}
      </FieldGroup>
    </FormSection>
  )
}

function FeatureRow({
  feature: { key, id, Icon, scene },
  included,
}: {
  feature: (typeof FEATURES)[number]
  /** null = 还没有通行证（列表是介绍）；true / false = 当前授权里有没有这一项 */
  included: boolean | null
}) {
  const theme = useEffectiveTheme()
  const [open, setOpen] = useState(false)
  const timer = useRef<number | undefined>(undefined)
  const show = () => {
    window.clearTimeout(timer.current)
    timer.current = window.setTimeout(() => setOpen(true), HOVER_OPEN_MS)
  }
  const hide = () => {
    window.clearTimeout(timer.current)
    setOpen(false)
  }
  const row = (
    <div
      data-pro-feature={key}
      data-pro-feature-included={included === null ? undefined : String(included)}
      tabIndex={scene ? 0 : undefined}
      onPointerEnter={scene ? show : undefined}
      onPointerLeave={scene ? hide : undefined}
      onFocus={scene ? () => setOpen(true) : undefined}
      // 点一下也是「看演示」：拦下 Radix 触发器的开 / 关切换（否则悬停已打开时一点就关上）
      onClick={scene ? (e) => { e.preventDefault(); setOpen(true) } : undefined}
      onBlur={scene ? hide : undefined}
      className={cn(
        'flex min-h-8 items-center gap-3 outline-none focus-visible:focus-ring-inset',
        scene && 'cursor-default',
      )}
    >
      <IconSlot>
        <Icon size={ICON_SIZE.sm} aria-hidden className={included === false ? 'text-ink-faint' : 'text-ink-2'} />
      </IconSlot>
      <span className={cn('min-w-0 shrink-0 text-base', included === false ? 'text-ink-3' : 'text-ink')}>
        {ps(`features.${id}.name`, { product: PRODUCT_NAME })}
      </span>
      <span className={cn('min-w-0 flex-1 truncate text-right text-sm', included === false ? 'text-ink-faint' : 'text-ink-3')}>
        {ps(`features.${id}.line`)}
      </span>
    </div>
  )
  if (!scene) return row
  const { Comp, w, h } = scene
  return (
    <Popover
      trigger={row}
      open={open}
      onOpenChange={(v) => !v && hide()}
      keepFocus
      side="left"
      align="center"
      offset={12}
      width={360}
      flush
      ariaLabel={ps(`features.${id}.name`, { product: PRODUCT_NAME })}
    >
      <div className="bg-canvas" style={{ aspectRatio: `${w} / ${h}` }} data-pro-feature-demo={key}>
        {open && (
          <Suspense fallback={null}>
            <Comp theme={theme} />
          </Suspense>
        )}
      </div>
    </Popover>
  )
}
