import { useTranslation } from 'react-i18next'
import { xBasisOf, yNotAdopted } from '@/lib/dataBasis'
import { useDataFigureStore } from '@/store/dataFigureStore'

/**
 * 备选区「依据」行末尾那几句的输入：点名的横轴没被采用（`xNotes`）、点名的多列纵轴只画了一部分（`yNote`）、
 * 横轴凭什么定下 / 宽表只画了前几列（`roleNotes`）、分组水平太多时用了子集或被拒（`groupLevels`）。
 * 数据页（`DataDraft`）与助手对话里的备选卡片（`ChatCandidates`）都从这里拿，两处说的话一致——
 * 少了它，对话里能不看这几句就建出一张和所点的列不一样的图（Codex #2696）。
 */
export function useStageNotes() {
  const { t } = useTranslation('ai')
  const xNotes = useDataFigureStore((s) => s.xNotes)
  const askedY = useDataFigureStore((s) => s.answers.y)
  const roles = useDataFigureStore((s) => s.roles)
  const answers = useDataFigureStore((s) => s.answers)
  const autoPicks = useDataFigureStore((s) => s.autoPicks)
  const groupLevels = useDataFigureStore((s) => s.groupLevels)
  // 只拼后端给的码与数，不另作判断
  const xb = xBasisOf(roles, answers, autoPicks)
  // 「读懂数据」自动套用的数据排布（ADR 0178 修订 2026-12-13）：此刻生效的排布就是自动套用写进去的那一种才说；用户自己在下拉里选的不说
  const wideAuto = roles?.wide && autoPicks.wide === roles.wide && answers.wide === roles.wide ? roles.wide : null
  const roleNotes = [
    wideAuto ? t(`dataFigureV2.basis.wideAuto.${wideAuto}`) : null,
    roles?.replicates ? t('dataFigureV2.basis.replicates') : null,
    xb ? t(xb.key, { column: xb.column }) : null,
    roles?.yDefault && !('y' in answers) ? t('dataFigureV2.basis.yDefault', { count: roles.yDefault.total, shown: roles.yDefault.shown }) : null,
  ].filter((x): x is string => x != null)
  // 数值列只画了前几列：是「有东西没画上」的提示，依据收起时也要常显（Codex #3025 P1）
  const yDefaultShown = !!(roles?.yDefault && !('y' in answers))
  const split = answers.replicates === 'off'
  return { wideAuto, replicates: split ? ('split' as const) : roles?.replicates ? ('merged' as const) : null, xScale: roles?.xScale ?? null, yScale: roles?.yScale ?? null, yScaleNote: roles?.yScaleNote ?? null, xNotes, yNote: yNotAdopted(askedY, roles?.yAll ?? null), roleNotes, yDefaultShown, groupLevels }
}
