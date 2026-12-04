/**
 * 教程步骤的**稳定 id 与顺序**——整个 onboarding 里唯一的一份。
 *
 * 单独成文件、不 import 任何 store：`store/onboardingStore` 要按它做 back /
 * 迁移（过滤掉已经不存在的步骤），教程界面要按它排步骤，两边都 import 这里，
 * 谁都不 import 谁。
 *
 * **id 是持久化格式的一部分**：改名 = 老用户本机记的「完成到第几步」全部
 * 失效（迁移会把认不出的 id 过滤掉，回到第一个未完成的步骤）。要改步骤内容
 * 就升 `ONBOARDING_FLOW_VERSION`，不要换 id。
 *
 * 2026-10-19（flow v3，ADR 0136）：八步的工作台 coachmark 教程换成三步的原生演示教程
 * （`demo_import` / `demo_move_legend` / `demo_change_title`）。
 *
 * 2026-12（flow v5，ADR 0229）：换成故事线新手引导，步骤 id = 引导的**站名**（`components/onboarding/story/storyModel` 的
 * `Station`）：数据路 data → figure → refine → assistant → export，脚本路 script → open → refine → assistant → export，
 * 两条路共用后三站；`done` = 走到收尾页。两条路是二选一，这张表是闭集、不是一条线性顺序。
 * v3 的 demo_* 不复用：迁移把它们滤掉（flow v5 的迁移本就把所有旧状态回到新手态）；遥测代理把它们登记为只收不发的旧值。
 * **遥测的 `tutorial_step_completed.step_id` 与这张表逐字同源**（`engine/telemetry.py`、代理契约，`tests/test_telemetry_integrations.py` 看护）。
 */
export const STEP_IDS = ['data', 'script', 'figure', 'open', 'refine', 'assistant', 'export', 'done'] as const

export type StepId = (typeof STEP_IDS)[number]

export const isStepId = (v: unknown): v is StepId =>
  typeof v === 'string' && (STEP_IDS as readonly string[]).includes(v)

/**
 * 两条路各自的站序（ADR 0229）：与 `components/onboarding/story/storyModel` 的 `routeFor('data' | 'script')` 逐站同源，
 * 末尾加收尾 `done`（看护 `storyModel.test.ts`）。两条路**互斥**：一轮里走的是其中一条；返回第一屏换了来源的，
 * 先前那条路走过的站仍然算走过（历史里两条路的独占站可以并存）。
 */
export const STEP_ROUTES: Readonly<Record<'data' | 'script', readonly StepId[]>> = {
  data: ['data', 'figure', 'refine', 'assistant', 'export', 'done'],
  script: ['script', 'open', 'refine', 'assistant', 'export', 'done'],
}

/** 可以不做就往后走的站（精修站「跳过这一步」不记完成）：它后面那一站只要求它前面那一站走过 */
const SKIPPABLE: ReadonlySet<StepId> = new Set<StepId>(['refine'])

/**
 * 在已走过 `passed` 的前提下，`id` 这一站能不能算走过：某条路上它的前一站走过（前一站可跳过时，再前一站走过也行）；
 * 路头（data / script）总是可以。**完成历史只会按这个次序长出来**——不满足的只能来自手改 / 半截写入。
 */
export function stepReachable(id: StepId, passed: ReadonlySet<string>): boolean {
  for (const route of Object.values(STEP_ROUTES)) {
    const i = route.indexOf(id)
    if (i < 0) continue
    if (i === 0) return true
    const prev = route[i - 1]!
    if (passed.has(prev)) return true
    if (SKIPPABLE.has(prev) && i >= 2 && passed.has(route[i - 2]!)) return true
  }
  return false
}

/**
 * 按记录先后归一一份完成历史：闭集外的、重复的、前一站还没走过就记上的（乱序 / 跳着记 / 只有另一条路才到得了的站）
 * 逐条丢掉；能保住的照记录顺序原样保住。两条路任一条的合法前缀（含精修站跳过的空位）都原样通过。
 */
export function normalizeHistory(recorded: readonly unknown[]): StepId[] {
  const kept: StepId[] = []
  const passed = new Set<string>()
  for (const id of recorded) {
    if (!isStepId(id) || passed.has(id) || !stepReachable(id, passed)) continue
    kept.push(id)
    passed.add(id)
  }
  return kept
}

/** 一条路上第一个没走过的站在路上的位置（可跳过的站：它后面那一站走过了就不算缺） */
function frontier(route: readonly StepId[], done: ReadonlySet<string>): number {
  for (let i = 0; i < route.length; i++) {
    const id = route[i]!
    if (done.has(id)) continue
    if (SKIPPABLE.has(id) && i + 1 < route.length && done.has(route[i + 1]!)) continue
    return i
  }
  return route.length
}

/** 这份历史在哪条路上：走得更远的那条；一样远（含什么都没走）按数据路（`start()` 的第一站） */
export function routeOf(done: ReadonlySet<string>): readonly StepId[] {
  return frontier(STEP_ROUTES.script, done) > frontier(STEP_ROUTES.data, done) ? STEP_ROUTES.script : STEP_ROUTES.data
}

/** 某一站所在的路：独占站就是它那条；共用站按历史 */
function routeFor(id: StepId, done: ReadonlySet<string>): readonly StepId[] {
  const inData = STEP_ROUTES.data.includes(id)
  const inScript = STEP_ROUTES.script.includes(id)
  if (inData && !inScript) return STEP_ROUTES.data
  if (inScript && !inData) return STEP_ROUTES.script
  return routeOf(done)
}

/** 历史所在那条路上第一个没走过的站；全走过了就回 `done` */
export function firstIncomplete(done: ReadonlySet<string>): StepId {
  const route = routeOf(done)
  return route[Math.min(frontier(route, done), route.length - 1)]!
}

/** 真正要用户做事的步骤：去掉完成页（闭集，不是一条线性顺序） */
export const REAL_STEP_IDS: readonly StepId[] = STEP_IDS.filter((id) => id !== 'done')

/** 同一条路上的下一站；已是最后一个就 null */
export const nextStepId = (id: StepId, done: ReadonlySet<string> = new Set()): StepId | null => {
  const route = routeFor(id, done)
  const i = route.indexOf(id)
  return i >= 0 && i + 1 < route.length ? route[i + 1]! : null
}

/** 同一条路上的上一站；已是路头就 null */
export const prevStepId = (id: StepId, done: ReadonlySet<string> = new Set()): StepId | null => {
  const route = routeFor(id, done)
  const i = route.indexOf(id)
  return i > 0 ? route[i - 1]! : null
}
