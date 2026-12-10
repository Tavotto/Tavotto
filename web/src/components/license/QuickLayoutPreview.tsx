import { Suspense, lazy, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { LayoutGrid } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Button } from '@/components/ui/Button'
import { Segmented } from '@/components/ui/Segmented'
import { PRO_NAME } from '@/lib/brand'
import { SCENE_DEFAULT, SCENE_H, SCENE_TEMPLATES, SCENE_W, type SceneTemplate } from '@/lib/layoutSketchScene'
import { useEffectiveTheme } from '@/lib/theme'
import { useUiStore } from '@/store/uiStore'
import { TitaniumStar } from './ProRailMark'

// 小动画连同 vendor/stageshow 整块按需加载：没点开预览的会话一个字节都不下（舞台只许由 components/hints 引用）
const QuickLayoutScene = lazy(() => import('@/components/hints/QuickLayoutScene'))

/**
 * 没解锁「一键排版」的用户点按钮时，原位弹出的预览浮层（ADR 0199 修订「示意预览」）。
 *
 * - 浮层主体是一段 stage view 小动画（场景在 `components/hints/QuickLayoutScene`）：先摆一组随意乱放的示例示意图，
 *   光标点「一键排版」，过渡到排好的状态——同行绘图框下边、同列左边对齐，字号统一，序号 (a)(b)… 落位。
 *   与画布上有几张图、是什么图都无关（2026-12-10 维护者定：用示意图，不用真图），所以没有「至少两张图」的前提。
 *   模板胶囊：点一个就从乱放状态重播、排成那个版式；示例图张数跟着模板走（2 / 3 / 4 张）。
 *   减少动态效果时直接显示排好的终态。几何见 `lib/layoutSketchScene` 纯函数。
 *   这只是示意：不写文档、不求解、**不请求 `/api/pro/*`**（授权判断只在后端，ADR 0199 §九）；浮层里明确写着「示意图」。
 * - 按钮一主一次：本期只有「了解 Pro」（打开左轨「Pro」那一页），所以它是主按钮；
 *   以后接「免费试用一次」（服务端发放，见 ADR 0199 修订）从 `tryOnce` 插槽进来，那时「了解 Pro」自动退成次按钮。
 */
export function QuickLayoutPreview({ tryOnce }: { tryOnce?: ReactNode }) {
  const { t } = useTranslation('workspace')
  const theme = useEffectiveTheme()
  const [template, setTemplate] = useState<SceneTemplate>(SCENE_DEFAULT)
  // 点一下舞台重播（动画只演一遍，看漏了可以再看）
  const [replay, setReplay] = useState(0)
  const learn = () => {
    const ui = useUiStore.getState()
    ui.setSettingsOpen(false)
    ui.setProOpen(true)
  }

  return (
    <div className="flex flex-col gap-3 p-1" data-quick-layout-preview>
      <div className="flex flex-col gap-1">
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 type-title text-ink">
            <LayoutGrid size={ICON_SIZE.sm} className="text-ink-3" />
            {t('quickLayout.previewTitle')}
          </span>
          <span className="inline-flex items-center gap-1 type-caption text-ink-2" data-quick-layout-pro-mark>
            <TitaniumStar size={ICON_SIZE.sm} />
            {PRO_NAME}
          </span>
        </div>
        <p className="type-caption text-ink-2">{t('quickLayout.previewBody', { pro: PRO_NAME })}</p>
      </div>
      <Segmented
        className="w-full"
        ariaLabel={t('quickLayout.previewTitle')}
        value={template}
        onChange={setTemplate}
        items={SCENE_TEMPLATES.map((tpl) => ({ value: tpl, label: t(`quickLayout.template.${tpl}`) }))}
      />
      {/* 舞台高度固定（按设计比例预留），换模板 / 懒加载期间浮层都不变大 */}
      <div
        className="overflow-hidden rounded-md bg-canvas"
        style={{ aspectRatio: `${SCENE_W} / ${SCENE_H}` }}
        role="img"
        aria-label={t('quickLayout.previewNote')}
        data-quick-layout-sketch={template}
        onClick={() => setReplay((n) => n + 1)}
      >
        <Suspense fallback={null}>
          <QuickLayoutScene key={`${template}-${replay}`} template={template} theme={theme} />
        </Suspense>
      </div>
      <div className="flex items-center justify-between gap-3">
        <p className="type-caption min-w-0">{t('quickLayout.previewNote')}</p>
        <div className="flex shrink-0 items-center gap-2">
          {tryOnce}
          <Button variant={tryOnce ? 'secondary' : 'primary'} size="md" onClick={learn} data-quick-layout-learn>
            {t('quickLayout.learnPro', { pro: PRO_NAME })}
          </Button>
        </div>
      </div>
    </div>
  )
}
