import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Row } from '@/components/ui/Field'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Image as ImageIcon, X } from '@/components/ui/icons'
import { Spinner } from '@/components/ui/Spinner'
import { cn } from '@/lib/utils'
import { useDataFigureStore } from '@/store/dataFigureStore'

const ACCEPT = 'image/png,image/jpeg,image/webp'
/** 正在出备选的几个阶段：别的阶段（没有可画的、失败、已取消）不会再有结果，不能一直写「正在分析」 */
const WORKING = ['reading', 'loading']
/** 盖在数据页上的东西：开着时粘贴的图是给它的 */
const OVERLAYS = '[role="dialog"], [role="alertdialog"], [aria-modal="true"], dialog[open], [role="menu"]'

/** 粘贴落在数据页上吗：焦点在文件列表、主区或右栏里（或哪儿都没有焦点），上面也没有盖着弹窗。图会发给 AI，拿不准就不接 */
function pastedHere(target: EventTarget | null): boolean {
  const el = target instanceof Element ? target : null
  if (el?.closest('input, textarea, [contenteditable="true"]')) return false
  if (el && el !== document.body && el !== document.documentElement && !el.closest('[data-data-panel], [data-data-draft], [data-studio-data]')) return false
  return !Array.from(document.querySelectorAll(OVERLAYS)).some((o) => o.getAttribute('data-state') !== 'closed')
}

/**
 * 右栏「参考图」上传框：点选、拖入或直接粘贴一张论文图；加图前后框一样高，下面的行不跳。首选图照它的画法与配色画；× 去掉，回到原来的首选。
 * 下面固定一行小字：没有图时是外发说明（维护者 2026-12-25 逐字批准，`reference.privacy`，一个字不改），有图后换成照着做到了什么。
 */
export function ReferenceRow({ label, labelWidth, disabled }: { label: React.ReactNode; labelWidth: number; disabled: boolean }) {
  const { t } = useTranslation('ai')
  const reference = useDataFigureStore((s) => s.reference)
  const state = useDataFigureStore((s) => s.referenceState)
  const result = useDataFigureStore((s) => s.lookResult)
  // 首选图还没画出来时不先报「已按……绘制」
  const loading = useDataFigureStore((s) => WORKING.includes(s.phase) || (s.candidates[0] !== undefined && !['ready', 'failed'].includes(s.thumbs[s.candidates[0].id] ?? '')))
  const candidates = useDataFigureStore((s) => s.phase === 'ready')
  const input = useRef<HTMLInputElement>(null)
  const [dropping, setDropping] = useState(false)
  const add = (file: File | undefined) => file && void useDataFigureStore.getState().setReference(file)

  // 从论文 PDF 截的图多半在剪贴板里：这一页上直接粘贴就行。正在打字的输入框自己接，不抢
  useEffect(() => {
    if (disabled) return
    const onPaste = (e: ClipboardEvent) => {
      if (e.defaultPrevented || !pastedHere(e.target)) return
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
          : loading
            ? t('dataFigureV2.reference.reading')
            : !candidates || !result
              ? t('dataFigureV2.reference.privacy') // 这次没有备选可照着画：原因在主区说，这里不留「正在分析」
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
