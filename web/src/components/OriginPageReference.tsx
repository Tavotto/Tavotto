import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { enginePreviewPngSnapshot } from '@/lib/api'
import { apiUrlFor } from '@/lib/session'
import { useDocumentStore } from '@/store/documentStore'
import { showOriginPageReference, useOriginPageReference } from '@/store/originPageReference'
import type { PanelObject } from '@/types/document'
import { Dialog } from './ui/Dialog'
import { Button } from './ui/Button'

function PageImage({ src, label, native }: { src: string; label: string; native?: boolean }) {
  const { t } = useTranslation('workspace')
  const [failed, setFailed] = useState(false)
  return <figure className="flex w-full min-w-0 flex-col gap-2">
    <figcaption className="type-meta">{label}</figcaption>
    {failed
      ? <p role="status">{t(native ? 'topbar.originThumbnailUnavailable' : 'topbar.originEditedPreviewFailed')}</p>
      : <img data-origin-reference-image={native ? 'native' : 'edited'} src={src} alt={label}
          className="block max-h-[60vh] w-full object-contain object-top" onError={() => setFailed(true)} />}
  </figure>
}

function LocalReference({ png, label }: { png: Blob; label: string }) {
  const [src, setSrc] = useState<string>()
  useEffect(() => {
    const url = URL.createObjectURL(png)
    setSrc(url)
    return () => URL.revokeObjectURL(url)
  }, [png])
  return src && <PageImage key={src} src={src} native label={label} />
}

function OriginalPage({ url }: { url: string }) {
  const { t } = useTranslation('workspace')
  const input = useRef<HTMLInputElement>(null)
  const [original, setOriginal] = useState<File>()
  return <div className="flex min-w-0 flex-col items-start gap-2">
    {original
      ? <LocalReference key={original.name + original.lastModified} png={original} label={original.name} />
      : <PageImage src={url} native label={t('topbar.originSavedThumbnail')} />}
    <input hidden ref={input} type="file" accept="image/png,.png" data-origin-reference-file
      onChange={event => {
        const file = event.target.files?.[0]
        if (file) setOriginal(file)
        event.target.value = ''
      }} />
    <Button variant="secondary" onClick={() => input.current?.click()}>{t('topbar.chooseOriginReferencePng')}</Button>
  </div>
}

function EditedPage({ panel, project }: { panel: PanelObject; project: string | null }) {
  const { t } = useTranslation('workspace')
  const [result, setResult] = useState<{ panel: PanelObject; url?: string }>()
  useEffect(() => {
    if (!panel.chart) return
    const controller = new AbortController()
    void enginePreviewPngSnapshot(panel.fileId, panel.overrides, 800, controller.signal, {
      chart: panel.chart, chart_source: panel.chartSource, render_profile: panel.chartFrame?.renderProfile,
    }, project).then(
      ({ url }) => { if (!controller.signal.aborted) setResult({ panel, url }) },
      () => { if (!controller.signal.aborted) setResult({ panel }) },
    )
    return () => controller.abort()
  }, [panel, project])
  if (!panel.chart) return <p role="status">{t('topbar.originEditedPreviewFailed')}</p>
  if (result?.panel !== panel) return <p role="status">{t('topbar.originEditedPreviewLoading')}</p>
  if (!result.url) return <p role="status">{t('topbar.originEditedPreviewFailed')}</p>
  const label = panel.originProject?.layer
    ? t('topbar.originEditedLayer', { number: panel.originProject.layer })
    : t('topbar.originEditedPage')
  return <PageImage key={result.url} src={result.url} label={label} />
}

export function OriginPageReference() {
  const { t } = useTranslation('workspace')
  const request = useOriginPageReference(s => s.reference)
  const panel = useDocumentStore(s => request?.kind === 'comparison' && request.owner.still()
    ? s.doc.objects.find((p): p is PanelObject => p.type === 'panel' && p.id === request.panelId &&
      p.originProject?.sha256 === request.source.sha256 && p.originProject.page === request.source.page &&
      p.originProject.layer === request.source.layer)
    : undefined)
  useEffect(() => {
    if (request?.kind === 'comparison' && !panel) showOriginPageReference(null)
  }, [request, panel])
  if (!request || (request.kind === 'comparison' && !panel?.originProject)) return null
  const ref = panel?.originProject
  const url = ref && request.kind === 'comparison' && apiUrlFor(
    '/api/assets/origin-preview/' + encodeURIComponent(ref.sha256) + (ref.page ? '?page=' + encodeURIComponent(ref.page) : ''), request.owner.pj)
  return <Dialog open anchor="origin-page-reference" onOpenChange={open => { if (!open) showOriginPageReference(null) }}
    size={url ? 'xl' : 'sm'} title={t(url ? 'topbar.compareOriginPage' : 'topbar.viewOriginThumbnail')}
    description={request.kind === 'thumbnail' ? request.name : panel?.fileId}>
    {request.kind === 'thumbnail' ? <LocalReference png={request.png} label={t('topbar.originSavedThumbnail')} /> : panel && url && (
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <OriginalPage key={url} url={url} />
        <EditedPage panel={panel} project={request.owner.pj} />
      </div>
    )}
  </Dialog>
}
