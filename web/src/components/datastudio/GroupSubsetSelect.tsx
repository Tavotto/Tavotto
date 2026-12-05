import { useTranslation } from 'react-i18next'
import { MultiSelect } from '@/components/ui/MultiSelect'
import { peakNumber } from '@/lib/dataFigure'
import { effectiveGroupOf, useDataFigureStore } from '@/store/dataFigureStore'

/**
 * 右栏「显示」那一行的控件：分组列的水平很多、按子集画时，选画哪几个（`group_levels`，ADR 0178 修订 2026-12-03）。
 * 事实都在后端响应里（水平清单与顺序、峰值、能不能选、上限、当前画的是哪几个、是缺省还是用户选的），这里只翻译成多选列表；
 * 关闭浮层时选择有变化才带 `answers.group_keep` 重新出候选（`setGroupKeep`），「恢复默认」去掉它。
 * 没有子集（没有 `group_levels` / 被拒 / 分组列已不是它说的那一列）= 不渲染，调用方连同那一行一起不画。
 */
export function groupSubsetOf(state: Pick<ReturnType<typeof useDataFigureStore.getState>, 'groupLevels' | 'answers' | 'roles'>) {
  const gl = state.groupLevels
  // 横向排序点图（`rank`）：被选的名字属于类别横轴，不属于分组列——不看分组列是哪一列
  return gl && gl.status === 'subset' && (gl.rank || effectiveGroupOf(state.answers, state.roles) === gl.column) ? gl : null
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
  // 缺省选中：后端的缺省顺序（峰值降序）里「有峰值且名字合格」的前几个（与后端 `level_stats` / `default_group_keep` 同口径：分组子集是 max_shown 个，
  // 横向排序点图是后端给的 `default_shown`；用户改选后后端不再给缺省清单）
  const defaults = gl.levels.filter((l) => l.selectable && l.peak != null).slice(0, gl.default_shown ?? gl.max_shown).map((l) => l.name)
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
          // 行右侧只写数字（列头写「峰值」；横向排序点图每个名字只有一个值，写「数值」）；没有有限值的留空
          hint: peak ?? undefined,
          title: l.selectable ? l.name : t(`${p}tooLong`),
          disabled: !l.selectable,
          searchText: l.name,
        }
      })}
      defaultValues={defaults}
      isDefault={gl.mode !== 'chosen'}
      hintHeader={gl.levels.some((l) => peakNumber(l.peak, i18n.language) != null) ? t(gl.rank ? `${p}value` : `${p}peak`) : undefined}
      onCommit={(names) => useDataFigureStore.getState().setGroupKeep(names)}
      triggerLabel={(count) => t(`${p}selected`, { shown: loading && Array.isArray(asked) ? keep.length : count, total: gl.total })}
      title={keep.join(t('dataFigureV2.basis.listJoin'))}
      ariaLabel={t(`${p}label`)}
      searchLabel={t(`${p}filter`)}
      emptyLabel={t(`${p}noMatch`)}
      // 排序要有可比的两个：横向排序点图至少保留 2 个（没有现成的「至少 2 个」文案，置灰项不带说明）；分组子集仍是至少 1 个、说明「至少保留 1 个」
      min={gl.rank ? 2 : 1}
      minTitle={t(gl.rank ? `${p}keepTwo` : `${p}keepOne`)}
      note={t(`${p}max`, { max: gl.max_shown })}
      resetLabel={t(`${p}reset`)}
      disabled={disabled}
      busy={loading}
      dataAnchor="group-keep"
    />
  )
}
