import { Suspense, lazy, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { LayoutGrid } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Button } from '@/components/ui/Button'
import { PRO_NAME } from '@/lib/brand'
import { SCENE_H, SCENE_W } from '@/lib/quickLayoutDemo'
import { useEffectiveTheme } from '@/lib/theme'
import { useUiStore } from '@/store/uiStore'
import { TitaniumStar } from './ProRailMark'

// 小动画连同 vendor/stageshow 整块按需加载：没点开预览的会话一个字节都不下（舞台只许由 components/hints 引用）
const QuickLayoutScene = lazy(() => import('@/components/hints/QuickLayoutScene'))

/**
 * 没解锁「一键排版」的用户点按钮时，原位弹出的预览浮层（ADR 0199 修订「示意预览」）。
 *
 * - 浮层主体是**一个**场景的 stage view 小动画（`components/hints/QuickLayoutScene`）：四张示例科研图（matplotlib 预渲染的静态 SVG，
 *   生成脚本 `scripts/gen_quick_layout_preview_assets.py`）先乱放——图幅、字号不一，绘图框错开，微微歪斜；光标点「一键排版」，
 *   过渡到 Pro 真会做的结果：2 × 2 网格、绘图框对齐、字号统一、序号 (a)(b)… 落位。点一下舞台可重播；减少动态效果时直接显示排好的终态。
 *   与画布上有几张图无关（2026-12-10 维护者定）；没有模板胶囊，也没有说明文字——「示意图」脚注去掉了（图是真渲染的示例，不是线条示意）。
 *   不写文档、不求解、**不请求 `/api/pro/*`**（授权判断只在后端，ADR 0199 §九）。
 * - 按钮一主一次：本期只有「了解 Pro」（打开左轨「Pro」那一页），所以它是主按钮；
 *   以后接「免费试用一次」（服务端发放，见 ADR 0199 修订）从 `tryOnce` 插槽进来，那时「了解 Pro」自动退成次按钮。
 */
export function QuickLayoutPreview({ tryOnce }: { tryOnce?: ReactNode }) {
  const { t } = useTranslation('workspace')
  const theme = useEffectiveTheme()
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
      {/* 舞台高度固定（按设计比例预留），懒加载期间浮层不变大 */}
      <div
        className="overflow-hidden rounded-md bg-canvas"
        style={{ aspectRatio: `${SCENE_W} / ${SCENE_H}` }}
        role="img"
        aria-label={t('quickLayout.previewTitle')}
        data-quick-layout-sketch
        onClick={() => setReplay((n) => n + 1)}
      >
        <Suspense fallback={null}>
          <QuickLayoutScene key={replay} theme={theme} />
        </Suspense>
      </div>
      <div className="flex items-center justify-end gap-3">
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
