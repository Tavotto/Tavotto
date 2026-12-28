import { cn } from '@/lib/utils'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { JournalPicker, type JournalPickTarget } from '@/components/journal/JournalPicker'
import { Row } from '@/components/ui/Field'
import { fieldBoxTrigger } from '@/components/ui/fieldBox'
import { Select } from '@/components/ui/Select'
import { MultiSelect } from '@/components/ui/MultiSelect'
import { draftClearJournal, draftPickJournal, draftPickV2Only, specParts } from '@/lib/dataFigureSpec'
import { journalCatalogUi } from '@/lib/journalUi'
import { currentProjectId } from '@/lib/session'
import { previewOf, previewValueColumns } from '@/lib/dataFigureAdapter'
import { confirmStateOf, ERROR_KINDS } from '@/lib/dataConfirm'
import { ConfirmPicker } from './ConfirmPicker'
import { dataFigureEpoch, overviewKeyOf, useDataFigureStore, type ConfirmKey, type RoleKey } from '@/store/dataFigureStore'
import { useDocumentStore } from '@/store/documentStore'
import { useJournalCatalogStore } from '@/store/journalCatalogStore'
import { useJournalV2Store } from '@/store/journalV2Store'
import { blockName, headerKey, sheetRefOf, type CellMode } from '@/lib/dataFigure'
import type { AiDataWide } from '@/lib/api'
import { diffSuggestion } from '@/lib/dataUnderstanding'
import type { SignifEnd } from '@/lib/signif'
import { GroupSubsetSelect, groupSubsetOf } from './GroupSubsetSelect'
import { PrepareThread } from './PrepareThread'
import { ReferenceRow } from './ReferenceRow'
import { SignifSelect } from './SignifSelect'
import { UnderstandingNotice } from './UnderstandingNotice'

/**
 * 右栏「期刊」一行的写入目标：只改草稿自己的规范绑定（`dataFigureStore.setSpecBinding`），不碰任何画布的 `doc.profile`、不进撤销栈。
 * 读的都是**点选落定那一刻**的活值（选择器等下载期间草稿可能已经变了）；页宽只用来喂「不按期刊」的退路记录，草稿本身没有页面。
 */
function draftTarget(ref: JournalPickTarget['ref']): JournalPickTarget {
  const pageW = () => useDocumentStore.getState().doc.page.w
  const cur = () => useDataFigureStore.getState().specBinding
  const set = (b: ReturnType<typeof cur>) => useDataFigureStore.getState().setSpecBinding(b)
  return {
    ref,
    select: (id, v2) => {
      useJournalV2Store.getState().remember(id, v2)
      set(draftPickJournal(id, v2, cur(), pageW(), useJournalCatalogStore.getState().catalog))
    },
    selectV2Only: (entry, patch) => {
      useJournalV2Store.getState().remember(entry.id, patch)
      set(draftPickV2Only(entry, patch, cur(), pageW()))
    },
    clear: () => set(draftClearJournal(cur())),
    origin: () => `${currentProjectId()}\u0000${dataFigureEpoch()}`,
  }
}

/** 标签放不下就截断、悬停看全（英文标签比列宽长时不撑高行） */
const rowLabel = (text: string) => (
  <span className="block truncate text-base" title={text}>
    {text}
  </span>
)

const baseName = (p: string): string => p.slice(p.lastIndexOf('/') + 1)
/** 「不要横轴 / 不分组」的取值：不会和任何列名撞（列名里不会有控制字符） */
const NONE = '\u0000none'
/** 横轴下拉里「数据排布」两项的取值前缀（同理不会和列名撞） */
const WIDE = '\u0000wide:'

/** 标题行右端的小胶囊（「试试建议」） */
const CAPSULE = 'h-6 shrink-0 rounded-full border border-border bg-surface-hover px-2.5 text-xs font-medium text-ink outline-none hover:bg-border focus-visible:focus-ring'

/**
 * 右侧面板在临时标签激活时显示的这份数据：文件名、行列数；横轴 / 纵轴 / 分组三个下拉（值与可选的列来自响应的 `roles`，
 * 某个角色没有可选的列就不显示那一行；横轴多一项「不要横轴」，分组多一项「不分组」）；有非数字格时一行「N 格不是数字」+ 下拉
 * （不画这 N 行 / 只用里面的数字，多列时对每一列都带上同一个处理方式）。
 * 改任何一项都带着 `answers` 重新出候选；这些下拉始终挂在这里（重新出候选期间 `roles` / `mixed` 不清），不会闪。
 */
/** 一张图上纵轴最多选几列：= 后端 `ai_data_recipe.MULTI_Y_MAX`（趋势图多条纵轴）= `STACK_MAX_COLUMNS`（把列当分组），都是 `MAX_GROUP_LEVELS`（颜色分得清的上限）。排序点图只取 3 列（`RANK_MULTI_MAX`）、单位不同的不共轴，超出的由后端按「不合格当没给」处理、响应的 `roles.y` 如实回报 */
export const MAX_Y_COLUMNS = 8

export function DataPanel() {
  const { t } = useTranslation('ai')
  const selected = useDataFigureStore((s) => s.selected)
  const group = useDataFigureStore((s) => s.group)
  const overviews = useDataFigureStore((s) => s.overviews)
  const headerRows = useDataFigureStore((s) => s.headerRows)
  const mixed = useDataFigureStore((s) => s.mixed)
  const roles = useDataFigureStore((s) => s.roles)
  const busy = useDataFigureStore((s) => s.drawingId != null)
  const loading = useDataFigureStore((s) => s.phase === 'loading')
  const understanding = useDataFigureStore((s) => s.understanding)
  const suggestion = useDataFigureStore((s) => s.suggestion)
  const journalRef = useDataFigureStore((s) => s.specBinding?.journalRef)
  const figureStyle = useDataFigureStore((s) => s.figureStyle)
  const target = useMemo(() => draftTarget(journalRef), [journalRef])
  const candidates = useDataFigureStore((s) => s.candidates)
  const thumbs = useDataFigureStore((s) => s.thumbs)
  const previewKey = useDataFigureStore((s) => s.previewKey)
  const errorConfirmed = useDataFigureStore((s) => s.errorConfirmed)
  const designAsked = useDataFigureStore((s) => s.designAsked)
  const purpose = useDataFigureStore((s) => s.purpose)
  // 点选即显示所选：等新一批候选回来之前下拉先显示用户点的，回来（`purpose` 换成新响应）就以响应为准
  // 显著性标注能标的位置：重出期间没有候选时沿用上一次的，正开着的浮层不会被收掉
  const lastSignif = useRef<SignifEnd[] | null>(null)
  const [pendingPurpose, setPendingPurpose] = useState<string | null>(null)
  useEffect(() => setPendingPurpose(null), [purpose])
  const answers = useDataFigureStore((s) => s.answers)
  const hasSubset = useDataFigureStore((s) => groupSubsetOf(s) != null)
  if (!selected) return null
  const ov = overviews[overviewKeyOf(selected, headerRows)]?.data ?? null
  // 挑过一块：几块的清单在整张工作表那份概览里
  const sheet = !group && selected.region ? overviews[overviewKeyOf(sheetRefOf(selected), headerRows)]?.data : undefined
  const blocks = sheet?.blocks
  const original = ov?.frequency?.region
  const fromSummary = selected.region && sheet?.frequency?.region === selected.region
  // 合画：概览只有第一份的，行列数不代表整组，不显示
  const rows = !group && ov?.status === 'ok' ? ov.rows : null
  const cols = !group && ov?.status === 'ok' ? ov.columns : null
  // 附着的汇总行（均值 / 标准误 / 样本量）不绘制：接在行列数后面说一句，悬停列出是哪几行
  const statRows = rows != null ? (ov?.stat_rows ?? []) : []
  const count = mixed ? mixed.columns.reduce((n, c) => n + c.nonNumeric, 0) : 0
  const pick = (key: RoleKey) => (v: string) => useDataFigureStore.getState().setRole(key, v === NONE ? 'none' : v)
  // 模型的建议和此刻不同、但用户已经动过下拉：标题行右侧一枚胶囊，点了才套用（建议与此刻相同时 diff 为空，什么都不显示）
  const diff = suggestion ? diffSuggestion(suggestion, roles, useDataFigureStore.getState().headerRowUsed, headerRows[headerKey(selected)] != null, useDataFigureStore.getState().answers) : null
  const diffTitle = diff
    ? (['x', 'y', 'group'] as const)
        .filter((k) => diff.picks[k] !== undefined)
        .map((k) => {
          const v = diff.picks[k]!
          return `${t(`dataFigureV2.panel.${k}`)} ${Array.isArray(v) ? v.join('、') : v === 'none' ? t(k === 'x' ? 'dataFigureV2.panel.noX' : 'dataFigureV2.panel.noGroup') : v}`
        })
        .join(' · ')
    : ''
  // 「需要你确认」：事实在后端（候选带 `error`、响应带 `error_confirmed`、`defaults` 里有 `pick_design`），这里只翻译成行。
  // 误差线看的是**此刻预览的那一张**；重复测量一旦问过就留着（确认后后端不再问，但那一行要能再改）
  const shownCand = previewOf(candidates, thumbs, previewKey)
  const signifAt = shownCand ? (shownCand.signif?.at ?? null) : loading ? lastSignif.current : null
  lastSignif.current = signifAt
  // 横向排序点图（`ranking_dots`）与森林图（`forest`）把数值画在横轴上：此刻预览的是它时，数值列那一行写「数值」（已批准的 `groupLevels.value`），别的图仍是「纵轴」；切换预览的备选标签跟着变
  // 请求在途时先显示用户刚选的纵轴（回来后以响应的 `roles.y` 为准）：`answers.y` 是字符串（单列）或数组（多列）
  const askedY = typeof answers.y === 'string' ? [answers.y] : Array.isArray(answers.y) ? (answers.y as string[]) : []
  const yShown = loading && askedY.length > 0 ? askedY : previewValueColumns(roles, shownCand)
  const yLabelKey = shownCand?.title_code === 'ranking_dots' || shownCand?.title_code === 'forest' || shownCand?.values?.orient === 'h' ? 'dataFigureV2.groupLevels.value' : 'dataFigureV2.panel.y'
  // 热图（ADR 0178 修订 2026-12-15）画的是名字列 × 全部数值列，与这里的横轴 / 纵轴不是同一回事：预览它时收起这两行，免得读成「只画了这两列」
  const heatmapShown = shownCand?.title_code.startsWith('heatmap') ?? false
  // 判据在 `lib/dataConfirm`（对话里的备选卡片读同一份）
  const { errKind, colFacts, kindsDiffer, mixedUnsure, errorDone, designDone, pendingError, errorNow, errorLocked, pendingDesign, designTopic, designOptions } = confirmStateOf(shownCand, answers, errorConfirmed, designAsked)
  const usedKinds = kindsDiffer && !mixedUnsure
    ? [...new Set(colFacts!.map((c) => c.kind))].map((k) => t(`dataFigureV2.confirm.short.${k}`)).join(t('dataFigureV2.confirm.join'))
    : undefined
  const confirm = (key: ConfirmKey) => (v: string) => useDataFigureStore.getState().setConfirm(key, v)
  const optLabel = (v: string, key?: ConfirmKey) =>
    key === 'design' && designTopic === 'pairing' ? t(`dataFigureV2.confirm.pairingOption.${v}`) : t(`dataFigureV2.confirm.option.${v}`)
  /** 一行确认项：待确认时控件是空值 + 把当前取值写在触发器上（选任何一项，包括仍选当前这个，才算确认） */
  const confirmRow = (key: ConfirmKey, kinds: readonly string[], now: string, done: boolean, nowLabel?: string, locked = false) => (
    <div key={key} data-data-role={key} className="contents">
      <Row label={rowLabel(t(`dataFigureV2.confirm.${key === 'design' ? designTopic : key}`))} labelWidth={LABEL_W}>
        <Select
          value={done ? now : ''}
          disabled={busy || locked}
          ariaLabel={t(`dataFigureV2.confirm.${key === 'design' ? designTopic : key}`)}
          onChange={confirm(key)}
          options={kinds.map((k) => ({ value: k, label: optLabel(k, key) }))}
          title={nowLabel ?? optLabel(now, key)}
          // 待确认时值是空的（选「当前这个」也要算一次选择），当前取值写在占位上
          placeholder={done ? undefined : (nowLabel ?? optLabel(now, key))}
        />
      </Row>
    </div>
  )
  // 「目的」：选项与当前值都以响应为准（`source` 是 data 还是 user 这一行上不区分）；没有 / 选项不足两个 / code 为 null 不出这一行；
  // 当前值万一不在选项里（后端不该这样）补进去，免得下拉显示一个选不到的值
  const purposeOptions = purpose && purpose.code && purpose.options.length >= 2 ? (purpose.options.includes(purpose.code) ? purpose.options : [purpose.code, ...purpose.options]) : null
  const asOptions = (list: string[], none?: string) => [...(none ? [{ value: NONE, label: none }] : []), ...list.map((c) => ({ value: c, label: c }))]
  return (
    <div data-data-panel className="flex min-h-0 flex-1 flex-col overflow-y-auto px-3 pb-3 pt-2">
      <header className={cn('flex flex-col', rows != null && cols != null ? 'mb-3.5' : 'mb-2.5')}>
        {(understanding || (diff && !busy)) && <p className="flex h-6 items-center justify-end gap-2 type-caption">
          {diff && !busy ? (
            <button
              type="button"
              data-data-suggest
              title={diffTitle || undefined}
              onClick={() => useDataFigureStore.getState().applySuggestion()}
              className={CAPSULE}
            >
              {t('dataFigureV2.suggest.apply')}
            </button>
          ) : understanding ? (
            <span data-data-reading className="text-xs font-normal text-ink-3">
              {t('dataFigureV2.suggest.reading')}
            </span>
          ) : null}
        </p>}
        <h2 className="type-heading min-w-0 break-words py-1" title={group ? undefined : selected.path}>
          {group ? (
            t('dataFigureV2.batch.groupTitle', { count: group.length })
          ) : (
            // 文件名 / 工作表名是用户自己的字符串：原样显示，不套标题类的中西文自动留白（`[data-literal]`，见 index.css）
            <span data-literal>{baseName(selected.path)}</span>
          )}
          {!group && selected.sheet ? (
            <span className="font-normal text-ink-3">
              {' · '}
              <span data-literal>{selected.sheet}</span>
            </span>
          ) : null}
        </h2>
        {rows != null && cols != null && (
          <p data-data-panel-meta className="text-sm text-ink-2 tabular-nums">
            {ov?.frequency
              ? t('dataFigureV2.list.frequency', ov.frequency)
              : t('dataFigureV2.list.fileMeta', { rows, columns: cols })}
            {(original || fromSummary) && (
              <button
                data-data-toggle-frequency
                type="button"
                className={`${CAPSULE} ml-2`}
                disabled={busy}
                onClick={() => useDataFigureStore.getState().select(original ? { ...selected, region: original } : sheetRefOf(selected))}
              >
                {t(original ? 'dataFigureV2.list.rawRecords' : 'dataFigureV2.list.countRecords')}
              </button>
            )}
            {statRows.length > 0 && (
              <span
                data-data-stat-rows
                title={statRows.map((r) => (r.line > 0 ? t('dataFigureV2.list.statRow', { name: r.name, line: r.line }) : r.name)).join(t('dataFigureV2.confirm.join'))}
              >
                {' · '}
                {t('dataFigureV2.list.statRows', { count: statRows.length })}
              </span>
            )}
          </p>
        )}
      </header>
      <UnderstandingNotice />
      <PrepareThread />
      {blocks && selected.region && (
        <div data-data-role="block" className="mb-1">
          <Row label={rowLabel(t('dataFigureV2.blocks.row'))} labelWidth={LABEL_W}>
            <Select
              value={selected.region}
              disabled={busy}
              ariaLabel={t('dataFigureV2.blocks.row')}
              onChange={(region) => useDataFigureStore.getState().select({ ...selected, region })}
              options={blocks.map((b) => ({ value: b.region, label: blockName(b) }))}
            />
          </Row>
        </div>
      )}
      {journalCatalogUi() && (
        <div data-data-role="journal" className="mb-3 flex flex-col gap-1">
          <Row label={rowLabel(t('journal.title', { ns: 'dialogs' }))} labelWidth={LABEL_W}>
            <JournalPicker target={target} triggerClassName={fieldBoxTrigger} disabled={busy} />
          </Row>
          {figureStyle && (
            <p data-data-spec className="pl-[calc(60px+1rem)] text-xs text-balance text-ink-3 tabular-nums">
              {t('dataFigureV2.spec.line', {
                parts: specParts(figureStyle)
                  .map((p) => t(`dataFigureV2.spec.${p.key}`, p.values))
                  .join(t('dataFigureV2.spec.join')),
              })}
            </p>
          )}
        </div>
      )}
      {roles && <ReferenceRow label={rowLabel(t('dataFigureV2.reference.label'))} labelWidth={LABEL_W} disabled={busy} />}
      {roles && (
        <div data-data-roles className="flex flex-col gap-1">
          {!heatmapShown && (roles.options.x.length > 0 || (roles.wideOptions?.length ?? 0) > 0) && (
            <div data-data-role="x" className="contents">
              <Row label={rowLabel(t('dataFigureV2.panel.x'))} labelWidth={LABEL_W}>
                {/* 「数据排布」两项（外部评审 P7）放在横轴下拉的末尾一组：只由用户点选，不加新行；选了别的横轴 = 回到按列选 */}
                <Select
                  value={roles.wide ? `${WIDE}${roles.wide}` : (roles.x ?? NONE)}
                  disabled={busy}
                  ariaLabel={t('dataFigureV2.panel.x')}
                  onChange={(v) => (v.startsWith(WIDE) ? useDataFigureStore.getState().setWide(v.slice(WIDE.length) as AiDataWide) : pick('x')(v))}
                  options={[
                    ...asOptions(roles.options.x, t('dataFigureV2.panel.noX')),
                    ...(roles.wideOptions ?? []).map((w) => ({ value: `${WIDE}${w}`, label: t(`dataFigureV2.panel.wide.${w}`), group: t('dataFigureV2.panel.wide.heading') })),
                  ]}
                />
              </Row>
            </div>
          )}
          {!heatmapShown && roles.options.y.length > 0 && (
            <div data-data-role="y" className="contents">
              <Row label={rowLabel(t(yLabelKey))} labelWidth={LABEL_W}>
                {roles.options.y.length > 1 && !roles.field ? (
                  // 数值列有好几列：可多选（趋势图每列一条线、排序点图同一行几个颜色的点，各图类的上限与「同量纲才共轴」由后端定）。显示的是**实际画出的**列
                  // （预览另一指标时跟随预览），请求在途时先显示用户刚选的；后端没采用的列（超过上限 / 单位不同）回来之后就不在了，不显示用户勾了而图没画的
                  <MultiSelect
                    values={yShown}
                    max={MAX_Y_COLUMNS}
                    keepPickOrder
                    options={roles.options.y.map((c) => ({ value: c, label: <span data-literal>{c}</span>, title: c, searchText: c }))}
                    defaultValues={[]}
                    isDefault
                    onCommit={(names) => names && useDataFigureStore.getState().setY(names)}
                    triggerLabel={(count) => (yShown.length === count ? yShown.join('、') : t('dataFigureV2.groupLevels.selected', { shown: count, total: roles.options.y.length }))}
                    title={yShown.join('、')}
                    ariaLabel={t(yLabelKey)}
                    searchLabel={t('dataFigureV2.groupLevels.filter')}
                    emptyLabel={t('dataFigureV2.groupLevels.noMatch')}
                    minTitle={t('dataFigureV2.groupLevels.keepOne')}
                    note={t('dataFigureV2.groupLevels.max', { max: MAX_Y_COLUMNS })}
                    disabled={busy}
                    busy={busy}
                    dataAnchor="y-multi"
                  />
                ) : (
                  <Select
                    value={roles.y ?? ''}
                    disabled={busy}
                    ariaLabel={t(yLabelKey)}
                    onChange={pick('y')}
                    options={asOptions(roles.options.y)}
                  />
                )}
              </Row>
            </div>
          )}
          {roles.field && (roles.options.color?.length ?? 0) > 0 && (
            // 平面分布图：每个位置的数值量（颜色）；只有场图才有这一行，与横轴 / 纵轴同一列宽、同一个下拉，不加说明
            <div data-data-role="color" className="contents">
              <Row label={rowLabel(t('dataFigureV2.panel.color'))} labelWidth={LABEL_W}>
                <Select
                  value={roles.color ?? ''}
                  disabled={busy}
                  ariaLabel={t('dataFigureV2.panel.color')}
                  onChange={pick('color')}
                  options={asOptions(roles.options.color ?? [])}
                />
              </Row>
            </div>
          )}
          {roles.options.group.length > 0 && (
            <div data-data-role="group" className="contents">
              <Row label={rowLabel(t('dataFigureV2.panel.group'))} labelWidth={LABEL_W}>
                <Select
                  value={roles.group ?? NONE}
                  disabled={busy}
                  ariaLabel={t('dataFigureV2.panel.group')}
                  onChange={pick('group')}
                  options={asOptions(roles.options.group, t('dataFigureV2.panel.noGroup'))}
                />
              </Row>
            </div>
          )}
          {hasSubset && (
            <div data-data-role="group-keep" className="contents">
              <Row label={rowLabel(t('dataFigureV2.groupLevels.label'))} labelWidth={LABEL_W}>
                <GroupSubsetSelect disabled={busy} />
              </Row>
            </div>
          )}
          {purpose && purposeOptions && (
            <div data-data-role="purpose" className="contents">
              <Row label={rowLabel(t('dataFigureV2.purpose.label'))} labelWidth={LABEL_W}>
                <Select
                  value={pendingPurpose ?? purpose.code!}
                  disabled={busy}
                  ariaLabel={t('dataFigureV2.purpose.label')}
                  onChange={(v) => {
                    // 点的就是此刻显示的也算用户确认过的目的（`answers.purpose`），后端据此把「假设」变成「用户点的」
                    setPendingPurpose(v)
                    useDataFigureStore.getState().setConfirm('purpose', v)
                  }}
                  options={purposeOptions.map((c) => ({ value: c, label: t(`dataFigureV2.purpose.${c}`) }))}
                />
              </Row>
            </div>
          )}
          {signifAt && (
            <div data-data-role="signif" className="contents">
              <Row label={rowLabel(t('dataFigureV2.signif.label'))} labelWidth={LABEL_W}>
                <SignifSelect at={signifAt} busy={busy} />
              </Row>
            </div>
          )}
          {/* 现成的误差列只确认未知的含义；列名已声明的种类只读。候选的实际种类优先于旧选择。 */}
          {kindsDiffer && !mixedUnsure && confirmRow('error', ERROR_KINDS, 'mixed', false, usedKinds, errorLocked)}
          {errorDone && confirmRow('error', ERROR_KINDS, errKind!, true, undefined, errorLocked)}
          {designAsked && designDone && confirmRow('design', designOptions, String(answers.design), true)}
        </div>
      )}
      {(pendingError || pendingDesign) && (
        <div data-data-confirm className="mt-3 flex flex-col gap-2">
          <p data-data-confirm-title className="flex h-6 items-center type-caption">
            {t('dataFigureV2.confirm.title')}
          </p>
          {pendingError && (
            <div data-data-role="error">
              <ConfirmPicker
                topic="error"
                label={t('dataFigureV2.confirm.error')}
                now={errorNow}
                nowLabel={errorNow && !(ERROR_KINDS as readonly string[]).includes(errorNow) ? optLabel(errorNow) : undefined}
                disabled={busy}
                options={ERROR_KINDS.map((k) => ({ value: k, label: optLabel(k), short: optLabel(k) }))}
                onConfirm={confirm('error')}
              />
            </div>
          )}
          {pendingDesign && (
            <div data-data-role="design">
              <ConfirmPicker
                topic={designTopic}
                label={t(`dataFigureV2.confirm.${designTopic}`)}
                now="unsure"
                disabled={busy}
                options={designOptions.map((v) => ({
                  value: v,
                  label: optLabel(v, 'design'),
                  short: v === 'unsure' ? optLabel(v, 'design') : t(`dataFigureV2.confirm.sketch.${designTopic}.${v}`),
                }))}
                onConfirm={confirm('design')}
              />
            </div>
          )}
        </div>
      )}
      {mixed && count > 0 && (
        <>
          <div className="my-2 h-px bg-border" />
          <Row label={t('dataFigureV2.panel.mixed', { count })} labelWidth="auto">
            <Select<CellMode>
              value={mixed.mode}
              disabled={busy}
              ariaLabel={t('dataFigureV2.panel.mixed', { count })}
              onChange={(m) => useDataFigureStore.getState().setMixedMode(m)}
              options={[
                { value: 'skip', label: t('dataFigureV2.option.skip', { count }) },
                { value: 'extract', label: t('dataFigureV2.option.extract') },
              ]}
            />
          </Row>
        </>
      )}
    </div>
  )
}

/** 标签列宽：放得下「重复测量」四个字（正文字号约 56px）；所有行同一个宽度，控件左缘对齐 */
const LABEL_W = 60

