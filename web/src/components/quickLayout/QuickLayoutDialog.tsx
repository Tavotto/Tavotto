import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Dialog } from '@/components/ui/Dialog'
import { Tip } from '@/components/ui/Tooltip'
import { CandidateArea, type CandidateAreaProps } from './CandidateArea'
import { LayoutOptionsRail, type LayoutOptionsRailProps } from './LayoutOptionsRail'

export interface QuickLayoutDialogProps
  extends Omit<CandidateAreaProps, 'zoom' | 'onZoom'>,
    LayoutOptionsRailProps {
  open: boolean
  onClose: () => void
  /** 排不下时能换到的更宽一档；`null` = 没有更宽的可换（已是整页 / 保持画布），只说一句 */
  widen: 'double' | 'page' | null
  /** 换宽度帮不上时的原因（已是当前语言）；有它就不给按钮 */
  blocked?: string
  onWiden: (target: 'double' | 'page') => void
}

/** 一键排版的格子版面板：左边候选，右边一窄栏选项与唯一的主按钮。数据与请求在调用方。 */
export function QuickLayoutDialog(p: QuickLayoutDialogProps) {
  const { t } = useTranslation('workspace')
  const [zoom, setZoom] = useState(false)
  const empty = !p.stale && p.candidates?.length === 0
  const current = p.candidates?.find((c) => c.id === p.selected) ?? p.candidates?.[0]
  const ready = !p.stale && current?.preview != null
  const close = () => {
    setZoom(false)
    p.onClose()
  }
  return (
    <Dialog
      open={p.open}
      onOpenChange={(open) => !open && close()}
      onEscape={() => (zoom ? setZoom(false) : close())}
      title={t('canvasTools.quickLayout')}
      chrome="shell"
      width="90vw"
      height="88vh"
      anchor="quick-layout"
    >
      <div className="flex min-h-0 flex-1 max-[819px]:flex-col">
        <div className="relative flex min-h-0 min-w-0 flex-1 flex-col">
          <CandidateArea {...p} zoom={zoom} onZoom={setZoom} />
          {empty && (
            <p role="status" className="absolute inset-0 m-0 flex items-center justify-center px-6 text-center text-base text-ink-2">
              {p.blocked ?? t(`quickLayout.panel.${p.widen === 'double' ? 'noFit' : p.widen === 'page' ? 'noFitPage' : 'noFitReduce'}`)}
            </p>
          )}
        </div>
        <aside className="flex w-60 shrink-0 flex-col border-l border-border max-[819px]:max-h-[38%] max-[819px]:w-full max-[819px]:border-l-0 max-[819px]:border-t">
          <div className="flex min-h-0 flex-1 flex-col gap-8 overflow-y-auto px-4 py-4">
            <LayoutOptionsRail {...p} />
          </div>
          <div className="px-4 pb-4 pt-2 max-[819px]:border-t max-[819px]:border-border max-[819px]:pt-3">
            {empty && p.widen && !p.blocked ? (
              <Button variant="primary" size="lg" className="w-full justify-center" data-layout-widen={p.widen} onClick={() => p.onWiden(p.widen!)}>
                {t(p.widen === 'double' ? 'quickLayout.panel.useDouble' : 'quickLayout.panel.usePage')}
              </Button>
            ) : empty ? null : (
              <Tip label={t('quickLayout.panel.undoTip')} side="left">
                <Button variant="primary" size="lg" className="w-full justify-center" data-layout-apply disabled={!ready} onClick={() => current && p.onApply(current.id)}>
                  {t('quickLayout.panel.apply')}
                </Button>
              </Tip>
            )}
          </div>
        </aside>
      </div>
    </Dialog>
  )
}
