import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { sniffImageMime } from '@/lib/aiAttachments'
import { enginePreviewPngSnapshot } from '@/lib/api'
import { apiUrlFor } from '@/lib/session'
import { useDocumentStore } from '@/store/documentStore'
import { showOriginPageReference, useOriginPageReference } from '@/store/originPageReference'
import type { PanelObject } from '@/types/document'
import { Dialog } from './ui/Dialog'
import { Button } from './ui/Button'

function PageImage({ src, label, kind, caption = true, action }: {
  src?: string; label: string; kind: 'native' | 'file' | 'edited'; caption?: boolean
  /** 图下方的按钮；读不出图时跟着提示一起居中 */
  action?: ReactNode
}) {
  const { t } = useTranslation('workspace')
  const [failed, setFailed] = useState(false)
  return <figure className="flex w-full min-w-0 flex-col gap-2">
    {caption && <figcaption className="type-meta">{label}</figcaption>}
    {failed || !src
      ? <div className="flex min-h-56 flex-col items-center justify-center gap-3"><p role="status" className="type-meta">{kind === 'file' ? t('topbar.originReferencePngFailed')
        : t(kind === 'native' ? 'topbar.originThumbnailUnavailable' : 'topbar.originEditedPreviewFailed')}</p>{action}</div>
      : <img data-origin-reference-image={kind === 'edited' ? 'edited' : 'native'} src={src} alt={label}
          className="block max-h-[60vh] w-full object-contain object-top" onError={() => setFailed(true)} />}
    {!failed && src && action && <div>{action}</div>}
  </figure>
}

function LocalReference({ png, label, caption, action }: { png: Blob; label: string; caption?: boolean; action?: ReactNode }) {
  const [image, setImage] = useState<{ png: Blob; url?: string }>()
  useEffect(() => {
    let active = true
    const reader = new FileReader()
    reader.onloadend = () => {
      if (!active) return
      const data = reader.result
      const url = typeof data === 'string' && data.startsWith('data:image/png;base64,') ? data : undefined
      setImage({ png, url })
    }
    // Check the bytes before reading the whole file. Only encode a PNG, regardless of the picker's MIME type.
    void png.slice(0, 8).arrayBuffer().then(header => {
      if (!active) return
      if (sniffImageMime(new Uint8Array(header)) !== 'image/png') {
        setImage({ png })
        return
      }
      reader.readAsDataURL(png.slice(0, png.size, 'image/png'))
    }).catch(() => { if (active) setImage({ png }) })
    return () => {
      active = false
      reader.abort()
    }
  }, [png])
  if (image?.png !== png) return null
  return <PageImage src={image.url} kind={png instanceof File ? 'file' : 'native'} label={label} caption={caption} action={action} />
}

function OriginalPage({ url }: { url: string }) {
  const { t } = useTranslation('workspace')
  const input = useRef<HTMLInputElement>(null)
  const [original, setOriginal] = useState<File>()
  const choose = <Button variant="secondary" onClick={() => input.current?.click()}>{t('topbar.chooseOriginReferencePng')}</Button>
  return <div className="flex min-w-0 flex-col items-start gap-2">
    {original
      ? <LocalReference png={original} label={original.name} action={choose} />
      : <PageImage src={url} kind="native" label={t('topbar.originSavedThumbnail')} action={choose} />}
    <input hidden ref={input} type="file" accept="image/png,.png" data-origin-reference-file
      onChange={event => {
        const file = event.target.files?.[0]
        if (file) setOriginal(file)
        event.target.value = ''
      }} />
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
  const label = panel.originProject?.layer
    ? t('topbar.originEditedLayer', { number: panel.originProject.layer })
    : t('topbar.originEditedPage')
  // 渲染中 / 失败也保留这一栏的标题，与左边那张对齐
  if (panel.chart && result?.panel !== panel) return <figure className="flex w-full min-w-0 flex-col gap-2">
    <figcaption className="type-meta">{label}</figcaption>
    <p role="status" className="type-meta flex min-h-56 items-center justify-center">{t('topbar.originEditedPreviewLoading')}</p>
  </figure>
  return <PageImage key={result?.url} src={panel.chart ? result?.url : undefined} kind="edited" label={label} />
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
    {request.kind === 'thumbnail' ? <LocalReference png={request.png} label={t('topbar.originSavedThumbnail')} caption={false} /> : panel && url && (
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <OriginalPage key={url} url={url} />
        <EditedPage panel={panel} project={request.owner.pj} />
      </div>
    )}
  </Dialog>
}
