import { useEffect, useMemo, useRef, useState, type RefObject } from 'react'
import { useTranslation } from 'react-i18next'

import { floatGridRow, worksheetCaptionParts, type GridEncoding } from '@/types/chartModel'
import { Dialog } from '@/components/ui/Dialog'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Check, Plus, X } from '@/components/ui/icons'
import { ColorField, TextArea, TextInput } from '@/components/ui/Input'
import { Select } from '@/components/ui/Select'
import { Details, Summary } from '@/components/ui/Details'
import { Segmented } from '@/components/ui/Segmented'
import { msg } from '@/i18n/message'
import { applyRestoredPresentation } from '@/lib/chartPresentation'
import { setSourceOverrides } from '@/lib/overrideCounts'
import { backendIssueText, fileUrl } from '@/lib/api'
import { chartErrorText } from '@/lib/chartErrorText'
import { chartTable, type ChartTableSummary } from '@/lib/chartApi'
import { cn } from '@/lib/utils'
import { applyComputedFrameDraft } from '@/lib/chartFrame'
import { graphicRank, inkOf } from '@/lib/chartSceneNodes'
import { checkpointChartUpgrade } from '@/lib/chartUpgrade'
import { finishActiveGesture } from '@/store/gestureCoordinator'
import { chartBindConfirmReady, chartBindPanelUnchanged, editableMatrix, hasBoundLayout, useChartBindStore } from '@/store/chartBindStore'
import type { ChartSeriesForm } from '@/store/chartBindStore'
import { captureDocumentRevision, useDocumentStore } from '@/store/documentStore'

/** 列信息表的属性：表头短名 + 每个框的可达名（带列名） */
const HEADER_FIELDS = ['label', 'unit', 'parameter', 'comment'] as const
const HEADER_FIELD = {
  label: { short: 'chartBind.headerLabel', full: 'chartBind.depthFromLabel' },
  unit: { short: 'chartBind.headerUnit', full: 'chartBind.depthFromUnit' },
  parameter: { short: 'chartBind.headerParameter', full: 'chartBind.depthFromParameter' },
  comment: { short: 'chartBind.headerComment', full: 'chartBind.depthFromComment' },
} as const

// Radix 的选项值不能是空串：色条是可选项，用哨兵值表示「不绑定」
const NO_COLORBAR = '__none__'

/** 报错落在滚动区底部时可能只露半行：出现新错误就滚到完整可见，直接跳到、不做动画。 */
function useRevealed(error: object | null): RefObject<HTMLParagraphElement | null> {
  const ref = useRef<HTMLParagraphElement>(null)
  useEffect(() => {
    if (error) ref.current?.scrollIntoView?.({ block: 'nearest', behavior: 'instant' })
  }, [error])
  return ref
}

export function ChartBindDialog() {
  const { t } = useTranslation(['workspace', 'common'])
  const s = useChartBindStore()
  const ready = chartBindConfirmReady(s)
  // 装成对象：同一句话连着报两次也是两个值，第二次照样滚到
  const [confirmError, setConfirmError] = useState<{ text: string } | null>(null)
  const errorRef = useRevealed(s.error)
  const confirmErrorRef = useRevealed(confirmError)
  // 坐标轴两端是兜底默认值、不是从原图读出来的：用户没动过就用浅色显示，免得被当成「已识别」
  const [axesTouched, setAxesTouched] = useState(false)
  useEffect(() => { setAxesTouched(false) }, [s.openSeq])
  useEffect(() => () => useChartBindStore.getState().close(), [])

  const confirm = async () => {
    const current = useChartBindStore.getState()
    if (!chartBindConfirmReady(current) || !current.panelId || !current.result) return
    const panelId: string = current.panelId
    const panel = useDocumentStore.getState().doc.objects.find(o => o.id === current.panelId)
    if (panel?.type !== 'panel' || !chartBindPanelUnchanged(current, panel)) return
    setConfirmError(null)
    finishActiveGesture()
    try {
      // 首次写 chart = 这份排版原地升级 schema 3→4：升级前整份项目先落一份可退回的备份
      // 节点（规则与 ADR 0182 §3）；备份没落定就不得写图表。已有 chart 的重绑不升级、免备份。
      if (!panel.chart) {
        const currentRevision = captureDocumentRevision()
        await checkpointChartUpgrade(useDocumentStore.getState().buildProject())
        if (!currentRevision()) return
        // await 之后上下文可能已变（L-123）：对话框被取消 / 重新打开，或表单、预览已作废，
        // 都不能让备份回来之后继续提交——取消的绑定绝不能借备份完成落盘。
        const after = useChartBindStore.getState()
        if (after.openSeq !== current.openSeq || after.requestSeq !== current.requestSeq
          || !chartBindConfirmReady(after)) return
        // 面板被编辑过就放弃这次确认
        const panelAfter = useDocumentStore.getState().doc.objects.find(o => o.id === current.panelId)
        if (panelAfter?.type !== 'panel' || !chartBindPanelUnchanged(current, panelAfter)) return
      }
      const chart = { model: current.result.model, binding: current.result.binding }
      const overrides = current.resultRender ? structuredClone(current.resultRender.overrides) : null
      const frame = current.resultFrame
      // 由 v3 包恢复（ADR 0240）且是首次绑定：导出时画布上的呈现还给面板，与导出时看起来一样
      const presentation = !panel.chart ? current.draftPresentation : null
      const styles = !panel.chart ? current.draftStyles : null
      // 一次 commit = 一条历史：model/binding/overrides 与 /2 的显示框原点、原生尺寸、
      // 面板几何在同一事务采纳（ADR 0182 §2）；采纳原语失败时整个 produce 回滚，零写入
      useDocumentStore.getState().commit(msg('chartBind.apply', undefined, 'workspace'), d => {
        const index = d.objects.findIndex(o => o.id === current.panelId)
        const target = d.objects[index]
        if (target?.type === 'panel' && target.fileId === current.file) {
          target.chart = chart
          if (overrides) target.overrides = overrides
          if (styles) setSourceOverrides(target, structuredClone(styles))
          if (presentation) applyRestoredPresentation(d, target, presentation, frame?.frame)
        }
        if (frame && index >= 0) applyComputedFrameDraft(d, index, panelId, frame, frame.inputIdentity)
      }, { overrides: 'restored' })
    } catch (err) {
      setConfirmError({ text: t('chartBind.confirmFailed', { error: chartErrorText(err) }) })
      return
    }
    current.close()
  }
  const kinds: { value: ChartSeriesForm['kind'], label: string }[] = [
    { value: 'line', label: t('chartBind.kind.line') },
    { value: 'scatter', label: t('chartBind.kind.scatter') },
    { value: 'bar', label: t('chartBind.kind.bar') },
    { value: 'band', label: t('chartBind.kind.band') },
    { value: 'errorbar', label: t('chartBind.kind.errorbar') },
    { value: 'image', label: t('chartBind.kind.image') },
  ]
  const scaleItems = [
    { value: 'linear' as const, label: t('chartBind.scaleLinear') },
    { value: 'log' as const, label: t('chartBind.scaleLog') },
  ]
  const page = s.draftChart?.model
  const boundWidth = page && Object.keys(page.dataset.columns).length
  const datasetText = s.form.datasetText
  const [table, setTable] = useState<{ text: string, summary?: ChartTableSummary, error?: unknown } | null>(null)
  useEffect(() => {
    if (!s.open || !datasetText.trim()) return
    const controller = new AbortController()
    void chartTable(datasetText, controller.signal, boundWidth).then(summary => {
      if (!controller.signal.aborted) setTable({ text: datasetText, summary })
    }).catch(error => {
      if (!controller.signal.aborted) setTable({ text: datasetText, error })
    })
    return () => controller.abort()
  }, [datasetText, boundWidth, s.open, s.openSeq])
  const currentTable = table?.text === datasetText ? table : null
  const columns = currentTable?.summary?.columns ?? []
  const rows = currentTable?.summary?.rows ?? 0
  const tableIssue = currentTable?.summary?.issue
  const tableError = currentTable?.error !== undefined ? chartErrorText(currentTable.error) : (tableIssue
    ? backendIssueText(tableIssue.code, { row: tableIssue.row, col: tableIssue.col, column: tableIssue.column }, t('chartBind.dataFallback'))
    : null)
  // 能当「曲线」的图元：容器 <g> 放最后，真正画出来的线 / 点 / 柱排前面
  const graphics = (s.scene?.nodes ?? [])
    .filter(n => GRAPHIC_TAGS.includes(n.tag) && !['figure_1', 'patch_1'].includes(n.id))
    .sort((a, b) => graphicRank(a) - graphicRank(b))
  // 下拉里给每个图元一个人话名字（「线 1」「点 2」）和它自己的颜色小块；内部 id 只做小字提示
  const counters: Record<string, number> = {}
  const graphicOptions = graphics.map(n => {
    const kind = tagLabel(n, t)
    counters[kind] = (counters[kind] ?? 0) + 1
    const color = inkOf(n)
    return {
      value: n.id, group: graphicRank(n) >= 2 ? t('chartBind.otherMarks') : undefined,
      label: `${kind} ${counters[kind]}`,
      icon: color ? <span aria-hidden className="inline-block size-2.5 rounded-full" style={{ background: color }} /> : undefined,
    }
  })
  const worksheetCaptions = (page && worksheetCaptionParts(page).length > 0) ||
    s.draftChart?.binding.legend?.some(legend => legend.entries.some(entry => entry.worksheet_label))
  const columnNames = new Map<string, string>()
  for (const [key, info] of Object.entries(page?.column_metadata ?? {})) {
    const owner = page?.column_views?.[key]?.column ?? key
    const { label, unit } = { ...info, ...s.form.depthHeaders?.[owner] }
    columnNames.set(key, [label, unit && `[${unit}]`].filter(Boolean).join(' '))
  }
  // 上面的表头里已经能看到并修改长名称与单位的列，不在「工作表列名与单位」里再列一遍
  const headerShown = (key: string) => {
    const fields = s.form.depthHeaders?.[page?.column_views?.[key]?.column ?? key]
    return !!fields && 'label' in fields && 'unit' in fields
  }
  const headerFields = HEADER_FIELDS.filter(field => Object.values(s.form.depthHeaders ?? {}).some(fields => fields[field] !== undefined))
  const byColumn = ([a]: [string, unknown], [b]: [string, unknown]) => columns.indexOf(a) - columns.indexOf(b)
  const columnOptions = (current: string) => [...new Set([...columns, ...(current ? [current] : [])])]
    .map(key => ({ value: key, label: columnNames.has(key) ? `${key} · ${columnNames.get(key)}` : key }))
  const boundLayout = page && hasBoundLayout(page)
  const matrix = editableMatrix(page)
  const gridId = page?.series.find(sr => sr.kind === 'image')?.grid
  const packedGrid = gridId ? page?.dataset.grids?.[gridId] : undefined
  const bins = matrix?.bar_volume?.cell_grid?.manual_bins
  const needsColumns = matrix && page ? Object.keys(page.dataset.columns).some(key => key !== matrix.y) : s.form.series.some(sr => sr.kind !== 'image')
  const needsGrid = !!matrix || s.form.series.some(sr => sr.kind === 'image')
  const dataReady = (!needsColumns || (rows > 0 && columns.length > 0)) && (!needsGrid || !!packedGrid?.encoding || !!s.form.gridText.trim())
  const seriesDone = boundLayout || (s.form.series.length > 0 && s.form.series.every(sr => sr.node
    && (sr.kind === 'image' || (sr.xCol && sr.yCol && (sr.kind !== 'band' || sr.y2Col)))))
  const axisReal = (axis: 'x' | 'y') => axesTouched || s.draftSource !== 'new' || s.axesGuessed[axis]
  const axesReal = axisReal('y') && (s.form.xKind !== 'numeric' || axisReal('x'))
  // 只有画面上每一条数值轴都读出来了才这么说；只读出一条时另一条仍是灰的默认值，提示照旧让用户填
  const axesRead = !axesTouched && s.draftSource === 'new' && s.axesGuessed.y && (s.form.xKind !== 'numeric' || s.axesGuessed.x)
  // 只读出一条：点名哪条读出了、哪条还要填
  const axesReadOne = !axesTouched && s.draftSource === 'new' && !axesRead && s.form.xKind === 'numeric' && s.axesGuessed.x !== s.axesGuessed.y
    ? { read: s.axesGuessed.x ? 'X' : 'Y', todo: s.axesGuessed.x ? 'Y' : 'X' } : null
  // 数据和列都没选好时不让点「预览效果」；已有预览时改任何一步都会作废预览、按钮自动回到「预览效果」
  const canPreview = !!s.scene && (ready || (dataReady && seriesDone))
  // quiet：自动读出、用户还没碰的那一步——打勾但不抢前面没做完的步骤
  const step = (n: number, title: string, done = false, quiet = false, aside?: string) => (
    <div className="flex items-baseline justify-between gap-3">
      <h3 data-chart-step={n} data-chart-step-state={done ? (quiet ? 'read' : 'done') : 'todo'} className="flex items-center gap-1.5 text-sm font-medium text-ink">
        {title}{done && !quiet && <Check size={ICON_SIZE.xs} className="text-ink-3" aria-hidden />}
      </h3>
      {aside && <span className="shrink-0 text-xs tabular-nums text-ink-3">{aside}</span>}
    </div>
  )
  const numberCell = (label: string, value: number, onChange: (v: number) => void, attrs: Record<string, string>, muted = false) => (
    <TextInput aria-label={label} type="number" value={value} className={cn('w-full tabular-nums', muted && 'text-ink-3')}
      onChange={e => onChange(Number(e.target.value))} {...attrs} />
  )
  const ringCell = (label: string, help: string | undefined, unit: string, value: number, onChange: (v: number) => void, attrs: Record<string, string>) =>
    <label key={attrs['data-ring-layout']} className="min-w-0 space-y-1 text-xs text-ink-2" title={help}>
      <span className="block truncate">{label}</span>
      <TextInput aria-label={label} type="number" value={value} suffix={unit} className="w-full tabular-nums"
        onChange={e => onChange(Number(e.target.value))} {...attrs} />
    </label>
  const axisCell = (axis: 'x' | 'y', label: string, value: number, onChange: (v: number) => void, attrs: Record<string, string>) =>
    numberCell(label, value, v => { setAxesTouched(true); onChange(v) }, attrs, !axisReal(axis))
  return (
    <Dialog open={s.open} onOpenChange={o => { if (!o) s.close() }}
      title={t('chartBind.title')} size="xl"
      footer={{
        secondary: <Button variant="secondary" size="lg" onClick={s.close}>{t('chartBind.cancel')}</Button>,
        primary: <Button variant="primary" size="lg" data-chart-bind-action={ready ? 'confirm' : 'preview'}
          disabled={s.busy || !canPreview} title={!canPreview && needsColumns && !needsGrid ? t('chartBind.previewNeeds') : undefined}
          onClick={ready ? () => { void confirm() } : () => { void s.confirmBinding() }}>
          {s.busy ? t('chartBind.generating') : ready ? t('chartBind.confirm') : t('chartBind.preview')}
        </Button>,
      }}>
      <div data-chart-bind-dialog className="grid gap-6 md:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
        {/* 左：看图。没预览时只放原图；有预览时原图与新图并排，一眼对照 */}
        <section className="min-w-0 space-y-3 md:sticky md:top-0 md:self-start">
          <figure className="min-w-0 space-y-1">
            {s.previewSvg && <figcaption className="text-xs text-ink-3">{t('chartBind.original')}</figcaption>}
            {s.file && <img alt={t('chartBind.original')} title={s.file} src={fileUrl(s.file)}
              className={cn('w-full rounded-lg bg-paper object-contain p-2', s.previewSvg ? 'h-52' : 'h-72')} />}
          </figure>
          {s.previewSvg && <figure data-chart-comparison className="min-w-0 space-y-1">
            <figcaption className="text-xs text-ink-3">{t('chartBind.computed')}</figcaption>
            <img alt={t('chartBind.computed')} src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(s.previewSvg)}`}
              className="h-52 w-full rounded-lg bg-paper object-contain p-2" />
          </figure>}
          {s.draftSource === 'svg' && <p data-chart-restored className="text-xs text-ink-2" title={t('chartBind.restoredHelp')}>
            {t('chartBind.restoredTitle')}
          </p>}
        </section>

        {/* 右：三步。常用的只露这三件事，其余收进「更多设置」 */}
        <div className="min-w-0 space-y-6">
          {!s.scene && s.error && <Button onClick={() => { void s.loadScene() }}>{t('chartBind.retryScene')}</Button>}
          {/* fieldset 的默认最小宽是内容宽：不写 min-w-0，列名一多整列就撑出弹窗 */}
          <fieldset disabled={!s.scene} className="min-w-0 space-y-6">
            <section className="space-y-2">
              {step(1, t('chartBind.stepData'), dataReady, false, columns.length > 0 ? t('chartBind.tableSize', { rows, cols: columns.length }) : undefined)}
              {(!page || needsColumns || columns.length > 0) && <TextArea aria-label={t('chartBind.data')} data-chart-data rows={5} maxRows={10} wrap="off"
                className="whitespace-pre font-mono text-xs" title={columns.length > 0 ? columns.join('、') : undefined} value={s.form.datasetText} placeholder={t('chartBind.dataPlaceholder')}
                onChange={e => s.patchForm({ datasetText: e.target.value })} />}
              {Object.entries(page?.column_differences ?? {}).map(([result, [left, right]]) =>
                <p key={result} className="break-words text-xs text-ink-2">
                  {t('chartBind.columnDifference', { result, left, right })}
                </p>,
              )}
              {page?.series.some(series => series.stored_box_summary && !series.stored_box_summary.calculation) && <p data-saved-box-statistics className="text-xs text-ink-2">
                {t('chartBind.savedBoxStatistics')}
              </p>}
              {s.form.depthHeaders && <fieldset className="min-w-0 !mt-4">
                <legend className="type-title pb-1">{t(worksheetCaptions ? 'chartBind.worksheetHeaders' : page?.axes.some(a => a.depth_projection?.camera?.floor_axes?.headers) ? 'chartBind.worksheetColumns' : 'chartBind.worksheetDepth')}</legend>
                {/* 一列一行、属性作表头：列名只写一次（此前每个框上都写「列名 · 属性」） */}
                <div className="grid items-start gap-x-2 gap-y-1.5 text-xs" data-chart-header-table
                  style={{ gridTemplateColumns: `fit-content(30%) repeat(${headerFields.length}, minmax(0, 1fr))` }}>
                  <span aria-hidden />
                  {headerFields.map(field => <span key={field} aria-hidden className="pl-2 text-ink-3">{t(HEADER_FIELD[field].short)}</span>)}
                  {Object.entries(s.form.depthHeaders).sort(byColumn).map(([column, fields]) => <div key={column} className="contents">
                    <span aria-hidden className="break-all pt-1.5 font-mono text-ink-2">{column}</span>
                    {headerFields.map(field => {
                      const value = fields[field]
                      if (value === undefined) return <span key={field} aria-hidden className="pl-2 pt-1.5 text-ink-3">–</span>
                      const Input = field === 'comment' ? TextArea : TextInput
                      return <Input key={field} data-chart-depth={column} data-header-field={field} aria-label={t(HEADER_FIELD[field].full, { column })} value={value}
                        onChange={e => s.patchForm({ depthHeaders: { ...s.form.depthHeaders,
                          [column]: { ...fields, [field]: e.target.value } } })} />
                    })}
                  </div>)}
                </div>
              </fieldset>}
              {columns.some(key => columnNames.has(key) && !headerShown(key)) && <Details>
                <Summary className="cursor-default text-xs text-ink-2">{t('chartBind.worksheetColumns')}</Summary>
                <dl data-chart-column-names className="mt-1.5 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
                  {columns.filter(key => columnNames.has(key)).map(key => <div key={key} className="contents">
                    <dt className="break-all font-mono text-ink-3">{key}</dt>
                    <dd className="break-words text-ink-2">{columnNames.get(key)}</dd>
                  </div>)}
                </dl>
              </Details>}
              {needsGrid && packedGrid?.encoding && <MatrixCellEditor key={s.openSeq} rows={packedGrid.values} encoding={packedGrid.encoding}
                binned={!!bins} edits={s.form.gridEdits ?? {}} onChange={gridEdits => s.patchForm({ gridEdits })} />}
              {needsGrid && !packedGrid?.encoding && <div className="space-y-0.5 pt-1">
                <p className="text-xs text-ink-2">{t(bins ? 'chartBind.binGridTitle' : 'chartBind.gridTitle')}</p>
                {bins && <p className="text-xs text-ink-3">{t('chartBind.manualBinning')}</p>}
              </div>}
              {needsGrid && !packedGrid?.encoding && <TextArea aria-label={t('chartBind.gridData')} data-chart-grid rows={4} wrap="off"
                className="whitespace-pre font-mono text-xs" placeholder={t('chartBind.gridData')}
                value={s.form.gridText} onChange={e => s.patchForm({ gridText: e.target.value })} />}
              {needsGrid && s.form.gridLabels !== undefined && <label className="block space-y-1">
                <span>{t('chartBind.gridLabels')}</span>
                <TextArea aria-label={t('chartBind.gridLabels')} data-chart-grid-labels rows={4} wrap="off" className="whitespace-pre font-mono text-xs"
                  value={s.form.gridLabels} onChange={e => s.patchForm({ gridLabels: e.target.value })} />
              </label>}
            </section>

            {boundLayout ? <section className="space-y-3 empty:hidden">
              {Object.entries(s.form.arrowheadFills ?? {}).map(([id, filled]) =>
                <label key={id} className="flex items-center gap-2 text-xs">
                  <Checkbox data-vector-head-fill={id} checked={filled}
                    onChange={e => s.patchForm({ arrowheadFills: { ...s.form.arrowheadFills, [id]: e.target.checked } })} />
                  {t('chartBind.fillVectorHead', { index: page.series.findIndex(sr => sr.id === id) + 1 })}
                </label>)}
              {Object.entries(s.form.ringLayouts ?? {}).map(([id, dimensions]) =>
                <fieldset key={id} className="min-w-0 space-y-1.5">
                  {Object.keys(s.form.ringLayouts ?? {}).length > 1 && <legend className="mb-1.5 text-xs text-ink-2">
                    {t('chartBind.ringLayout', { panel: page.axes.findIndex(axis => page.series.some(sr => sr.id === id && sr.axes === axis.id)) + 1 })}</legend>}
                  <div className="grid grid-cols-[repeat(auto-fit,minmax(6.5rem,1fr))] gap-2">
                    {(['radius', 'hole_fraction', 'ring_gap'] as const).map(key => {
                      const fraction = dimensions[key]
                      if (fraction === undefined) return null
                      const name = key === 'radius' ? 'sectorRadius' : key === 'hole_fraction' ? 'ringHole' : 'ringGap'
                      return ringCell(t(`chartBind.${name}`), t(`chartBind.${name}Help`), '%', Number((fraction * 100).toPrecision(12)), value =>
                        s.patchForm({ ringLayouts: { ...s.form.ringLayouts, [id]: { ...dimensions, [key]: Number((value / 100).toPrecision(15)) } } }),
                      { 'data-ring-layout': key, step: key === 'ring_gap' ? 'any' : '1' })
                    })}
                    {dimensions.sweep_angle != null && ringCell(t('chartBind.sectorSweep'), undefined, '°', dimensions.sweep_angle, value =>
                      s.patchForm({ ringLayouts: { ...s.form.ringLayouts, [id]: { ...dimensions, sweep_angle: value } } }),
                    { 'data-ring-layout': 'sweep_angle', step: 'any', max: '360' })}
                    {dimensions.min_label_percent != null && ringCell(t('chartBind.minSectorLabelPercent'), t('chartBind.minSectorLabelPercentHelp'), '%', dimensions.min_label_percent, value =>
                      s.patchForm({ ringLayouts: { ...s.form.ringLayouts, [id]: { ...dimensions, min_label_percent: value } } }),
                    { 'data-ring-layout': 'min_label_percent', step: 'any', min: '0', max: '100' })}
                  </div>
                  {dimensions.colors && <Details>
                    <Summary>{t('chartBind.rootPalette')}</Summary>
                    <div className="flex flex-wrap gap-1.5 py-1">
                      {dimensions.colors.map((color, index) =>
                        <ColorField key={index} value={color} swatchOnly
                          ariaLabel={t('chartBind.paletteSlot', { index: index + 1 })}
                          onChange={ink => s.patchForm({ ringLayouts: { ...s.form.ringLayouts, [id]: {
                            ...dimensions, colors: dimensions.colors?.map((v, i) => i === index ? ink : v),
                          } } })} />)}
                    </div>
                  </Details>}
                </fieldset>)}
            </section> : <>
            <section className="space-y-2">
              {step(2, t('chartBind.stepSeries'), seriesDone)}
              {s.form.series.map((sr, i) => (
                <div key={i} data-chart-series={i} className="space-y-2 rounded-lg border border-border p-2.5">
                  <div className={cn('grid items-center gap-2', s.form.series.length > 1 ? 'grid-cols-[minmax(0,1fr)_7rem_auto]' : 'grid-cols-[minmax(0,1fr)_7rem]')}>
                    <div data-chart-series-field="node" className="min-w-0"><Select ariaLabel={t('chartBind.seriesNode')} value={sr.node} placeholder={t('chartBind.seriesNode')}
                      options={graphicOptions} onChange={node => s.patchSeries(i, { node })} /></div>
                    <Select ariaLabel={t('chartBind.seriesType')} value={sr.kind}
                      options={sr.contourScale ? [...kinds, { value: 'contour', label: t('chartBind.kind.contour') }] : kinds}
                      onChange={kind => s.patchSeries(i, { kind })} />
                    {s.form.series.length > 1 ? <Button variant="ghost" size="sm" data-chart-series-remove={i}
                      aria-label={t('chartBind.removeSeries')} title={t('chartBind.removeSeries')} onClick={() => s.removeSeries(i)}><X size={ICON_SIZE.xs} aria-hidden /></Button>
                      : null}
                  </div>
                  {sr.kind === 'image' ? <div data-chart-series-field="colorbar" className="min-w-0">
                    <Select ariaLabel={t('chartBind.colorbarNode')} value={sr.cbarNode ?? ''} placeholder={t('chartBind.colorbarNode')}
                      prefix={t('chartBind.colorbarNode')} options={sr.cbarNode ? [{ value: NO_COLORBAR, label: t('colorField.none', { ns: 'common' }) }, ...graphicOptions] : graphicOptions}
                      onChange={v => s.patchSeries(i, { cbarNode: v === NO_COLORBAR ? undefined : v })} /></div>
                    : <div className="grid grid-cols-2 gap-2">
                      <div data-chart-series-field="x" className="min-w-0"><Select ariaLabel={t('chartBind.xColumn')} value={sr.xCol} options={columnOptions(sr.xCol)}
                        prefix="X" placeholder={columns.length ? t('chartBind.pickColumn') : t('chartBind.pasteFirst')} disabled={columns.length === 0 && !sr.xCol}
                        onChange={xCol => s.patchSeries(i, { xCol })} /></div>
                      <div data-chart-series-field="y" className="min-w-0"><Select ariaLabel={t('chartBind.yColumn')} value={sr.yCol} options={columnOptions(sr.yCol)}
                        prefix="Y" placeholder={columns.length ? t('chartBind.pickColumn') : t('chartBind.pasteFirst')} disabled={columns.length === 0 && !sr.yCol}
                        onChange={yCol => s.patchSeries(i, { yCol })} /></div>
                      {sr.kind === 'contour' && sr.contourScale && <div data-chart-series-field="z" className="min-w-0">
                        <Select ariaLabel={t('chartBind.zColumn')} value={sr.contourScale.column} options={columnOptions(sr.contourScale.column)}
                          prefix="Z" onChange={column => s.patchSeries(i, { contourScale: { ...sr.contourScale!, column } })} />
                      </div>}
                      {sr.kind === 'band' && <Select ariaLabel={t('chartBind.otherBoundary')}
                        className="col-span-2" value={sr.y2Col ?? ''} options={columnOptions(sr.y2Col ?? '')}
                        prefix={t('chartBind.otherBoundary')} disabled={!columns.length && !sr.y2Col}
                        title={!columns.length && !sr.y2Col ? t('chartBind.pasteFirst') : undefined}
                        placeholder={columns.length ? t('chartBind.pickColumn') : t('chartBind.pasteFirst')}
                        onChange={y2Col => s.patchSeries(i, { y2Col })} />}
                      {(sr.kind === 'bar' || sr.kind === 'errorbar') && <Select ariaLabel={t('chartBind.errorColumn')}
                        className="col-span-2" value={sr.yerrCol ?? ''} options={columnOptions(sr.yerrCol ?? '')}
                        prefix={t('chartBind.errorColumn')} placeholder={columns.length ? t('chartBind.pickColumn') : t('chartBind.pasteFirst')}
                        onChange={yerrCol => s.patchSeries(i, { yerrCol })} />}
                    </div>}
                </div>
              ))}
              <Button variant="ghost" size="sm" className="-ml-2.5" data-chart-series-add onClick={s.addSeries}><Plus size={ICON_SIZE.xs} aria-hidden />{t('chartBind.addSeries')}</Button>
            </section>

            <section className="space-y-2" data-chart-axes-read={axesRead ? 'all' : axesReadOne ? 'one' : undefined}>
              {step(3, t('chartBind.stepAxes'), axesReal, axesRead && !(dataReady && seriesDone))}
              {axesReadOne && <p className="text-xs text-ink-3">{t('chartBind.axesReadOne', axesReadOne)}</p>}
              {(['x', 'y'] as const).filter(axis => axis !== 'x' || s.form.xKind === 'numeric').map(axis => (
                <div key={axis} data-chart-axis={axis} className="grid grid-cols-[1.5rem_minmax(0,1fr)_auto_minmax(0,1fr)_auto] items-center gap-2">
                  <span className="text-sm font-medium text-ink-2">{axis.toUpperCase()}</span>
                  {axisCell(axis, t('chartBind.firstValue'), s.form[axis].p1_value, v => s.patchForm({ [axis]: { ...s.form[axis], p1_value: v } }), { 'data-chart-axis-field': 'p1_value' })}
                  <span className="text-xs text-ink-3">{t('chartBind.to')}</span>
                  {axisCell(axis, t('chartBind.secondValue'), s.form[axis].p2_value, v => s.patchForm({ [axis]: { ...s.form[axis], p2_value: v } }), { 'data-chart-axis-field': 'p2_value' })}
                  <Segmented compact ariaLabel={t('chartBind.scale')} value={s.form[axis].scale} items={scaleItems}
                    onChange={scale => { setAxesTouched(true); s.patchForm({ [axis]: { ...s.form[axis], scale } }) }} />
                </div>
              ))}
              {s.form.xKind === 'categorical' && <TextInput aria-label={t('chartBind.categoriesCol')} placeholder={t('chartBind.categoriesCol')}
                list="chart-bind-columns" value={s.form.categoriesCol} onChange={e => s.patchForm({ categoriesCol: e.target.value })} />}
            </section>

            <Details className="border-t border-border pt-3">
              <Summary className="cursor-default text-sm text-ink-2">{t('chartBind.more')}</Summary>
              <div className="space-y-4 pt-3">
                <Select ariaLabel={t('chartBind.xKind')} value={s.form.xKind}
                  options={[{ value: 'numeric', label: t('chartBind.numeric') }, { value: 'categorical', label: t('chartBind.categorical') }]}
                  onChange={xKind => s.patchForm({ xKind })} />
                <fieldset className="min-w-0 space-y-1.5">
                  <legend className="text-xs text-ink-2">{t('chartBind.rect')}</legend>
                  <div className="grid grid-cols-4 gap-2">
                    {[t('chartBind.rectX'), t('chartBind.rectY'), t('chartBind.rectWidth'), t('chartBind.rectHeight')].map((label, i) => (
                      <TextInput key={i} aria-label={label} title={label} data-chart-rect={i} type="number" value={s.form.rect[i]}
                        onChange={e => { const rect = [...s.form.rect] as [number, number, number, number]; rect[i] = Number(e.target.value); s.patchForm({ rect }) }} />
                    ))}
                  </div>
                </fieldset>
                <label className="grid gap-1.5 text-xs text-ink-2" title={t('chartBind.axesNodesHelp')}>{t('chartBind.axesNodes')}
                  <TextArea aria-label={t('chartBind.axesNodes')} data-chart-axes-nodes className="font-mono text-xs"
                    value={s.form.axesNodes.join('\n')} rows={2}
                    onChange={e => s.patchForm({ axesNodes: e.target.value.split(/\r?\n/).map(v => v.trim()).filter(Boolean) })} />
                </label>
                {(['x', 'y'] as const).filter(axis => axis !== 'x' || s.form.xKind === 'numeric').map(axis => (
                  <fieldset key={axis} className="min-w-0 space-y-1.5">
                    <legend className="text-xs text-ink-2">{axis === 'x' ? t('chartBind.axis.x') : t('chartBind.axis.y')}</legend>
                    <div className="grid grid-cols-2 gap-2">
                      {numberCell(t('chartBind.firstPosition'), s.form[axis].p1_user, v => s.patchForm({ [axis]: { ...s.form[axis], p1_user: v } }), { 'data-chart-axis-field': 'p1_user', title: t('chartBind.firstPosition') })}
                      {numberCell(t('chartBind.secondPosition'), s.form[axis].p2_user, v => s.patchForm({ [axis]: { ...s.form[axis], p2_user: v } }), { 'data-chart-axis-field': 'p2_user', title: t('chartBind.secondPosition') })}
                    </div>
                  </fieldset>
                ))}
                <fieldset className="min-w-0 space-y-2">
                  <legend className="text-xs text-ink-2">{t('chartBind.legend.title')}</legend>
                  {s.form.legend.map((lg, li) => (
                    <div key={li} data-chart-legend={li} className="space-y-2 rounded-lg border border-border p-2.5">
                      <div className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-2">
                        <TextInput aria-label={t('chartBind.legend.region')} data-chart-legend-node
                          list="chart-bind-nodes" value={lg.node} placeholder={t('chartBind.legend.region')}
                          onChange={e => s.patchLegend(li, { node: e.target.value })} />
                        <Button variant="ghost" size="sm" data-chart-legend-remove={li} onClick={() => s.removeLegend(li)}>{t('chartBind.legend.remove')}</Button>
                      </div>
                      <div className="grid grid-cols-4 gap-2">
                        {[t('chartBind.legend.rectX'), t('chartBind.legend.rectY'), t('chartBind.legend.rectWidth'), t('chartBind.legend.rectHeight')].map((label, i) => (
                          <TextInput key={i} aria-label={label} title={label} data-chart-legend-rect={i} type="number" value={lg.rect[i]}
                            onChange={e => { const rect = [...lg.rect] as [number, number, number, number]; rect[i] = Number(e.target.value); s.patchLegend(li, { rect }) }} />
                        ))}
                      </div>
                      <p className="text-xs text-ink-3" title={t('chartBind.legend.entries')}>{t('chartBind.legend.entriesShort')}</p>
                      {lg.entries.map((entry, k) => (
                        <div key={k} data-chart-legend-entry={k} className="grid grid-cols-[3.5rem_minmax(0,1fr)_minmax(0,1fr)_auto] items-center gap-2">
                          <TextInput aria-label={t('chartBind.legend.entryIndex')} data-chart-legend-entry-index type="number"
                            value={entry.index} onChange={e => s.patchLegendEntry(li, k, { index: Number(e.target.value) })} />
                          <TextInput aria-label={t('chartBind.legend.entryLabel')} data-chart-legend-entry-label
                            list="chart-bind-legend-texts" value={entry.label} placeholder={t('chartBind.legend.entryLabel')}
                            onChange={e => s.patchLegendEntry(li, k, { label: e.target.value })} />
                          <Select ariaLabel={t('chartBind.legend.follow')} value={entry.seriesNode}
                            options={[{ value: '', label: t('chartBind.legend.custom') },
                              ...s.form.series.filter(sr => sr.node).map(sr => ({ value: sr.node, label: sr.node }))]}
                            onChange={v => s.patchLegendEntry(li, k, { seriesNode: v })} />
                          <Button variant="ghost" size="sm" disabled={lg.entries.length === 1} data-chart-legend-entry-remove={k}
                            aria-label={t('chartBind.legend.removeEntry')} title={t('chartBind.legend.removeEntry')}
                            onClick={() => s.removeLegendEntry(li, k)}><X size={ICON_SIZE.xs} aria-hidden /></Button>
                        </div>
                      ))}
                      <Button variant="ghost" size="sm" className="-ml-2.5" data-chart-legend-entry-add onClick={() => s.addLegendEntry(li)}>{t('chartBind.legend.addEntry')}</Button>
                    </div>
                  ))}
                  {s.form.legend.length === 0 && <Button variant="ghost" size="sm" className="-ml-2.5" data-chart-legend-add onClick={s.addLegend}>{t('chartBind.legend.add')}</Button>}
                </fieldset>
              </div>
            </Details>
            </>}
            <datalist id="chart-bind-legend-texts">
              {s.scene?.nodes.filter(n => n.text).map(n => <option key={n.id} value={n.text!}>{n.id}</option>)}
            </datalist>
            <datalist id="chart-bind-nodes">{s.scene?.nodes.map(n => <option key={n.id} value={n.id}>{n.text ?? n.tag}</option>)}</datalist>
            <datalist id="chart-bind-columns">{columns.map(c => <option key={c} value={c} />)}</datalist>
          </fieldset>
          {tableError && !s.error && <p className="text-sm text-danger-content">{tableError}</p>}
          {s.error && <p ref={errorRef} className="scroll-mb-3 text-sm text-danger-content">{s.error.message}</p>}
          {confirmError && <p ref={confirmErrorRef} className="scroll-mb-3 text-sm text-danger-content" data-chart-confirm-error>{confirmError.text}</p>}
        </div>
      </div>
    </Dialog>
  )
}

const GRAPHIC_TAGS = ['path', 'rect', 'circle', 'ellipse', 'line', 'polygon', 'polyline', 'image', 'use', 'g']

function tagLabel(n: { id: string, tag: string }, t: (key: string) => string): string {
  const tag = n.tag
  if (graphicRank(n) === 2) return t('chartBind.tag.axis')
  if (tag === 'g') return t('chartBind.tag.group')
  if (tag === 'image') return t('chartBind.tag.image')
  if (tag === 'rect') return t('chartBind.tag.rect')
  if (tag === 'circle' || tag === 'ellipse' || tag === 'use') return t('chartBind.tag.marker')
  return t('chartBind.tag.line')
}

function MatrixCellEditor({ rows, encoding, edits, onChange, binned }: {
  rows: string[]; encoding: GridEncoding; edits: Record<string, string>; onChange: (edits: Record<string, string>) => void; binned?: boolean
}) {
  const { t } = useTranslation()
  const [row, setRow] = useState('1')
  const [column, setColumn] = useState('1')
  const r = Number(row) - 1, c = Number(column) - 1
  const width = useMemo(() => floatGridRow(rows[0], encoding).length, [rows, encoding])
  const values = useMemo(() => Number.isInteger(r) && r >= 0 && r < rows.length ? floatGridRow(rows[r], encoding) : undefined, [rows, encoding, r])
  const active = values && Number.isInteger(c) && c >= 0 && c < width
  const cellDisabledReason = active ? undefined : !values
    ? `${t('chartBind.matrixRow')} 1–${rows.length}`
    : `${t('chartBind.matrixColumn')} 1–${width}`
  const key = [r, c].join(',')
  return <fieldset className="min-w-0 space-y-1.5 text-xs">
    <legend className="mb-1 text-xs text-ink-2">
      {t(binned ? 'chartBind.binMatrixTitle' : 'chartBind.matrixCells', { rows: rows.length, cols: width })}</legend>
    {binned && <p className="text-ink-3">{t('chartBind.manualBinning')}</p>}
    <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_minmax(0,1.6fr)] gap-2">
      <TextInput aria-label={t('chartBind.matrixRow')} data-chart-grid-row type="number" min={1} max={rows.length}
        value={row} onChange={e => setRow(e.target.value)} suffix={t('chartBind.matrixRow')} />
      <TextInput aria-label={t('chartBind.matrixColumn')} data-chart-grid-column type="number" min={1} max={width}
        value={column} onChange={e => setColumn(e.target.value)} suffix={t('chartBind.matrixColumn')} />
      <TextInput aria-label={t('chartBind.matrixValue')} data-chart-grid-cell disabled={!active}
        title={cellDisabledReason ?? t('chartBind.matrixValueHelp')} aria-description={cellDisabledReason} placeholder={cellDisabledReason}
        value={active ? (edits[key] ?? String(values[c] ?? 'NA')) : ''}
        onChange={e => onChange({ ...edits, [key]: e.target.value })} />
    </div>
  </fieldset>
}
