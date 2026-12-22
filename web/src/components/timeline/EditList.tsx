import { useMemo } from 'react'
import { useTranslation } from 'react-i18next'
import { msg, t as translate } from '@/i18n'
import { useLocale } from '@/i18n/react'
import type { ChangeValue } from '@/lib/vectorChanges'
import { clearOverrides, enterElementEdit } from '@/store/actions'
import { useDocumentStore } from '@/store/documentStore'
import { usePanelDisplayManifest, usePanelRender } from '@/store/renderStore'
import { useUiStore } from '@/store/uiStore'
import type { PanelObject } from '@/types/document'
import { engineLabel, propLabel } from '../inspector/roles/registry'
import { useCurrentFigure } from '../left/useProblemScope'
import { IconButton } from '../ui/Button'
import { EmptyState } from '../ui/EmptyState'
import { ICON_SIZE } from '../ui/Icon'
import { RotateCcw } from '../ui/icons'
import { editGroups, type EditGroup, type EditRow } from './editListModel'

const FIGURE_GID = 'figure'

/**
 * 时间线页签的「修改」视图（ADR 0101 2026-12-22 修订）：当前这张图被改过的每一处，可单独撤回。
 * 不是第二份历史：列的就是 `panel.overrides`，撤回走与字段旁「↺」同一个 `clearOverrides`（一次 = 一条可撤销的历史）。
 */
export function EditList() {
  const { t } = useTranslation('inspector')
  const locale = useLocale()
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
    <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto px-3 pb-3 pt-1" data-edit-list={panel.id}>
      {groups.map((g) => (
        <section key={`${g.gid}${g.gone ? ' gone' : ''}`} data-edit-group={g.gid}>
          <GroupTitle panelId={panel.id} group={g} />
          {g.rows.map((r) => (
            <Row key={r.prop} panelId={panel.id} group={g} row={r} />
          ))}
        </section>
      ))}
    </div>
  )
}

function GroupTitle({ panelId, group }: { panelId: string; group: EditGroup }) {
  const { t } = useTranslation('inspector')
  const name = group.gone ? t('editList.gone') : group.label ? engineLabel(group.label) : t('editList.other')
  const cls = 'block h-7 max-w-full truncate text-left text-sm font-medium leading-7 text-ink'
  if (group.gone || !group.label) return <p className={cls}>{name}</p>
  return (
    <button
      type="button"
      title={name}
      className={`${cls} rounded-sm outline-none hover:underline focus-visible:focus-ring`}
      onClick={() => {
        if (!enterElementEdit(panelId, { leftTab: 'keep' })) return
        useUiStore.getState().setSelectedGid(group.gid === FIGURE_GID ? null : group.gid)
      }}
    >
      {name}
    </button>
  )
}

function Row({ panelId, group, row }: { panelId: string; group: EditGroup; row: EditRow }) {
  const { t } = useTranslation('inspector')
  const label = row.copy ? t('editList.copy') : propLabel(row.prop, group.role)
  const history = msg('history.clearProp', { prop: label }, 'workspace')
  return (
    // 五列定宽：属性 | 改前 | → | 改后 | 撤回——每一行的箭头落在同一条竖线上
    <div
      className="grid h-7 grid-cols-[6rem_minmax(0,1fr)_0.75rem_minmax(0,1fr)_auto] items-center gap-x-2 text-xs"
      data-edit-row={row.prop}
    >
      <span className="truncate text-ink-2" title={label}>
        {label}
      </span>
      <span className="flex min-w-0 text-ink-3">{row.before && <Value v={row.before} />}</span>
      <span aria-hidden className="text-center text-ink-3" data-edit-arrow>
        {row.before && '→'}
      </span>
      <span className="flex min-w-0 text-ink">{!row.copy && <Value v={row.after ?? { text: t('editList.changed') }} />}</span>
      <IconButton
        label={translate('history.clearProp', { ns: 'workspace', prop: label })}
        iconSize="sm"
        data-edit-undo
        onClick={() => clearOverrides(panelId, history, row.targets)}
      >
        <RotateCcw size={ICON_SIZE.xs} />
      </IconButton>
    </div>
  )
}

/** 颜色 = 圆点 + 色号；放不下就截断，悬停看全 */
function Value({ v }: { v: ChangeValue }) {
  return (
    <span className="flex min-w-0 items-center gap-1.5" title={v.text}>
      {v.color && (
        <span aria-hidden className="size-3 shrink-0 rounded-full inset-ring inset-ring-ink/25" style={{ backgroundColor: v.color }} />
      )}
      <span className="min-w-0 truncate tabular-nums">{v.text}</span>
    </span>
  )
}
