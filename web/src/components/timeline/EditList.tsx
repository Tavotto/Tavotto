import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { msg, t as translate } from '@/i18n'
import { useLocale } from '@/i18n/react'
import type { Manifest } from '@/lib/api'
import { cn } from '@/lib/utils'
import type { ChangeValue } from '@/lib/vectorChanges'
import { clearOverrides, enterElementEdit } from '@/store/actions'
import { useDocumentStore } from '@/store/documentStore'
import { usePanelDisplayManifest, usePanelRender } from '@/store/renderStore'
import { useUiStore } from '@/store/uiStore'
import type { PanelObject } from '@/types/document'
import { engineLabel, propLabel } from '../inspector/roles/registry'
import { useCurrentFigure } from '../left/useProblemScope'
import { ElementSample } from '../inspector/ElementSample'
import { Card } from '../ui/Card'
import { IconButton } from '../ui/Button'
import { EmptyState } from '../ui/EmptyState'
import { ICON_SIZE } from '../ui/Icon'
import { ChevronDown, RotateCcw } from '../ui/icons'
import { pendingElementGlyph, sampleValues } from '../inspector/pendingGlyph'
import { editGroups, type EditGroup, type EditRow } from './editListModel'

const FIGURE_GID = 'figure'

/**
 * 时间线页签的「修改」视图（ADR 0101 2026-12-22 修订）：当前这张图被改过的每一处，可单独撤回。
 * 不是第二份历史：列的就是 `panel.overrides`，撤回走与字段旁「↺」同一个 `clearOverrides`（一次 = 一条可撤销的历史）。
 */
export function EditList() {
  const { t } = useTranslation('inspector')
  const locale = useLocale()
  const [open, setOpen] = useState<string | null>(null)
  const figure = useCurrentFigure()
  const panel = useDocumentStore((s) => {
    const o = figure.id ? s.doc.objects.find((x) => x.id === figure.id) : undefined
    return o?.type === 'panel' ? (o as PanelObject) : null
  })
  const manifest = usePanelDisplayManifest(panel)
  const status = usePanelRender(panel)?.status
  // 名字与取值在这里成文：换语言要重算
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const groups = useMemo(() => (panel ? editGroups(panel, manifest) : []), [panel, manifest, locale])
  if (!panel || !groups.length)
    return (
      <p className="px-3 py-3 text-xs text-ink-2" data-edit-list-empty>
        {panel ? t('editList.empty') : t('editList.pick')}
      </p>
    )
  // 这一会话还没渲染过（重开项目后先用存档画面显示）：元素名与改前值要引擎读出来。**不自动跑脚本**，由用户点一下——
  // 与「样式」面板同一个状态、同一个动作。渲染失败时不拦：照样列出、照样能撤回
  if (!manifest && panel.script && status !== 'error') {
    const loading = status === 'rendering'
    return (
      <div data-edit-list-load>
        <EmptyState
          art="pencil"
          title={t('editList.needRender')}
          hint={loading ? t('stylePanel.building', { ns: 'workspace' }) : undefined}
          action={loading ? undefined : { label: t('editList.load'), onClick: () => enterElementEdit(panel.id, { leftTab: 'keep' }) }}
        />
      </div>
    )
  }
  return (
    <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto px-3 pb-3 pt-2.5" data-edit-list={panel.id}>
      {groups.map((g) => {
        const key = `${panel.id} ${g.gid}${g.gone ? ' gone' : ''}`
        return <EditCard key={key} panel={panel} group={g} manifest={manifest} open={open === key} onOpen={(v) => setOpen(v ? key : null)} />
      })}
    </div>
  )
}

/** 一个元素一张卡：只改了一项就直接写在卡上；多项先只说改了哪些，点开看改前改后、逐项撤回 */
function EditCard({ panel, group, manifest, open, onOpen }: {
  panel: PanelObject
  group: EditGroup
  manifest: Manifest | null
  open: boolean
  onOpen: (v: boolean) => void
}) {
  const { t } = useTranslation('inspector')
  const panelId = panel.id
  const name = group.gone ? t('editList.gone') : group.label ? engineLabel(group.label) : t('editList.other')
  const only = group.rows.length === 1 ? group.rows[0] : null
  // 收起时只说改了哪些：三项以内全写，多了写前两项再说总数
  const names = [...new Set(group.rows.map((r) => (r.copy ? t('editList.copy') : propLabel(r.prop, r.role))))]
  const summary = names.length > 3 ? t('editList.more', { names: names.slice(0, 2).join(' · '), total: names.length }) : names.join(' · ')
  const canLocate = !group.gone && !!group.label
  // 点卡片 = 在图上指出这个元素；多项的同时展开。收起时不动选择
  const onClick = () => {
    if (!only) onOpen(!open)
    if ((only || !open) && canLocate && enterElementEdit(panelId, { leftTab: 'keep' }))
      useUiStore.getState().setSelectedGid(group.gid === FIGURE_GID ? null : group.gid)
  }
  return (
    <Card padding="none" className="shrink-0" data-edit-group={group.gid}>
      <div className="relative flex items-center gap-2 py-1.5 pl-2 pr-2" data-edit-row={only?.prop}>
        {(!only || canLocate) && (
          <button
            type="button"
            aria-label={name}
            aria-expanded={only ? undefined : open}
            data-edit-card
            onClick={onClick}
            className="absolute inset-0 rounded-lg outline-none focus-visible:focus-ring"
          />
        )}
        <ElementSample role={group.role ?? ''} v={sampleValues(group.gid, manifest, panel)} glyph={pendingElementGlyph(panel, manifest?.elements.find((e) => e.gid === group.gid))} />
        <span className="pointer-events-none relative min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-ink" title={name}>
            {name}
          </span>
          {only ? (
            <span className="flex min-w-0 items-center gap-1.5 text-xs text-ink-3">
              <span className="shrink-0">{rowLabel(only, t)}</span>
              {only.before && (
                <>
                  <Value v={only.before} />
                  <span aria-hidden>→</span>
                </>
              )}
              {!only.copy && (
                <span className="flex min-w-0 text-ink">
                  <Value v={only.after ?? { text: t('editList.changed') }} />
                </span>
              )}
            </span>
          ) : (
            !open && (
              <span className="block truncate text-xs text-ink-3">
                {summary}
              </span>
            )
          )}
        </span>
        {only ? (
          <Undo panelId={panelId} row={only} />
        ) : (
          <span className="pointer-events-none relative flex size-7 shrink-0 items-center justify-center text-ink-3">
            <ChevronDown size={ICON_SIZE.xs} className={cn('transition-transform duration-fast', open && 'rotate-180')} />
          </span>
        )}
      </div>
      {!only && open && (
        <div className="pb-2 pl-4 pr-2">
          {group.rows.map((r) => (
            <Row key={`${r.gid} ${r.prop}`} panelId={panelId} row={r} />
          ))}
        </div>
      )}
    </Card>
  )
}

type T = (key: 'editList.copy') => string
const rowLabel = (r: EditRow, t: T) =>
  r.copy ? t('editList.copy') : [r.part && engineLabel(r.part), propLabel(r.prop, r.role)].filter(Boolean).join(' · ')

function Undo({ panelId, row }: { panelId: string; row: EditRow }) {
  const { t } = useTranslation('inspector')
  const label = rowLabel(row, t)
  return (
    <IconButton
      label={translate('history.clearProp', { ns: 'workspace', prop: label })}
      iconSize="sm"
      className="relative shrink-0 text-ink-3 hover:text-ink"
      data-edit-undo
      onClick={() => clearOverrides(panelId, msg('history.clearProp', { prop: label }, 'workspace'), row.targets)}
    >
      <RotateCcw size={ICON_SIZE.xs} />
    </IconButton>
  )
}

function Row({ panelId, row }: { panelId: string; row: EditRow }) {
  const { t } = useTranslation('inspector')
  const label = rowLabel(row, t)
  return (
    // 五列定宽：属性 | 改前 | → | 改后 | 撤回——每一行的箭头落在同一条竖线上
    <div className="grid h-7 grid-cols-[6rem_minmax(0,1fr)_0.75rem_minmax(0,1fr)_auto] items-center gap-x-1.5 text-xs" data-edit-row={row.prop}>
      <span className="truncate text-ink-2" title={label}>
        {label}
      </span>
      <span className="flex min-w-0 text-ink-3">{row.before && <Value v={row.before} />}</span>
      <span aria-hidden className="text-center text-ink-3" data-edit-arrow>
        {row.before && '→'}
      </span>
      <span className="flex min-w-0 text-ink">{!row.copy && <Value v={row.after ?? { text: t('editList.changed') }} />}</span>
      <Undo panelId={panelId} row={row} />
    </div>
  )
}

/** 颜色 = 圆点 + 色号；放不下就截断，悬停看全 */
function Value({ v }: { v: ChangeValue }) {
  return (
    <span className="flex min-w-0 items-center gap-1.5" title={v.text}>
      {v.color && (
        <span aria-hidden className="size-3 shrink-0 rounded-full inset-ring inset-ring-ink/40" style={{ backgroundColor: v.color }} />
      )}
      <span className="min-w-0 truncate tabular-nums">{v.text}</span>
    </span>
  )
}
