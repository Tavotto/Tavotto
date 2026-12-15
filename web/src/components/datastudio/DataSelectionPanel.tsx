import { useEffect, useMemo } from 'react'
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
  // 只占「属性」页签：切到画布 / 时间线 / 助手照常换内容（Codex #2936），刚选到第二份时由 `useRaiseSelectionPanel` 切回属性一次
  const ui = useUiStore((s) => s.leftOpen && s.leftTab === 'data' && s.rightOpen && s.rightTab === 'properties')
  const picked = useDataBatchStore((s) => s.selection.length >= 2 && !s.running && !Object.values(s.rows).some((r) => r.state === 'failed'))
  return ui && picked
}

/**
 * 选择从不到 2 份变成 ≥ 2 份的那一下（数据抽屉开着）：右栏切到「属性」一次，让「已选 N 个」露出来；
 * 之后用户切走就随他（不再抢页签），浮动小清单照旧兜底。只在宽布局、右栏开着时；挂在 Inspector 里（右栏在才有意义）。
 */
export function useRaiseSelectionPanel(): void {
  const many = useDataBatchStore((s) => s.selection.length >= 2)
  useEffect(() => {
    const ui = useUiStore.getState()
    // 只在宽布局：窄布局左右栏互斥，`setRightTab` 会把数据清单收掉——那里照旧由浮动小清单兜底
    if (many && ui.layout === 'wide' && ui.leftOpen && ui.leftTab === 'data' && ui.rightOpen && ui.rightTab !== 'properties') ui.setRightTab('properties')
  }, [many])
}

const baseName = (p: string): string => p.slice(p.lastIndexOf('/') + 1)

/** 示意图里每一组的点（0–1，越大越高）：直线段 + 空心点，一眼是示意、不是用户的数据，只说「几份数据各是一组、画在同一张图里」 */
const SHAPES: readonly (readonly number[])[] = [
  [0.3, 0.55, 0.7, 0.78, 0.82],
  [0.15, 0.25, 0.38, 0.5, 0.62],
  [0.45, 0.42, 0.5, 0.56, 0.6],
  [0.08, 0.12, 0.18, 0.22, 0.3],
  [0.62, 0.72, 0.8, 0.86, 0.9],
  [0.22, 0.34, 0.3, 0.4, 0.46],
  [0.5, 0.6, 0.64, 0.7, 0.72],
  [0.05, 0.06, 0.1, 0.12, 0.16],
]

/** 一组的颜色：Okabe–Ito（色觉友好的默认方案），只用来区分「第几组」，不是这张图最终的配色 */
const groupColor = (i: number) => OKABE_ITO[i % OKABE_ITO.length] ?? 'currentColor'

/** 合并后的样子：几组各一种颜色，叠在同一副坐标轴里（示意画法：直线段、空心点、淡虚线网格，不放字、不放刻度） */
function MergeSketch({ count }: { count: number }) {
  const W = 240
  const H = 84
  const pad = { l: 8, r: 8, t: 8, b: 8 }
  const n = Math.min(count, SHAPES.length)
  const px = (k: number) => pad.l + (k / 4) * (W - pad.l - pad.r)
  const py = (v: number) => H - pad.b - v * (H - pad.t - pad.b)
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="block h-auto w-full" aria-hidden data-selection-sketch>
      <g className="stroke-border" strokeWidth={1} strokeDasharray="2 3">
        {[0.33, 0.66].map((v) => <line key={v} x1={pad.l} x2={W - pad.r} y1={py(v)} y2={py(v)} />)}
      </g>
      <path d={`M${pad.l},${pad.t} V${H - pad.b} H${W - pad.r}`} fill="none" className="stroke-border-strong" strokeWidth={1} />
      <g>
        {Array.from({ length: n }, (_, i) => {
          const pts = SHAPES[i]!.map((v, k) => [px(k), py(v)] as const)
          return (
            <g key={i} stroke={groupColor(i)}>
              <polyline points={pts.map((p) => p.join(',')).join(' ')} fill="none" strokeWidth={1.5} strokeLinejoin="round" />
              {pts.map(([x, y], k) => <circle key={k} cx={x} cy={y} r={2.5} strokeWidth={1.25} className="fill-surface" />)}
            </g>
          )
        })}
      </g>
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
        <h2 className="type-heading py-1">{t('dataFigureV2.batch.selected', { count: selection.length })}</h2>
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
      <div className="flex gap-2">
        <Button
          variant="primary"
          className="flex-1"
          data-selection-merge
          disabled={overLimit}
          title={overLimit ? limitText : undefined}
          onClick={() => b().merge()}
        >
          {t('dataFigureV2.batch.merge')}
        </Button>
        <Button variant="secondary" className="flex-1" data-selection-each onClick={() => void b().run('all')}>
          {t('dataFigureV2.batch.draw')}
        </Button>
      </div>
    </div>
  )
}
