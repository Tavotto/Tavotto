import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { ICON_SIZE } from '@/components/ui/Icon'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { Spinner } from '@/components/ui/Spinner'
import { SummaryRow } from '@/components/ui/SummaryRow'
import { useFirstBuildFiles, useRenderProgress } from '@/hooks/useRenderProgress'
import { stemOf } from '@/lib/panelStem'
import { useDocumentStore } from '@/store/documentStore'
import { stopBuildOf } from '@/store/renderScheduler'

/**
 * 首次构建的进度只在这里说一次（界面精简提案 4）：每张图一行（转圈 + 图名 + 「停止」），
 * 下面一行「运行详情」按需展开阶段与用时。画布角标、属性栏、顶栏胶囊不再各说一遍。
 * 失败不在这里说——失败由右下角的失败卡指到具体的图并给重试（`RenderFailureCard`）。
 * 句子只来自 `useRenderProgress`（阶段 / 用时），这里不做第二份判据。
 */
export function useFileTitle(fileId: string): string {
  const name = useDocumentStore((s) => {
    const p = s.doc.objects.find((o) => o.type === 'panel' && o.fileId === fileId)
    return p?.type === 'panel' ? p.name : undefined
  })
  return name || stemOf(fileId)
}

function BuildRow({ fileId }: { fileId: string }) {
  const { t } = useTranslation('workspace')
  const title = useFileTitle(fileId)
  return (
    <li data-build-row={fileId} className="flex h-9 items-center gap-2 px-3">
      <Spinner size={ICON_SIZE.sm} className="text-ink-3" />
      <span className="min-w-0 flex-1 text-sm text-ink" title={title}>
        <MiddleEllipsis text={title} title={false} />
      </span>
      <Button
        variant="secondary"
        size="sm"
        data-build-stop
        title={t('buildList.stopHint')}
        onClick={() => stopBuildOf(fileId)}
      >
        {t('buildList.stop')}
      </Button>
    </li>
  )
}

function DetailLine({ fileId }: { fileId: string }) {
  const { t } = useTranslation('workspace')
  const title = useFileTitle(fileId)
  const progress = useRenderProgress(fileId, true, t('buildList.building'))
  return (
    <li data-build-detail={fileId} className="text-xs text-ink-3">
      <span className="text-ink-2">{title}</span> · {progress.text}
    </li>
  )
}

export function BuildProgressList() {
  const { t } = useTranslation('workspace')
  const files = useFirstBuildFiles()
  const [open, setOpen] = useState(false)
  if (files.length === 0) return null
  return (
    <section data-build-progress className="shrink-0 pb-2">
      <div className="flex items-baseline justify-between gap-2 px-3 pb-1 pt-1">
        <h3 className="type-section">{t('buildList.title')}</h3>
        <span className="text-xs text-ink-3">{t('buildList.count', { count: files.length })}</span>
      </div>
      <ul className="flex flex-col">
        {files.map((id) => <BuildRow key={id} fileId={id} />)}
      </ul>
      <SummaryRow
        className="mt-1"
        data-build-details
        label={t('buildList.details')}
        open={open}
        onToggle={() => setOpen((v) => !v)}
      >
        <ul className="flex flex-col gap-1 pb-1">
          {files.map((id) => <DetailLine key={id} fileId={id} />)}
        </ul>
      </SummaryRow>
    </section>
  )
}
