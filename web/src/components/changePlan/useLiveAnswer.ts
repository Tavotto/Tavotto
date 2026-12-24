import { useEffect, useMemo, useState } from 'react'
import { refreshAnswerFacts, type ChangePlanAnswer, type ChangePlanAnswerCheckRows } from '@/lib/api'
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

/** `figure` 图改过 · `figureData` 图改过、数据已重算 · `figureChecks` 图改过、清单里只有一部分行重新核过，其余行图标变灰
 *  · `standard` 换了出版规范 · `standardData` 换了出版规范、数据已重算 */
export type AnswerChanged = 'figure' | 'figureData' | 'figureChecks' | 'standard' | 'standardData'

const REFRESH_DELAY_MS = 300

type Checks = Extract<ChangePlanAnswer['main'], { kind: 'checks' }>
/** `stale` = 这一行没能重新核，说的仍是修改前的图 */
export type LiveCheck = Checks['items'][number] & { stale?: boolean }

/** 重新量过的结果并进清单：判定翻了面，原来那句提示（「提到 8 pt」「已是单栏宽」）就不再成立，拿掉 */
function mergeChecks(items: Checks['items'], rows: ChangePlanAnswerCheckRows['rows']): LiveCheck[] {
  return items.map((it, i) => {
    const now = rows[i]
    if (!now) return { ...it, stale: true }
    if (now.value === undefined) return it
    const was = it.status === undefined ? undefined : it.status === 'ok'
    const status = now.ok === undefined ? undefined : now.ok ? 'ok' : it.status && it.status !== 'ok' ? it.status : 'fail'
    return { ...it, value: now.value, status, hint: now.ok !== undefined && now.ok === was ? it.hint : undefined }
  })
}

/** 清单里程序认领的行（`live`）。坏掉的清单（`items` 不是列表）返回空：这里在错误边界外面，不能抛 */
function claimed(answer: ChangePlanAnswer | undefined): Checks['items'] | undefined {
  const items = answer?.main?.kind === 'checks' ? answer.main.items : undefined
  return Array.isArray(items) && items.some((c) => c?.live) ? items : undefined
}

/** 仍跟着图走的检查清单：每张图最近的一份。照着清单接着说「图例改成 8 pt」，后面接了方案卡，清单也要继续打勾 */
export function liveChecklistKeys(entries: readonly PlanEntry[]): Set<string> {
  const last = new Map<string, string>()
  for (const e of entries) if (e.from === 'assistant' && e.status === 'answered' && claimed(e.plan?.answer)) last.set(e.panelId, e.key)
  return new Set(last.values())
}

const judgedByStandard = (c: { live?: unknown }) => !!(c.live as { goal?: { standard?: boolean } } | undefined)?.goal?.standard

export function useLiveAnswer(entry: PlanEntry, answer: ChangePlanAnswer | undefined, live: boolean): { answer: ChangePlanAnswer | undefined; changed?: AnswerChanged } {
  const kind = answer?.main?.kind
  const on = live && !!kind && FIGURE_KINDS.has(kind)
  const panel = usePlanPanel(entry)
  const source = usePlanSource(panel)
  const profile = useDocumentStore((s) => s.doc.profile)
  const specs = useProfileStore((s) => s.specs)
  const checks = claimed(answer)
  const calc = on && (kind === 'vision' || kind === 'fit' || kind === 'relations' || (kind === 'checks' && checks)) ? kind : undefined

  // 回答没有「应用」这一步：按「待确认」问同一个判据，对不上就是图改过
  const figure = on && !!panel && effectiveStatus({ ...entry, status: 'ready' }, panel.overrides, source) === 'stale'
  // 只有印刷尺寸、和按规范判的检查项用到规范；`profile` / `specs` 只为换规范时重算这一个串
  const standardKey = useMemo(() => (calc === 'fit' || (calc === 'checks' && checks?.some(judgedByStandard)) ? standardKeyOf(currentStandard(entry.panelId)) : undefined), [calc, checks, entry.panelId, profile, specs]) // eslint-disable-line react-hooks/exhaustive-deps
  const standard = standardKey !== undefined && entry.standardKey !== undefined && standardKey !== entry.standardKey
  const manifest = useRenderStore((s) => (calc && (figure || standard) && panel ? (exactPanelRender(s, panel)?.manifest ?? null) : null))

  const [fresh, setFresh] = useState<{ manifest: unknown; standardKey?: string; data: object } | null>(null)
  useEffect(() => {
    if (!calc || !manifest) return
    const guard = captureProjectEpoch()
    let gone = false
    // 拖动 / 连续输入时每一步都会来一版新的元素表：停下来再算
    const timer = setTimeout(() => {
      refreshAnswerFacts({ kind: calc, elements: manifest.elements, ...(calc === 'relations' && manifest.relations ? { relations: manifest.relations } : {}), ...(calc === 'fit' || calc === 'checks' ? { standard: currentStandard(entry.panelId) } : {}), ...(calc === 'checks' ? { rows: (checks ?? []).map(({ live, value, status }) => ({ live, value, status })) } : {}) })
        .then((data) => {
          if (!gone && guard.still() && data) setFresh({ manifest, standardKey, data })
        })
        .catch(() => undefined) // 算不成就留着原来的数据，提示照「回答基于修改前的图」说
    }, REFRESH_DELAY_MS)
    return () => {
      gone = true
      clearTimeout(timer)
    }
  }, [calc, manifest, standardKey, entry.panelId, checks])

  if (!answer || (!figure && !standard)) return { answer }
  // 新一版还在算时先留着上一次算出来的（不跳回最初的数据），但只有为此刻这一版算的才说「已更新」。
  // 留着的前提：按此刻这套规范算的（别的规范的数不能顶着「原规范」出现）；图撤回原样后，改图时算的那份也不再用
  const kept = fresh && fresh.standardKey === standardKey && (figure || fresh.manifest === manifest) ? fresh : null
  // 数据整份换掉（只留种类与问的是哪一栏）：叠在旧数据上，这次没有的键会留着旧值
  const main = answer.main
  const shown = kept ? { ...answer, main: { kind: main?.kind, ...(main?.kind === 'fit' ? { target: main.target } : {}), ...kept.data } as ChangePlanAnswer['main'] } : answer
  const current = !!kept && !!manifest && kept.manifest === manifest
  if (kept && main?.kind === 'checks') {
    const items = mergeChecks(main.items, (kept.data as ChangePlanAnswerCheckRows).rows)
    const partial = items.some((c) => c.stale)
    // 只换了规范、又有核不了的行：整份照旧，说明它按的是原规范
    if (!figure && (partial || !current)) return { answer, changed: 'standard' }
    return { answer: { ...answer, main: { ...main, items } }, changed: !figure ? 'standardData' : !current ? 'figure' : partial ? 'figureChecks' : 'figureData' }
  }
  if (current) return { answer: shown, changed: figure ? 'figureData' : 'standardData' }
  // 算不出来（新规范没给栏宽、请求失败、这一版还没画好）照样注明，不能看起来像没变过
  return { answer: shown, changed: figure ? 'figure' : 'standard' }
}
