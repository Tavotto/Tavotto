import { useTranslation } from 'react-i18next'
import { formatMessage } from '@/i18n'
import { finishOriginPageChoice, useOriginPagePicker } from '@/store/originPagePicker'
import { Button } from './ui/Button'
import { Dialog } from './ui/Dialog'

export function OriginPagePicker() {
  const { t } = useTranslation('workspace')
  const request = useOriginPagePicker(s => s.request)
  if (!request) return null
  const withImages = request.thumbnails.size > 0
  const { layers } = request
  return (
    <Dialog open onOpenChange={open => { if (!open) finishOriginPageChoice(null) }}
      title={layers ? t('topbar.chooseOriginLayer') : t('topbar.chooseOriginPage')}
      description={layers ? (
        <>
          <p>{t('topbar.originLayerScope', { page: request.name, total: layers.total, missing: layers.missing })}</p>
          {layers.reason && <p className="mt-1.5">{formatMessage(layers.reason)}</p>}
        </>
      ) : request.name} size="sm">
      <div className={withImages ? 'grid grid-cols-2 gap-2' : 'flex flex-col items-stretch gap-1'}>
        {request.pages.map(page => {
          const src = request.thumbnails.get(page)
          return (
            <Button key={page} variant="secondary" onClick={() => finishOriginPageChoice(page)}
              className={withImages ? 'h-auto min-w-0 flex-col gap-1 overflow-hidden rounded-md p-2' : undefined}>
              {src && <img key={src} src={src} alt="" loading="lazy" className="h-20 w-full object-contain"
                onError={event => { event.currentTarget.hidden = true }} />}
              <span className="max-w-full truncate">{layers ? t('topbar.originLayerNumber', { number: page }) : page}</span>
            </Button>
          )
        })}
      </div>
      {!layers && request.pages.length > 1 && (
        <Button variant="secondary" data-open-all-origin-pages className="mt-3" onClick={() => finishOriginPageChoice(request.pages)}>
          {t('topbar.openAllOriginPages', { total: request.pages.length })}
        </Button>
      )}
    </Dialog>
  )
}
