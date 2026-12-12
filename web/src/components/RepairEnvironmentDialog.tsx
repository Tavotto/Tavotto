import { useEffect, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import { isRepairRunning, useDepRepairStore } from '@/store/depRepairStore'
import { useRenderFailureCardStore } from '@/store/renderFailureCardStore'
import type { FailureGroup } from '@/lib/renderFailureCard'
import { DependencyRepairCard } from './DependencyRepairCard'

/**
 * 「准备环境」对话框的单包修复形态（右下角失败卡 `RenderFailureCard` 的「一键修复」打开它）。
 *
 * 缺好几个包时后端走跑前检查，弹的是 `DependencyPrepareDialog`；缺**一个**包时修复入口原本只在右侧属性栏
 * （`DependencyRepairCard`）。这里不另造一套安装流程：同一个标题、同一个外壳，正文就是那张修复卡本身——
 * 披露、授权（`planMatchesDisclosure`）、进度、取消、重试、改用已有解释器都是它的，一个字不重写，
 * 所以任何授权披露（ADR 0019）都照旧先显示、用户在这里点下去才开始。
 *
 * **点一次就开始**：失败卡上那颗「一键修复」就是用户的那一下，对话框一开、修复卡起点齐了就替他点主按钮（`autoStart`），
 * 进度 / 取消 / 结果 / 重试都在这里；要先看一眼的（要下载私有 Python、已有计划或进度、被钉住的解释器）仍停在原来的界面上。
 * 装完后 `depRepairStore` 的收尾（`retryEnvironmentFailures`）把所有缺这个包的图一起重新渲染；
 * 那一组失败消失（渲染态里不再有 error）时这个对话框自己关。进行中不许点外面 / Esc 关（取消在卡里）。
 * 「稍后」只关框，不动 `depRepairStore` 的状态（属性栏那张卡的计划 / 进度不受影响）。
 */
export function RepairEnvironmentDialog() {
  const { t } = useTranslation('errors')
  const key = useRenderFailureCardStore((s) => s.dialogGroup)
  const groups = useRenderFailureCardStore((s) => s.groups)
  const close = useRenderFailureCardStore((s) => s.closeDialog)
  const progress = useDepRepairStore((s) => s.progress)
  const busy = useDepRepairStore((s) => s.busy)
  const group = key ? groups.find((g) => g.key === key) : undefined
  const offer = group?.lead.render.dependencyRepair ?? null
  const open = !!group && !!offer
  // 那一组没了（装好重渲染成功 / 图被删 / 切项目）：记着「开着」没有意义，收掉
  useEffect(() => {
    if (key && !open) close()
  }, [key, open, close])
  // 关的那 90ms 里这一组已经没了：正文按最后一份画，不闪空壳
  const last = useRef<FailureGroup | undefined>(undefined)
  if (group && offer) last.current = group
  const shown = group ?? last.current
  const shownOffer = shown?.lead.render.dependencyRepair ?? null
  const running = isRepairRunning(progress) || busy
  if (!shown || !shownOffer) return null
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => {
        if (!v && !running) close()
      }}
      onEscape={running ? undefined : close}
      // 标题与跑前授权框同一个名词短语
      title={t('engine.dependencyPrepareHeading')}
      size="md"
      busy={running}
      anchor="render-failure-repair"
      footer={{
        secondary: (
          <Button variant="secondary" size="lg" data-render-failure-repair-later disabled={running} onClick={close}>
            {t('engine.dependencyPrepareLater')}
          </Button>
        ),
      }}
    >
      <div data-render-failure-repair={shown.module}>
        <DependencyRepairCard offer={shownOffer} module={shown.module} script={shownOffer.script} autoStart />
      </div>
    </Dialog>
  )
}
