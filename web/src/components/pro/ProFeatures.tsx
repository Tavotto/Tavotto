import { Suspense, lazy, useEffect, useRef, useState, type ComponentType, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { currentLocale, t as translate } from '@/i18n'
import { PRODUCT_NAME, PRO_NAME } from '@/lib/brand'
import { useEffectiveTheme } from '@/lib/theme'
import { cn } from '@/lib/utils'
import { fetchOnlineProList, type LicenseStatus, type OnlineProItem } from '@/lib/api'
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
 * 名称、说明与顺序可以线上更新（`engine/onlinecontent.py`）；下面是内置的那一份，没有线上内容时用它。图标与演示只从内置的里选。
 * 有演示的行悬停 / 聚焦时浮出一段舞台动画（与「一键排版」预览浮层同一个场景，动作与真功能一致）。
 */
type Feature = { key: string; id: string; Icon: typeof Sparkles; scene?: Scene; text?: { name: string; line: string } }
const FEATURES: Feature[] = [
  { key: 'hosted-ai', id: 'agent', Icon: Sparkles },
  { key: 'quick-layout', id: 'quickLayout', Icon: LayoutGrid, scene: { Comp: QuickLayoutScene, w: SCENE_W, h: SCENE_H } },
  { key: 'change-plan-rerun', id: 'annotate', Icon: MessageSquare },
  { key: 'style-brush', id: 'brush', Icon: Paintbrush },
  { key: 'mechanism-diagram', id: 'diagram', Icon: Shapes },
  { key: 'submission-pack', id: 'submission', Icon: ListChecks },
  { key: 'review-plus', id: 'review', Icon: Upload },
]

const ICONS: Record<string, typeof Sparkles> = {
  sparkles: Sparkles,
  'layout-grid': LayoutGrid,
  'message-square': MessageSquare,
  paintbrush: Paintbrush,
  shapes: Shapes,
  'list-checks': ListChecks,
  upload: Upload,
}

/** 线上的一项 → 一行。没有这种语言时：内置就有的项用应用里的译文，新项用英文 */
function fromOnline(item: OnlineProItem): Feature {
  const builtin = FEATURES.find((f) => f.id === item.id)
  return {
    key: item.feature,
    id: item.id,
    Icon: ICONS[item.icon] ?? builtin?.Icon ?? Sparkles,
    scene: FEATURES.find((f) => f.scene && f.key === item.demo)?.scene,
    text: item.text ?? (builtin ? undefined : item.fallback),
  }
}

const fill = (s: string) => s.replaceAll('{{product}}', PRODUCT_NAME).replaceAll('{{pro}}', PRO_NAME)

/** 先用本机已有的（不联网），再让后端到点取一次新的；哪一步不成都保持当前列表 */
function useFeatures(locale: string): Feature[] {
  const [online, setOnline] = useState<{ locale: string; items: OnlineProItem[] } | null>(null)
  useEffect(() => {
    let gone = false
    const load = async (refresh: boolean) => {
      try {
        const { items } = await fetchOnlineProList(locale, refresh)
        if (!gone) setOnline(items?.length ? { locale, items } : null)
      } catch {
        /* 离线 / 后端没响应：保持现状 */
      }
    }
    void load(false).then(() => (gone ? undefined : load(true)))
    return () => {
      gone = true
    }
  }, [locale])
  return online?.locale === locale ? online.items.map(fromOnline) : FEATURES
}

/** 悬停多久才浮出（划过列表时不闪） */
const HOVER_OPEN_MS = 250

export function ProFeatures({ status, owned, action }: { status: LicenseStatus; owned: boolean; action?: ReactNode }) {
  useTranslation('dialogs')
  const features = useFeatures(currentLocale())
  return (
    <FormSection title={ps('features.title', { pro: PRO_NAME })} action={action || undefined}>
      <FieldGroup data-pro-features>
        {features.map((f) => (
          <FeatureRow key={f.id} feature={f} included={owned ? licenseHas(status, f.key) : null} />
        ))}
      </FieldGroup>
    </FormSection>
  )
}

function FeatureRow({
  feature: { key, id, Icon, scene, text },
  included,
}: {
  feature: Feature
  /** null = 还没有通行证（列表是介绍）；true / false = 当前授权里有没有这一项 */
  included: boolean | null
}) {
  const theme = useEffectiveTheme()
  const name = text ? fill(text.name) : ps(`features.${id}.name`)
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
        {name}
      </span>
      <span className="min-w-0 flex-1 truncate text-right text-sm text-ink-3">
        {text ? fill(text.line) : ps(`features.${id}.line`)}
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
          aria-label={name}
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
