import { forwardRef, useEffect, useId, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { QuickNameBody, closeQuickName } from '@/components/NamedNodeQuickBox'
import { SQUEEZE, useTopBarSqueeze } from '@/components/topBarSqueeze'
import { Button, type ButtonProps } from '@/components/ui/Button'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Bookmark, ChevronDown } from '@/components/ui/icons'
import { Popover } from '@/components/ui/Popover'
import { Tip } from '@/components/ui/Tooltip'
import { keyOf } from '@/lib/keymap'
import { runManualSave } from '@/store/actions'
import { useDocumentStore } from '@/store/documentStore'
import { useKeepVersionAnchor } from '@/store/keepVersionAnchor'
import { useTimelineStore } from '@/store/timelineStore'

/**
 * 顶栏宽窗口的判据：与顶栏其余控件收字的 `max-[899px]` 是同一条线（900 以下顶栏只留图标，这颗按钮收进排版菜单）。
 * 没有 `matchMedia` 的环境当作宽窗口。
 */
const WIDE_QUERY = '(min-width: 900px)'
function useWideTopBar(): boolean {
  const [wide, setWide] = useState(() => typeof matchMedia === 'undefined' || matchMedia(WIDE_QUERY).matches)
  useEffect(() => {
    if (typeof matchMedia === 'undefined') return
    const mql = matchMedia(WIDE_QUERY)
    const sync = () => setWide(mql.matches)
    sync()
    mql.addEventListener?.('change', sync)
    return () => mql.removeEventListener?.('change', sync)
  }, [])
  return wide
}

/** 「命名排版」按钮此刻在顶栏里吗（宽窗口、排版里有东西）；窄窗口时排版菜单里的「命名排版…」顶上 */
export function useKeepVersionButtonShown(): boolean {
  const wide = useWideTopBar()
  const hasContent = useDocumentStore(
    (s) => s.doc.objects.length > 0 || s.doc.guides.length > 0 || s.canvases.length > 1,
  )
  return wide && hasContent
}

/** 窄窗口：排版菜单里的「命名排版…」。命名框锚到菜单触发按钮；没开成（没写成）就撤掉标记，免得串到下一次 ⌘S */
export async function keepVersionFromMenu(): Promise<void> {
  useKeepVersionAnchor.getState().setFromMenu(true)
  await runManualSave()
  if (!useTimelineStore.getState().namingOpen) useKeepVersionAnchor.getState().setFromMenu(false)
}

/**
 * 顶栏「命名排版 ⌄」（界面精简提案第 9 条）：保存状态只报告存到了哪，留版本是它旁边单独的一颗。
 * 点击 = ⌘S（`runManualSave`：该写的先写完，写成了才弹命名框；没写成就把话说完，不开框）；
 * 命名框是这颗按钮的 Popover，紧贴按钮下沿——⌘S / ⌥⌘S / 命令面板打开它时也锚在这里（开关是 `timelineStore.namingOpen`）。
 * 按钮收起时（窄窗口 / 空排版）不渲染，`NamedNodeQuickBox` 退回浮动位置。
 */
export function KeepVersionButton() {
  const shown = useKeepVersionButtonShown()
  const setAnchored = useKeepVersionAnchor((s) => s.setAnchored)
  useEffect(() => {
    setAnchored(shown)
    return () => setAnchored(false)
  }, [shown, setAnchored])
  if (!shown) return null
  return <KeepVersionTrigger />
}

/**
 * 收起后的「命名排版」：书签 + 小箭头（与版本对话框里「已命名的版本」同一个书签），名字和 ⌘S 在气泡里。
 * 它同时是 Popover 的触发器，所以要把 Radix 塞进来的 ref 与属性原样转给按钮（`Tip` 自己不转）。
 */
const KeepVersionIconTrigger = forwardRef<HTMLButtonElement, ButtonProps & { label: string; tipHidden: boolean }>(
  function KeepVersionIconTrigger({ label, tipHidden, ...props }, ref) {
    return (
      <Tip label={label} shortcut={keyOf('save')} suppress={tipHidden}>
        <Button ref={ref} size="md" variant="ghost" aria-label={label} {...props} />
      </Tip>
    )
  },
)

function KeepVersionTrigger() {
  const { t } = useTranslation('workspace')
  const open = useTimelineStore((s) => s.namingOpen)
  // 顶栏放不下时（`topBarSqueeze` 第 2 级）只留书签图标
  const iconOnly = useTopBarSqueeze() >= SQUEEZE.keepIcon
  const busyRef = useRef(false)
  const headingId = useId()
  return (
    <Popover
      open={open}
      // 打开只走 `runManualSave`（先冲刷再开框），Radix 触发器自己的「开」忽略；关（Esc / 点外面 / 再点按钮）照常，在途时不关
      onOpenChange={(v) => {
        if (!v && !busyRef.current) closeQuickName()
      }}
      align="start"
      side="bottom"
      offset={4}
      width={360}
      ariaLabel={t('topbar.keepVersion')}
      trigger={
        iconOnly ? (
          <KeepVersionIconTrigger
            label={t('topbar.keepVersion')}
            tipHidden={open}
            data-keep-version
            data-icon-only
            className="shrink-0 gap-0.5 px-1.5 text-ink-2"
            onClick={() => {
              if (!open) void runManualSave()
            }}
          >
            <Bookmark size={ICON_SIZE.sm} aria-hidden />
            <ChevronDown size={ICON_SIZE.xs} className="shrink-0 text-ink-3" aria-hidden />
          </KeepVersionIconTrigger>
        ) : (
          <Button
            size="md"
            variant="ghost"
            data-keep-version
            className="shrink-0 text-ink-2"
            onClick={() => {
              if (!open) void runManualSave()
            }}
          >
            {t('topbar.keepVersion')}
            <ChevronDown size={ICON_SIZE.xs} className="shrink-0 text-ink-3" aria-hidden />
          </Button>
        )
      }
    >
      <div data-timeline-quick-name role="group" aria-labelledby={headingId} className="p-1">
        <QuickNameBody busyRef={busyRef} headingId={headingId} />
      </div>
    </Popover>
  )
}
