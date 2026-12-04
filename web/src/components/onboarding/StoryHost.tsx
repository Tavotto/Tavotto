import { useEffect, useRef, useState, type DragEvent, type KeyboardEvent } from 'react'
import { createPortal } from 'react-dom'
import { useTranslation } from 'react-i18next'
import { PRODUCT_NAME } from '@/lib/brand'
import { finishStory, leaveStory, storyStationDone } from '@/lib/onboarding/tutorial'
import { dragHasFiles } from '@/lib/scriptImport'
import { useOnboardingStore } from '@/store/onboardingStore'
import { useProjectStore } from '@/store/projectStore'
import { useTelemetryStore } from '@/store/telemetryStore'
import { STATUS_AUTO_DISMISS_MS } from '@/store/uiStore'
import { useAutoOpen } from './autoOpen'
import { StoryOnboarding } from './story/StoryOnboarding'

/**
 * 故事线新手引导的根（ADR 0229 第 5 层，替换三步原生教程 `NativeTutorial`）。
 *
 * 盖在主页 / 工作台上的一整层（portal 到 body，`z-overlay`；对话框照常压在它上面），打开期间应用根 `#root` 设成
 * `inert`——底下的工作台点不到、Tab 不进去、读屏读不到。状态只在 `onboardingStore`（`surface === 'story'` 时显示）。
 *
 * 与旧教程层同样的四条边界：
 *   * **外部文件进不来**：系统拖进来的文件在这一层拒收（`dropEffect = 'none'`，不读 `DataTransfer.files`），只说一句；
 *     主页的壳拖放订阅另有一道闸（这一层开着就不认）；
 *   * **按键不漏到底下**：这一层里的按键不冒泡到 window，工作台的快捷键不在看不见的画布上生效；
 *   * **收起不留东西**：监听、`inert`、计时器随卸载清掉；
 *   * **让位匿名统计询问**：`telemetryStore.askOpen` 为真时只铺底色，不挂引导、不进场、不抢焦点；用户表态之后才开始。
 *     「有新版本」对话框本身让位于统计询问（`UpdateNoticeDialog`），之后照常压在这一层上面（与旧教程层相同）。
 *
 * 进引导那一刻项目开着（从帮助菜单 / 顶栏胶囊 / 命令面板进来）：收尾主按钮是「回到〈项目名〉」，走完或跳过都不动
 * 原项目、最近项目、默认项目与已有连接（舞台用的是独立的示例副本，ADR 0229 §3a）。
 */
export function StoryHost() {
  const surface = useOnboardingStore((s) => s.surface)
  useAutoOpen()
  const on = surface === 'story'
  useInertApp(on)
  if (!on) return null
  return createPortal(<StoryLayer />, document.body)
}

/** 引导层开着时，底下的应用整片 inert（点不到、Tab 不进、读屏不读）；收起时原样还回去 */
function useInertApp(on: boolean): void {
  useEffect(() => {
    const root = document.getElementById('root')
    if (!on || !root || root.hasAttribute('inert')) return
    root.setAttribute('inert', '')
    return () => root.removeAttribute('inert')
  }, [on])
}

function StoryLayer() {
  const { t } = useTranslation('dialogs')
  const consentPending = useTelemetryStore((s) => s.askOpen)
  const [externalNotice, setExternalNotice] = useState(false)
  const layer = useRef<HTMLDivElement>(null)
  // 进引导那一刻开着的项目（只取一次）：收尾回到它
  const [returnTo] = useState<{ name: string } | null>(() => {
    const ps = useProjectStore.getState()
    return ps.phase === 'open' && ps.project?.open ? { name: ps.project.name } : null
  })

  useEffect(() => {
    if (!externalNotice) return
    const timer = window.setTimeout(() => setExternalNotice(false), STATUS_AUTO_DISMISS_MS)
    return () => window.clearTimeout(timer)
  }, [externalNotice])

  // 焦点绝不留在底下那个已经 inert 的界面里：引导自己把焦点放到标题上；还在等统计询问时落在整层上（不抢询问框的焦点：
  // 询问框是另一棵 portal 里的模态，它自己持有焦点）。收起时还给打开前的那个元素
  useEffect(() => {
    if (consentPending) return
    const raf = requestAnimationFrame(() => {
      if (layer.current && !layer.current.contains(document.activeElement)) layer.current.focus({ preventScroll: true })
    })
    return () => cancelAnimationFrame(raf)
  }, [consentPending])
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    return () => {
      queueMicrotask(() => {
        if (before?.isConnected && !before.closest('[inert]')) before.focus({ preventScroll: true })
      })
    }
  }, [])

  const refuseFiles = (e: DragEvent) => {
    if (!dragHasFiles(e.dataTransfer.types)) return
    e.preventDefault()
    e.dataTransfer.dropEffect = 'none'
    setExternalNotice(true)
  }
  // 引导层自己处理完的按键不再冒泡到 window：工作台的快捷键不该在看不见的画布上生效
  const isolateKeys = (e: KeyboardEvent) => e.stopPropagation()

  return (
    <div
      ref={layer}
      role="dialog"
      aria-modal="true"
      aria-label={t('onboarding.shell.label', { product: PRODUCT_NAME })}
      data-story-host=""
      data-waiting-consent={consentPending || undefined}
      tabIndex={-1}
      className="fixed inset-0 z-overlay flex flex-col bg-bg text-ink outline-none"
      onDragEnter={refuseFiles}
      onDragOver={refuseFiles}
      onDrop={refuseFiles}
      onKeyDown={isolateKeys}
    >
      {!consentPending && (
        <StoryOnboarding
          returnTo={returnTo}
          onStationDone={storyStationDone}
          onLeave={leaveStory}
          onFinish={(intent) => finishStory(intent)}
          onReturn={() => finishStory(null)}
        />
      )}
      <div role="status" aria-live="polite" data-story-external-notice="" className="pointer-events-none fixed inset-x-0 bottom-6 flex justify-center px-4">
        {externalNotice && (
          <span className="animate-rise-in rounded-full bg-ink px-4 py-2 text-base text-surface shadow-pop">
            {t('onboarding.shell.externalFile', { product: PRODUCT_NAME })}
          </span>
        )}
      </div>
    </div>
  )
}
