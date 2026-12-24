import { Suspense, lazy, useRef, useState, type ComponentType, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import { PRODUCT_NAME, PRO_NAME } from '@/lib/brand'
import { useEffectiveTheme } from '@/lib/theme'
import { cn } from '@/lib/utils'
import type { LicenseStatus } from '@/lib/api'
import { licenseHas } from '@/store/licenseStore'
import { ICON_SIZE, IconSlot } from '../ui/Icon'
import { LayoutGrid, ListChecks, MessageSquare, Paintbrush, Shapes, Sparkles, Upload } from '../ui/icons'
import { FieldGroup, FormSection } from '../ui/FormSection'
import * as RT from '@radix-ui/react-tooltip'
import { SCENE_H, SCENE_W } from '@/lib/quickLayoutDemo'

const ps = (key: string, values?: Record<string, unknown>) =>
  translate(`pro.${key}`, { ns: 'dialogs', pro: PRO_NAME, product: PRODUCT_NAME, ...(values ?? {}) })

// 演示动画连同 vendor/stageshow 整块按需加载：不悬停就一个字节都不下（舞台只许由 components/hints 引用）
const QuickLayoutScene = lazy(() => import('@/components/hints/QuickLayoutScene'))

type Scene = { Comp: ComponentType<{ theme: 'light' | 'dark' }>; w: number; h: number }

/**
 * Pro 包含的功能（2026-12-17 用户：Pro 页太单调，买了的人不知道自己买到了什么）。
 * 名字与一句话与官网 Pro 页的「核心能力」同一份说法（website `src/premium/copy.ts` 的 `caps`）；功能键是引擎 `license.FEATURES` 的闭集，
 * 只列界面上已经有入口的（`mechanism-diagram` = 从零绘制机理图，超前体验）。有没有这项只问 `licenseHas`，前端不另写判据。
 * 有演示的行悬停 / 聚焦时浮出一段舞台动画（与「一键排版」预览浮层同一个场景，动作与真功能一致）。
 */
const FEATURES: { key: string; id: string; Icon: typeof Sparkles; scene?: Scene }[] = [
  { key: 'hosted-ai', id: 'agent', Icon: Sparkles },
  { key: 'quick-layout', id: 'quickLayout', Icon: LayoutGrid, scene: { Comp: QuickLayoutScene, w: SCENE_W, h: SCENE_H } },
  { key: 'change-plan-rerun', id: 'annotate', Icon: MessageSquare },
  { key: 'style-brush', id: 'brush', Icon: Paintbrush },
  { key: 'mechanism-diagram', id: 'diagram', Icon: Shapes },
  { key: 'submission-pack', id: 'submission', Icon: ListChecks },
  { key: 'review-plus', id: 'review', Icon: Upload },
]

/** 悬停多久才浮出（划过列表时不闪） */
const HOVER_OPEN_MS = 250

export function ProFeatures({ status, owned, action }: { status: LicenseStatus; owned: boolean; action?: ReactNode }) {
  useTranslation('dialogs')
  return (
    <FormSection title={ps('features.title', { pro: PRO_NAME })} action={action || undefined}>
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
      // 点一下也是「看演示」：Radix 气泡按下就收，这里再打开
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
      <span className="min-w-0 flex-1 truncate text-right text-sm text-ink-3">
        {ps(`features.${id}.line`)}
      </span>
    </div>
  )
  if (!scene) return row
  const { Comp, w, h } = scene
  return (
    // 演示只看不点，用气泡（Tooltip）而不是 Popover：Popover 自带 FocusScope，挂着时把 Pro 对话框的焦点圈暂停，
    // 收起动画那一下 Tab 会跑出对话框（a11y-1-0-surfaces 的焦点纪律用例）。气泡没有焦点圈，也不给触发器挂 aria-expanded。
    <RT.Root open={open} onOpenChange={(v) => !v && hide()}>
      <RT.Trigger asChild>{row}</RT.Trigger>
      <RT.Portal>
        <RT.Content
          data-popover
          side="left"
          align="center"
          sideOffset={12}
          style={{ width: 360 }}
          aria-label={ps(`features.${id}.name`, { product: PRODUCT_NAME })}
          className="pointer-events-none z-tooltip overflow-hidden rounded-lg border border-border bg-surface shadow-pop origin-[var(--radix-tooltip-content-transform-origin)] data-[state=delayed-open]:animate-pop-in data-[state=instant-open]:animate-pop-in"
        >
          <div className="bg-canvas" style={{ aspectRatio: `${w} / ${h}` }} data-pro-feature-demo={key}>
            {open && (
              <Suspense fallback={null}>
                <Comp theme={theme} />
              </Suspense>
            )}
          </div>
        </RT.Content>
      </RT.Portal>
    </RT.Root>
  )
}
