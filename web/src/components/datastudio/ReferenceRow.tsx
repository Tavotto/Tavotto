import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Row } from '@/components/ui/Field'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Image as ImageIcon, X } from '@/components/ui/icons'
import { Spinner } from '@/components/ui/Spinner'
import { cn } from '@/lib/utils'
import { useDataFigureStore } from '@/store/dataFigureStore'

const ACCEPT = 'image/png,image/jpeg,image/webp'

/**
 * 右栏「参考图」上传框：点选、拖入或直接粘贴一张论文图；加图前后框一样高，下面的行不跳。，首选图就照它的画法与配色画；× 去掉，回到原来的首选。
 * 下面固定一行小字：没有图时是外发说明（维护者 2026-12-25 逐字批准，`reference.privacy`，一个字不改），有图后换成照着做到了什么。
 */
export function ReferenceRow({ label, labelWidth, disabled }: { label: React.ReactNode; labelWidth: number; disabled: boolean }) {
  const { t } = useTranslation('ai')
  const reference = useDataFigureStore((s) => s.reference)
  const state = useDataFigureStore((s) => s.referenceState)
  const result = useDataFigureStore((s) => s.lookResult)
  // 首选图还没画出来时不先报「已按……绘制」
  const loading = useDataFigureStore((s) => s.phase === 'loading' || (s.candidates[0] !== undefined && !['ready', 'failed'].includes(s.thumbs[s.candidates[0].id] ?? '')))
  const input = useRef<HTMLInputElement>(null)
  const [dropping, setDropping] = useState(false)
  const add = (file: File | undefined) => file && void useDataFigureStore.getState().setReference(file)

  // 从论文 PDF 截的图多半在剪贴板里：这一页上直接粘贴就行。正在打字的输入框自己接，不抢
  useEffect(() => {
    if (disabled) return
    const onPaste = (e: ClipboardEvent) => {
      if ((e.target as HTMLElement | null)?.closest?.('input, textarea, [contenteditable="true"]')) return
      const file = Array.from(e.clipboardData?.files ?? []).find((f) => ACCEPT.split(',').includes(f.type))
      if (!file) return
      e.preventDefault()
      e.stopPropagation()
      void useDataFigureStore.getState().setReference(file)
    }
    window.addEventListener('paste', onPaste, true)
    return () => window.removeEventListener('paste', onPaste, true)
  }, [disabled])

  const unmet = result?.unmet.filter((u) => u !== 'chart') ?? []
  const line =
    state === 'reading'
      ? t('dataFigureV2.reference.reading')
      : state
        ? t(`dataFigureV2.reference.error.${state}`)
        : !reference
          ? t('dataFigureV2.reference.privacy')
          : loading || !result
            ? t('dataFigureV2.reference.reading')
            : !result.matched
              ? t(`dataFigureV2.reference.${!result.known ? 'unknown' : result.colors ? 'colorsOnly' : 'noMatch'}`)
              : unmet.length > 0
                ? t('dataFigureV2.reference.partly', { items: unmet.map((u) => t(`dataFigureV2.reference.unmet.${u}`)).join(t('dataFigureV2.confirm.join')) })
                : reference.panels > 1
                  ? t('dataFigureV2.reference.panels')
                  : t(result.colors ? 'dataFigureV2.reference.matched' : 'dataFigureV2.reference.matchedChart')

  return (
    <div data-data-role="reference" className="mb-3 flex flex-col gap-1">
      <Row label={label} labelWidth={labelWidth} align="start">
        <input
          ref={input}
          type="file"
          accept={ACCEPT}
          hidden
          data-reference-input
          onChange={(e) => {
            add(e.target.files?.[0])
            e.target.value = '' // 同一个文件去掉再选也要触发
          }}
        />
        <div
          className="relative min-w-0 flex-1"
          onDragOver={(e) => {
            if (disabled || !Array.from(e.dataTransfer?.types ?? []).includes('Files')) return
            e.preventDefault()
            e.stopPropagation() // 拖进框里的图只归这个框，不让外层当成导入文件
            setDropping(true)
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDropping(false)
          }}
          onDrop={(e) => {
            setDropping(false)
            const file = e.dataTransfer?.files?.[0]
            if (disabled || !file) return
            e.preventDefault()
            e.stopPropagation()
            add(file)
          }}
        >
          <button
            type="button"
            data-reference-pick
            disabled={disabled}
            aria-label={t(reference ? 'dataFigureV2.reference.replace' : 'dataFigureV2.reference.label')}
            title={reference ? `${reference.name} · ${t('dataFigureV2.reference.replace')}` : t('dataFigureV2.reference.hint')}
            onClick={() => input.current?.click()}
            className={cn(
              'flex h-24 w-full items-center justify-center overflow-hidden rounded-md border outline-none transition-colors focus-visible:focus-ring disabled:cursor-default',
              reference ? 'border-border' : 'flex-col gap-1.5 border-dashed border-border-strong text-ink-3 hover:bg-surface-hover hover:text-ink',
              dropping && 'border-solid border-ink-3 bg-surface-hover',
            )}
          >
            {reference ? (
              <span className="flex h-full w-full items-center justify-center bg-paper p-1.5">
                <img src={reference.image} alt={reference.name} draggable={false} className={cn('max-h-full max-w-full object-contain transition-opacity', state === 'reading' && 'opacity-25')} />
              </span>
            ) : state === 'reading' ? null : (
              <>
                <ImageIcon size={ICON_SIZE.md} aria-hidden />
                <span className="text-sm">{t('dataFigureV2.reference.add')}</span>
              </>
            )}
          </button>
          {state === 'reading' && (
            <span aria-hidden className="pointer-events-none absolute inset-0 flex items-center justify-center text-paper-ink-2">
              <span className="flex size-8 items-center justify-center rounded-full bg-paper">
                <Spinner size={ICON_SIZE.md} />
              </span>
            </span>
          )}
          {reference && state !== 'reading' && (
            <button
              type="button"
              data-reference-remove
              disabled={disabled}
              aria-label={t('dataFigureV2.reference.remove')}
              title={t('dataFigureV2.reference.remove')}
              onClick={() => useDataFigureStore.getState().clearReference()}
              className="absolute top-1 right-1 flex size-6 items-center justify-center rounded-sm bg-paper/90 text-paper-ink-3 outline-none hover:text-paper-ink focus-visible:focus-ring-inset"
            >
              <X size={ICON_SIZE.xs} aria-hidden />
            </button>
          )}
        </div>
      </Row>
      <p data-reference-line role="status" className="pl-[calc(56px+1rem)] text-xs text-balance text-ink-3">
        {line}
      </p>
    </div>
  )
}
