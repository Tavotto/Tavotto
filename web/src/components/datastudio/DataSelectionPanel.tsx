import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { backendCodeMsg } from '@/lib/api'
import { fileRows, MAX_MERGE_TABLES, sameTable, tableKey, type DataRow } from '@/lib/dataFigure'
import { OKABE_ITO } from '@/lib/swatches'
import { useFormatMessage } from '@/i18n/react'
import { useDataBatchStore } from '@/store/dataBatchStore'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { useUiStore } from '@/store/uiStore'

/**
 * 右栏此刻是不是在显示「已选 N 个文件」：数据抽屉开着、右栏开着、选了 ≥ 2 份、没在作图、没有失败待处理。
 * 显示时清单旁的浮动小清单不再出「已选 N 个」那一态（同一组按钮不出现两处）；窄布局左右栏互斥、右栏不在时浮动小清单照旧兜底。
 */
export function useSelectionPanelShown(): boolean {
  const ui = useUiStore((s) => s.leftOpen && s.leftTab === 'data' && s.rightOpen)
  const picked = useDataBatchStore((s) => s.selection.length >= 2 && !s.running && !Object.values(s.rows).some((r) => r.state === 'failed'))
  return ui && picked
}

const baseName = (p: string): string => p.slice(p.lastIndexOf('/') + 1)

/** 示意图里每一组的走势（0–1，越大越高）：不是用户的数据，只说「几份数据各是一组、画在同一张图里」 */
const SHAPES: readonly ((x: number) => number)[] = [
  (x) => 0.18 + 0.62 * (1 - Math.exp(-3.2 * x)),
  (x) => 0.12 + 0.48 * x ** 1.4,
  (x) => 0.3 + 0.5 * (1 - Math.exp(-1.6 * x)),
  (x) => 0.08 + 0.3 * x,
  (x) => 0.24 + 0.58 * (1 - Math.exp(-5 * x)),
  (x) => 0.16 + 0.36 * x ** 0.7,
  (x) => 0.4 + 0.35 * (1 - Math.exp(-2.4 * x)),
  (x) => 0.05 + 0.2 * x ** 1.8,
]

/** 一组的颜色：Okabe–Ito（色觉友好的默认方案），只用来区分「第几组」，不是这张图最终的配色 */
const groupColor = (i: number) => OKABE_ITO[i % OKABE_ITO.length] ?? 'currentColor'

/** 合并后的样子：几条走势各一种颜色，叠在同一副坐标轴里（线条画法，不放字、不放刻度） */
function MergeSketch({ count }: { count: number }) {
  const W = 240
  const H = 104
  const pad = { l: 10, r: 8, t: 8, b: 10 }
  const n = Math.min(count, SHAPES.length)
  const path = (f: (x: number) => number) => {
    const pts: string[] = []
    for (let k = 0; k <= 24; k++) {
      const x = k / 24
      const px = pad.l + x * (W - pad.l - pad.r)
      const py = H - pad.b - f(x) * (H - pad.t - pad.b)
      pts.push(`${k === 0 ? 'M' : 'L'}${px.toFixed(1)},${py.toFixed(1)}`)
    }
    return pts.join(' ')
  }
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="block h-auto w-full" aria-hidden data-selection-sketch>
      <path d={`M${pad.l},${pad.t} V${H - pad.b} H${W - pad.r}`} fill="none" className="stroke-border-strong" strokeWidth={1} />
      {Array.from({ length: n }, (_, i) => (
        <path key={i} d={path(SHAPES[i]!)} fill="none" stroke={groupColor(i)} strokeWidth={1.75} strokeLinecap="round" strokeLinejoin="round" />
      ))}
    </svg>
  )
}

/**
 * 数据页多选（≥ 2 份）时右栏的样子（维护者 2026-12-14：不往画布加按钮，多选时右侧出现直觉、好看的界面，告诉用户这几份可以画成图）：
 * 标题「N 个文件」；一张示意小图——每份一种颜色、叠在同一副坐标轴里，说的是「合并 = 每个文件是一组、画进同一张图」；
 * 下面逐份一行（同色的小圆点 + 文件名 + 行列数）；两个按钮「合并作图」（主）/「分别作图」。文案全部沿用已有词条。
 * 合并超过上限时「合并作图」置灰、title 是后端那一句（与 `DataBatchMenu` 同一处判断）。
 */
export function DataSelectionPanel() {
  const { t } = useTranslation('ai')
  const fm = useFormatMessage()
  const selection = useDataBatchStore((s) => s.selection)
  const files = useDataFigureStore((s) => s.files)
  const entries = files.status === 'idle' ? null : files.entries
  const rows = useMemo<DataRow[]>(() => (entries ? fileRows(entries).flatMap((f) => f.rows) : []), [entries])
  const items = selection.map((ref) => ({ ref, row: rows.find((r) => sameTable(r.ref, ref)) }))
  const overLimit = selection.length > MAX_MERGE_TABLES
  const limitText = fm(backendCodeMsg('tables_limit_exceeded', { max: MAX_MERGE_TABLES }, ''))
  const b = useDataBatchStore.getState

  return (
    <div data-data-selection-panel className="flex min-h-0 flex-1 flex-col overflow-y-auto px-3 pb-3 pt-2">
      <header className="mb-3 flex flex-col">
        <p className="flex h-6 items-center type-caption">{t('dataFigureV2.list.heading')}</p>
        <h2 className="type-heading py-1">{t('dataFigureV2.batch.groupTitle', { count: selection.length })}</h2>
      </header>
      <div className="mb-3 px-1">
        <MergeSketch count={selection.length} />
      </div>
      <ul className="mb-4 flex flex-col gap-0.5" aria-label={t('dataFigureV2.batch.groupTitle', { count: selection.length })}>
        {items.map(({ ref, row }, i) => {
          const s = row?.status
          const meta =
            s?.kind === 'table'
              ? t('dataFigureV2.list.fileMeta', { rows: s.rows, columns: s.columns })
              : s?.kind === 'unsure'
                ? t('dataFigureV2.list.unsure')
                : ''
          return (
            <li key={tableKey(ref)} data-selection-item className="flex h-7 items-center gap-2 text-sm">
              <span aria-hidden className="size-2 shrink-0 rounded-full" style={{ background: groupColor(i) }} />
              <MiddleEllipsis text={ref.sheet ? `${baseName(ref.path)} · ${ref.sheet}` : baseName(ref.path)} tail={8} className="min-w-0 flex-1 text-ink" />
              <span className="shrink-0 text-xs text-ink-3 tabular-nums">{meta}</span>
            </li>
          )
        })}
      </ul>
      <div className="flex flex-col gap-2">
        <Button
          variant="primary"
          size="lg"
          data-selection-merge
          disabled={overLimit}
          title={overLimit ? limitText : undefined}
          onClick={() => b().merge()}
        >
          {t('dataFigureV2.batch.merge')}
        </Button>
        <Button variant="secondary" size="lg" data-selection-each onClick={() => void b().run('all')}>
          {t('dataFigureV2.batch.draw')}
        </Button>
      </div>
    </div>
  )
}
