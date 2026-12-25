import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { FIELD_BOX, FIELD_FOCUS_WITHIN, FIELD_INVALID } from '@/components/ui/fieldBox'
import { ChevronDown, Plus, X } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Popover } from '@/components/ui/Popover'
import { Segmented } from '@/components/ui/Segmented'
import { Select, SELECT_CHEVRON, SELECT_TRIGGER } from '@/components/ui/Select'
import { endKey, endLabel, nextPair, pairKey, shownPairs, signifOf, validP, type SignifEnd, type SignifStyle } from '@/lib/signif'
import { cn } from '@/lib/utils'
import { tableKey } from '@/lib/dataFigure'
import { dataFigureEpoch, useDataFigureStore } from '@/store/dataFigureStore'

/** 浮层里填的几条属于哪份草稿：项目代际 + 表（合画时是那几份表） */
const draftKey = (s: ReturnType<typeof useDataFigureStore.getState>): string => JSON.stringify([dataFigureEpoch(), ...(s.group ?? (s.selected ? [s.selected] : [])).map(tableKey)])

/**
 * 右栏「显著性」那一行的控件（ADR 0178 修订 2026-12-25）：默认不标注；点开后逐条填「哪两组、P 值多少」，图上画成括号加星号或 P 值。
 * P 值只来自用户填的，这里不算、也不推荐检验方法；没填完的一条不发出去、图上不画。浮层不占右栏的高度。
 */
export function SignifSelect({ at, busy }: { at: SignifEnd[]; busy: boolean }) {
  const { t } = useTranslation('ai')
  const answers = useDataFigureStore((s) => s.answers)
  const draft = useDataFigureStore(draftKey)
  const count = shownPairs(signifOf(answers), at).length
  const text = count > 0 ? t('dataFigureV2.signif.count', { count }) : t('dataFigureV2.signif.none')
  return (
    <Popover
      align="end"
      width={336}
      className="p-3"
      ariaLabel={t('dataFigureV2.signif.label')}
      trigger={
        <button type="button" disabled={busy} aria-label={`${t('dataFigureV2.signif.label')} ${text}`} data-signif-trigger className={SELECT_TRIGGER}>
          <span className="truncate">{text}</span>
          <ChevronDown size={ICON_SIZE.xs} className={SELECT_CHEVRON} aria-hidden />
        </button>
      }
    >
      <SignifEditor key={draft} draft={draft} at={at} busy={busy} />
    </Popover>
  )
}

interface Draft {
  id: number
  a: SignifEnd
  b: SignifEnd
  p: string
}

function SignifEditor({ draft, at, busy }: { draft: string; at: SignifEnd[]; busy: boolean }) {
  const { t } = useTranslation('ai')
  const [seq, setSeq] = useState(1000)
  const [as, setAs] = useState<SignifStyle>(() => signifOf(useDataFigureStore.getState().answers).as)
  const [rows, setRows] = useState<Draft[]>(() => {
    const now = shownPairs(signifOf(useDataFigureStore.getState().answers), at).map((p, id) => ({ id, ...p }))
    const first = now.length === 0 ? nextPair(at, []) : null
    return first ? [{ id: 0, a: first[0], b: first[1], p: '' }] : now
  })

  /** 填完整的几条带去重出；这张图上没有的那几条（换过列）原样留着 */
  const send = (next: Draft[], style: SignifStyle) => {
    // 换了表 / 项目之后（收起时的补送正是这时候到）不发：列名撞上的话，旧表的 P 值会画到新图上
    if (draftKey(useDataFigureStore.getState()) !== draft) return
    const current = signifOf(useDataFigureStore.getState().answers)
    const here = new Set(shownPairs(current, at))
    const seen = new Set<string>()
    const pairs = [...current.pairs.filter((p) => !here.has(p)), ...next.filter((r) => validP(r.p)).map(({ a, b, p }) => ({ a, b, p: p.trim() }))].filter((p) => {
      const k = pairKey(p.a, p.b)
      return seen.has(k) ? false : (seen.add(k), true)
    })
    useDataFigureStore.getState().setSignif(pairs.length > 0 ? { as: style, pairs } : null)
  }
  // 填着 P 值直接按 Esc / 点到外面收起：输入框来不及失焦，收起时补送一次
  const flush = useRef(() => {})
  flush.current = () => send(rows, as)
  useEffect(() => () => flush.current(), [])
  const change = (next: Draft[]) => {
    setRows(next)
    send(next, as)
  }
  const edit = (id: number, patch: Partial<Draft>) => rows.map((r) => (r.id === id ? { ...r, ...patch } : r))
  const add = nextPair(at, rows)
  const options = (other: SignifEnd) => at.filter((e) => endKey(e) !== endKey(other)).map((e) => ({ value: endKey(e), label: <span data-literal>{endLabel(e)}</span> }))

  return (
    <div data-signif-editor className="flex flex-col gap-2">
      {rows.length > 0 && (
        <div className="-m-1 flex max-h-64 flex-col gap-2 overflow-y-auto p-1">
          {rows.map((r) => (
            <div key={r.id} data-signif-row className="flex items-center gap-1.5">
              {(['a', 'b'] as const).map((side, i) => (
                <div key={side} className="contents">
                  {i === 1 && (
                    <span aria-hidden className="text-sm text-ink-3">
                      –
                    </span>
                  )}
                  <div className="min-w-0 flex-1">
                    <Select
                      value={endKey(r[side])}
                      disabled={busy}
                      ariaLabel={t(i === 0 ? 'dataFigureV2.signif.first' : 'dataFigureV2.signif.second')}
                      title={endLabel(r[side])}
                      onChange={(v) => change(edit(r.id, { [side]: JSON.parse(v) as SignifEnd }))}
                      options={options(r[side === 'a' ? 'b' : 'a'])}
                    />
                  </div>
                </div>
              ))}
              <label className={cn(FIELD_BOX, FIELD_FOCUS_WITHIN, 'flex h-7 w-23 shrink-0 items-center gap-1 px-2 tabular-nums', r.p.trim() !== '' && !validP(r.p) && FIELD_INVALID)}>
                <span aria-hidden className="shrink-0 text-ink-3">
                  <i>P</i>
                  {/^\s*[<＜]/.test(r.p) ? '' : ' ='}
                </span>
                <input
                  value={r.p}
                  disabled={busy}
                  inputMode="decimal"
                  aria-label={t('dataFigureV2.signif.p')}
                  aria-invalid={r.p.trim() !== '' && !validP(r.p)}
                  onChange={(e) => setRows(edit(r.id, { p: e.target.value }))}
                  onBlur={() => send(rows, as)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.nativeEvent.isComposing) send(rows, as)
                  }}
                  className="w-full min-w-0 bg-transparent text-ink outline-none"
                />
              </label>
              <Button variant="ghost" size="icon" className="-mr-1 shrink-0 text-ink-3" disabled={busy} aria-label={t('dataFigureV2.signif.remove')} title={t('dataFigureV2.signif.remove')} onClick={() => change(rows.filter((x) => x.id !== r.id))}>
                <X size={ICON_SIZE.xs} aria-hidden />
              </Button>
            </div>
          ))}
        </div>
      )}
      <div className="flex items-center justify-between">
        {add && (
          <Button
            variant="ghost"
            className="-ml-2 text-ink-2"
            disabled={busy}
            onClick={() => {
              setRows([...rows, { id: seq, a: add[0], b: add[1], p: '' }])
              setSeq(seq + 1)
            }}
          >
            <Plus size={ICON_SIZE.xs} aria-hidden />
            {t('dataFigureV2.signif.add')}
          </Button>
        )}
        <Segmented<SignifStyle>
          value={as}
          compact
          className="ml-auto w-auto"
          ariaLabel={t('dataFigureV2.signif.label')}
          onChange={(v) => {
            setAs(v)
            send(rows, v)
          }}
          items={[
            { value: 'star', label: t('dataFigureV2.signif.star') },
            { value: 'p', label: t('dataFigureV2.signif.p') },
          ]}
        />
      </div>
    </div>
  )
}
