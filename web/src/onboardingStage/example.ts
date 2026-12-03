/**
 * 助手站的示例建议（ADR 0229 §3a）：请后端对示例副本出一份写死的示例方案（`createOnboardingExample`，不经模型），
 * 轮询到落定，再按改图助手自己的方案卡入列（与改图助手出的待办卡同一种卡、同一套应用 / 撤销）。
 *
 * 入列沿用 Agent 建议卡的入口 `addAgentEntry`（同一份方案只入一次、换过文档的旧卡换成新的），但**不带 `agent`**：
 * 这不是插件里的 Agent 出的，卡上不出「来自插件」。
 */
import { createOnboardingExample, getChangePlan, type ChangePlan } from '@/lib/api'
import { initialUnchecked } from '@/lib/changePlanApply'
import { apiUrlFor, currentProjectId } from '@/lib/session'
import type { PanelObject } from '@/types/document'
import { newRequestId } from '@/store/aiStore'
import { STAGE_EXAMPLE_IDS, type StageExampleId, type StageLocale } from './protocol'
import { sourceOf, useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { useDocumentStore } from '@/store/documentStore'
import { requestRender } from '@/store/renderScheduler'

export interface StageExample {
  plan: ChangePlan
  /** 出的是哪一条示例（后端 202 响应里 `examples` 按方案标题对回的 id；对不上 = null） */
  example: StageExampleId | null
  /** 出方案那一刻的图（项目、子图、语言、修改列表）：入列时图已改过就不入 */
  key: string
  /** 出方案时用的语言 */
  locale: StageLocale
}

/** 示例副本里那张图（舞台只有一张） */
export function stagePanel(): PanelObject | null {
  return useDocumentStore.getState().doc.objects.find((o): o is PanelObject => o.type === 'panel') ?? null
}

/**
 * 示例方案是按这张图此刻的样子、按舞台此刻的语言出的：项目、子图、修改列表或语言变了，备好的那份就对不上了
 * （途中换语言：备好的那份卡上是旧语言的标题，重请一份）
 */
export function exampleKey(locale: StageLocale): string | null {
  const panel = stagePanel()
  const pj = currentProjectId()
  return panel && pj ? `${pj}|${panel.id}|${locale}|${JSON.stringify(panel.overrides ?? [])}` : null
}

/** 按方案第一条待办的标题（后端写进方案的同一份原文）对回示例 id；对不上、不是已知的 id = null */
export function exampleIdOf(examples: readonly { id: string; label: string }[] | undefined, label: string | null): StageExampleId | null {
  if (!examples?.length || !label) return null
  const id = examples.find((e) => e.label === label)?.id
  return id != null && (STAGE_EXAMPLE_IDS as readonly string[]).includes(id) ? (id as StageExampleId) : null
}

const sleep = (ms: number) => new Promise<void>((ok) => window.setTimeout(ok, ms))

/**
 * 出一份示例方案并等它落定（最多 `timeoutMs`）。出不来（副本不在、后端失败、超时）一律抛。
 * `locale` = 舞台此刻的语言（外层命令里的 `locale`）：后端按它写方案的标题与理由（内容数据）
 */
export async function createStageExample(locale: StageLocale, timeoutMs = 30_000): Promise<StageExample> {
  const panel = stagePanel()
  const key = exampleKey(locale)
  if (!panel || !key) throw new Error('no stage copy')
  const task = await createOnboardingExample({ id: panel.fileId, patches: panel.overrides ?? [], client_request_id: newRequestId(), locale })
  const end = Date.now() + timeoutMs
  for (;;) {
    const view = await getChangePlan(task.plan_id)
    // 出方案时对热态做过试渲染，后端作废了那一份会话（与改图助手同一处置）：这张图按自己手里的全量修改冷重放一次
    const replay =
      view.state === 'ready' ? (view.plan as { replay_required?: boolean }).replay_required : view.state === 'failed' && (view as { replay_required?: boolean }).replay_required
    if (replay) {
      const p = stagePanel()
      if (p) requestRender(p, true)
    }
    if (view.state === 'ready') {
      if (!view.plan.todos?.length) throw new Error('empty example')
      return { plan: view.plan, example: exampleIdOf(task.examples, view.plan.todos[0]?.label ?? null), key, locale }
    }
    if (view.state === 'failed') throw new Error(view.code)
    if (Date.now() > end) throw new Error('example timeout')
    await sleep(250)
  }
}

/** 把示例方案按改图助手的待办卡入列。→ 入了没有（图已改过 / 副本换了 = 没入） */
export function showStageExample(ex: StageExample): boolean {
  const panel = stagePanel()
  const pj = currentProjectId()
  if (!panel || !pj || exampleKey(ex.locale) !== ex.key) return false
  const ds = useDocumentStore.getState()
  const plan = ex.plan
  const src = (p: string) => apiUrlFor(p, pj)
  const entry: PlanEntry = {
    key: newRequestId(),
    from: 'assistant',
    pj,
    panelId: panel.id,
    fileId: panel.fileId,
    source: sourceOf(panel),
    documentId: ds.documentId,
    loadSeq: ds.loadSeq,
    canvasId: ds.activeCanvasId,
    createdAt: Date.now(),
    status: 'ready',
    planId: plan.id,
    plan,
    versions: [{ planId: plan.id, plan, beforeSrc: src(plan.preview.before), afterSrc: src(plan.preview.after), unchecked: initialUnchecked(plan) }],
    beforeSrc: src(plan.preview.before),
    afterSrc: src(plan.preview.after),
    unchecked: initialUnchecked(plan),
    drafts: {},
    request: {},
    comments: [],
    commentCount: 0,
  }
  return useChangePlanStore.getState().addAgentEntry(entry)
}
