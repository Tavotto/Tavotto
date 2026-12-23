import { useEffect, useMemo, useState } from 'react'
import { refreshAnswerFacts, type ChangePlanAnswer } from '@/lib/api'
import { currentStandard, standardKeyOf } from '@/lib/changePlanStandard'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import type { PlanEntry } from '@/store/changePlanStore'
import { useDocumentStore } from '@/store/documentStore'
import { useProfileStore } from '@/store/profileStore'
import { exactPanelRender, useRenderStore } from '@/store/renderStore'
import { effectiveStatus } from './changePlanModel'
import { usePlanPanel, usePlanSource } from './usePlanFigure'

/**
 * 回答卡跟着图走（ADR 0245「回答跟着图走」）。
 *
 * 「图改过没有」与方案卡是**同一把尺**（`effectiveStatus`：此刻的 override 与 `base_patches`、图源身份），不另立一套；撤销回原样 = 没改过。
 * 改过之后：色觉 / 印刷尺寸 / 对应关系的数据由后端 `answerfacts` 按画布上**此刻那一版自己的**元素表重算（`exactPanelRender`；还没画好就先不算，
 * 绝不拿显示退路那份）；模型写的结论改不了，由界面注明它说的是改之前的图。不问模型、不碰 worker。
 */

/** 说的是「这张图此刻怎样」的主体：图一改就可能不对。期刊对照、概念解释、配色候选、表单与图此刻的状态无关 */
const FIGURE_KINDS = new Set(['checks', 'options', 'tune', 'vision', 'fit', 'steps', 'relations'])

/** `figure` 图改过 · `figureData` 图改过、数据已重算 · `standard` 换了出版规范 · `standardData` 换了出版规范、数据已重算 */
export type AnswerChanged = 'figure' | 'figureData' | 'standard' | 'standardData'

const REFRESH_DELAY_MS = 300

export function useLiveAnswer(entry: PlanEntry, answer: ChangePlanAnswer | undefined, live: boolean): { answer: ChangePlanAnswer | undefined; changed?: AnswerChanged } {
  const kind = answer?.main?.kind
  const on = live && !!kind && FIGURE_KINDS.has(kind)
  const panel = usePlanPanel(entry)
  const source = usePlanSource(panel)
  const profile = useDocumentStore((s) => s.doc.profile)
  const specs = useProfileStore((s) => s.specs)
  const calc = on && (kind === 'vision' || kind === 'fit' || kind === 'relations') ? kind : undefined

  // 回答没有「应用」这一步：按「待确认」问同一个判据，对不上就是图改过
  const figure = on && !!panel && effectiveStatus({ ...entry, status: 'ready' }, panel.overrides, source) === 'stale'
  // 只有印刷尺寸用到规范；`profile` / `specs` 只为换规范时重算这一个串
  const standardKey = useMemo(() => (calc === 'fit' ? standardKeyOf(currentStandard(entry.panelId)) : undefined), [calc, entry.panelId, profile, specs]) // eslint-disable-line react-hooks/exhaustive-deps
  const standard = standardKey !== undefined && entry.standardKey !== undefined && standardKey !== entry.standardKey
  const manifest = useRenderStore((s) => (calc && (figure || standard) && panel ? (exactPanelRender(s, panel)?.manifest ?? null) : null))

  const [fresh, setFresh] = useState<{ manifest: unknown; standardKey?: string; data: object } | null>(null)
  useEffect(() => {
    if (!calc || !manifest) return
    const guard = captureProjectEpoch()
    let gone = false
    // 拖动 / 连续输入时每一步都会来一版新的元素表：停下来再算
    const timer = setTimeout(() => {
      refreshAnswerFacts({ kind: calc, elements: manifest.elements, ...(calc === 'relations' && manifest.relations ? { relations: manifest.relations } : {}), ...(calc === 'fit' ? { standard: currentStandard(entry.panelId) } : {}) })
        .then((data) => {
          if (!gone && guard.still() && data) setFresh({ manifest, standardKey, data })
        })
        .catch(() => undefined) // 算不成就留着原来的数据，提示照「回答基于修改前的图」说
    }, REFRESH_DELAY_MS)
    return () => {
      gone = true
      clearTimeout(timer)
    }
  }, [calc, manifest, standardKey, entry.panelId])

  if (!answer || (!figure && !standard)) return { answer }
  // 新一版还在算时先留着上一次算出来的（不跳回最初的数据），但只有为此刻这一版算的才说「已更新」。
  // 留着的前提：按此刻这套规范算的（别的规范的数不能顶着「原规范」出现）；图撤回原样后，改图时算的那份也不再用
  const kept = fresh && fresh.standardKey === standardKey && (figure || fresh.manifest === manifest) ? fresh : null
  // 数据整份换掉（只留种类与问的是哪一栏）：叠在旧数据上，这次没有的键会留着旧值
  const main = answer.main
  const shown = kept ? { ...answer, main: { kind: main?.kind, ...(main?.kind === 'fit' ? { target: main.target } : {}), ...kept.data } as ChangePlanAnswer['main'] } : answer
  const current = !!kept && !!manifest && kept.manifest === manifest
  if (current) return { answer: shown, changed: figure ? 'figureData' : 'standardData' }
  // 算不出来（新规范没给栏宽、请求失败、这一版还没画好）照样注明，不能看起来像没变过
  return { answer: shown, changed: figure ? 'figure' : 'standard' }
}
