import { useTranslation } from 'react-i18next'
import { MultiSelect } from '@/components/ui/MultiSelect'
import { peakNumber } from '@/lib/dataFigure'
import { useDataFigureStore } from '@/store/dataFigureStore'

/**
 * 右栏「显示」那一行的控件：分组列的水平很多、按子集画时，选画哪几个（`group_levels`，ADR 0178 修订 2026-12-03）。
 * 事实都在后端响应里（水平清单与顺序、峰值、能不能选、上限、当前画的是哪几个、是缺省还是用户选的），这里只翻译成多选列表；
 * 关闭浮层时选择有变化才带 `answers.group_keep` 重新出候选（`setGroupKeep`），「恢复默认」去掉它。
 * 没有子集（没有 `group_levels` / 被拒 / 分组列已不是它说的那一列）= 不渲染，调用方连同那一行一起不画。
 */
export function groupSubsetOf(state: Pick<ReturnType<typeof useDataFigureStore.getState>, 'groupLevels' | 'answers'>) {
  const gl = state.groupLevels
  return gl && gl.status === 'subset' && state.answers.group === gl.column ? gl : null
}

export function GroupSubsetSelect({ disabled }: { disabled?: boolean }) {
  const { t, i18n } = useTranslation('ai')
  const gl = useDataFigureStore((s) => groupSubsetOf(s))
  const asked = useDataFigureStore((s) => s.answers.group_keep)
  const loading = useDataFigureStore((s) => s.phase === 'loading')
  if (!gl) return null
  // 请求在途时先显示用户刚选的（回来后以响应为准）：这一行不闪、不跳
  const keep = loading && Array.isArray(asked) ? (asked as string[]) : gl.keep
  const p = 'dataFigureV2.groupLevels.'
  return (
    <MultiSelect
      values={keep}
      max={gl.max_shown}
      options={gl.levels.map((l) => {
        const peak = peakNumber(l.peak, i18n.language)
        return {
          value: l.name,
          // 水平名是用户的字符串：原样显示，不套中西文自动留白
          label: <span data-literal>{l.name}</span>,
          hint: peak == null ? undefined : t(`${p}peak`, { peak }),
          title: l.selectable ? l.name : t(`${p}tooLong`),
          disabled: !l.selectable,
          searchText: l.name,
        }
      })}
      onCommit={(names) => useDataFigureStore.getState().setGroupKeep(names)}
      triggerLabel={t(`${p}selected`, { shown: keep.length, total: gl.total })}
      title={keep.join(t('dataFigureV2.basis.listJoin'))}
      ariaLabel={t(`${p}label`)}
      searchLabel={t(`${p}filter`)}
      emptyLabel={t(`${p}noMatch`)}
      minTitle={t(`${p}keepOne`)}
      note={t(`${p}max`, { max: gl.max_shown })}
      action={{ label: t(`${p}reset`), disabled: gl.mode !== 'chosen' || loading, onClick: () => useDataFigureStore.getState().setGroupKeep(null) }}
      disabled={disabled}
      busy={loading}
      dataAnchor="group-keep"
    />
  )
}
