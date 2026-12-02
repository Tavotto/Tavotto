/**
 * 故事线左栏与取景的纯逻辑（`storyModel.ts`）。判据的主语：给定一屏的状态，`screenOf` 选出的标题 / 选项 / 主按钮 / 退路，
 * 与 `stageShapeOf` 选出的舞台时刻 / 指示 / 镜头——不渲染、不读 DOM。
 *
 * 看护几件在原型里靠浏览器脚本看的事：每一屏每个阶段左栏的块与主按钮稳定（阶段之间标题不来回换、主按钮不换成别的）、
 * 窄窗换用不提右侧的说法、老用户收尾回到原项目、用到的文案键中英两套都在、`onboarding.story` 下没有没人用的键。
 */
import { readFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import en from '@/i18n/locales/en-US/dialogs.json'
import zh from '@/i18n/locales/zh-CN/dialogs.json'
import type { UiMessage } from '@/i18n/message'
import { STAGE_CANDIDATES } from '@/onboardingStage/candidates'
import { MOMENTS, STAGE_TEMPLATES, type StageProgress } from '@/onboardingStage/protocol'
import { STAGE_CAMERAS } from './stageCamera'
import {
  ASSISTANT_TASKS,
  assistantTasksOf,
  DEMO_TASK,
  livePhaseOf,
  lostOf,
  notePhaseOf,
  routeFor,
  screenOf,
  stageShapeOf,
  stationOf,
  stepAfter,
  stepBefore,
  stepsFor,
  LEFT_FITS,
  leftFitOf,
  leftFits,
  taskLayoutOf,
  todoText,
  templateFor,
  typedText,
  type LivePhase,
  type NotePhase,
  type Screen,
  type Source,
  type StoryState,
  initialSourceOf,
} from './storyModel'

const HERE = dirname(fileURLToPath(import.meta.url))

const BASE: StoryState = {
  step: 'start',
  source: null,
  dataFigure: true,
  narrow: false,
  pressing: null,
  preview: null,
  liveOn: false,
  livePhase: 'pick',
  lost: null,
  ylabel: null,
  notePhase: 'tool',
  typed: null,
  label: null,
  selecting: false,
  demoPhase: 'idle',
  exportAt: 'button',
  exported: false,
  exportPhase: 'ready',
  liveLater: false,
  returnTo: null,
  connected: false,
}
const st = (over: Partial<StoryState>): StoryState => ({ ...BASE, ...over })

const PROGRESS: StageProgress = {
  type: 'tavotto-stage-progress',
  tool: 'select',
  texts: [],
  live: 'ready',
  render: { status: 'ready', error: false, rev: 1 },
  selected: [],
  issues: [{ rule: 'axis-label-format', gid: 'axes_0.ylabel' }],
  ylabel: null,
  legendMoved: false,
  suggest: 'idle',
  todo: null,
  short: null,
  applied: false,
  exported: false,
  demo: 'idle',
  elementEdit: true,
  checked: true,
}
const prog = (over: Partial<StageProgress>): StageProgress => ({ ...PROGRESS, ...over })

/** 每一屏可能落到的状态：两条路 × 宽 / 窄 × 每屏的各个阶段 */
function* allStates(): Generator<StoryState> {
  const phases: LivePhase[] = ['pick', 'type', 'render', 'still', 'done']
  const notes: NotePhase[] = ['tool', 'place', 'type', 'done']
  for (const source of [null, 'data', 'script'] as (Source | null)[]) {
    for (const narrow of [false, true]) {
      for (const returnTo of [null, '示例']) {
        const s = { source, narrow, returnTo, preview: source === 'data' ? 'line_band' : null }
        yield st({ ...s, step: 'start' })
        if (!source) continue
        for (const step of stepsFor(source)) {
          if (step === 'refine') {
            for (const livePhase of phases) for (const lost of [null, 'tool', 'exited'] as const) yield st({ ...s, step, liveOn: true, livePhase, lost, ylabel: 'Conversion (–)' })
            for (const notePhase of notes) yield st({ ...s, step, notePhase, typed: notePhase === 'done' ? 'n = 3' : null })
            for (const label of [null, 0, 1]) for (const selecting of [false, true]) yield st({ ...s, step, label, selecting })
          } else if (step === 'assistant') {
            for (const connected of [false, true])
              for (const demoPhase of ['idle', 'typing', 'thinking', 'card', 'applying', 'done'] as const) yield st({ ...s, step, demoPhase, connected })
          } else if (step === 'export') {
            yield st({ ...s, step, exportAt: 'button' })
            yield st({ ...s, step, exportAt: 'dialog' })
            for (const exportPhase of ['running', 'done'] as const) for (const liveLater of [false, true]) yield st({ ...s, step, exportAt: 'dialog', exported: true, exportPhase, liveLater })
          } else {
            for (const pressing of [null, step]) yield st({ ...s, step, pressing })
          }
        }
      }
    }
  }
}

const messages = (sc: Screen): UiMessage[] => [sc.lead, sc.rest, sc.primary.label].filter((m): m is UiMessage => m != null)
const keyOf = (m: UiMessage | null) => m?.key ?? null

function lookup(res: unknown, key: string): unknown {
  return key.split('.').reduce<unknown>((o, k) => (o && typeof o === 'object' ? (o as Record<string, unknown>)[k] : undefined), res)
}

describe('站与屏的状态机', () => {
  it('两条路的站与屏一一对应，往前 / 往回都停在两端', () => {
    expect(routeFor('data')).toEqual(['data', 'figure', 'refine', 'assistant', 'export'])
    expect(routeFor('script')).toEqual(['script', 'open', 'refine', 'assistant', 'export'])
    for (const source of ['data', 'script'] as const) {
      const steps = stepsFor(source)
      expect(steps[0]).toBe('start')
      expect(steps.at(-1)).toBe('finish')
      expect(stepBefore('start', source)).toBe('start')
      expect(stepAfter('finish', source)).toBe('finish')
      for (const s of steps) {
        expect(routeFor(source)).toContain(stationOf(s, source))
        if (s !== 'finish') expect(steps.indexOf(stepAfter(s, source))).toBe(steps.indexOf(s) + 1)
      }
    }
  })
  it('画法 → 随包模板只认闭集；脚本路恒为 script；每张备选都有对应模板（不会因为模板名不认被舞台整条丢弃）', () => {
    for (const c of STAGE_CANDIDATES) expect(STAGE_TEMPLATES).toContain(templateFor(c.title_code, 'data'))
    expect(templateFor('violin_points', 'data')).toBeNull()
    expect(templateFor('script', 'data')).toBeNull()
    expect(templateFor(null, 'data')).toBeNull()
    expect(templateFor(null, 'script')).toBe('script')
  })
})

describe('精修站的进展判读', () => {
  it('数据路：没点中 → 点中 → 改了重画 → 检查还没对新图跑完仍算重画 → 做完（中间不出现「检查仍提示」）', () => {
    const seq = [
      prog({}),
      prog({ selected: ['axes_0.ylabel'] }),
      prog({ selected: ['axes_0.ylabel'], ylabel: 'Conversion (–)', render: { status: 'rendering', error: false, rev: 1 } }),
      // 画好了，但检查还排着：issues 仍是上一张图的结论
      prog({ selected: ['axes_0.ylabel'], ylabel: 'Conversion (–)', render: { status: 'ready', error: false, rev: 2 }, checked: false }),
      prog({ selected: ['axes_0.ylabel'], ylabel: 'Conversion (–)', render: { status: 'ready', error: false, rev: 2 }, checked: true, issues: [] }),
    ]
    expect(seq.map((p) => livePhaseOf(p, false))).toEqual(['pick', 'type', 'render', 'render', 'done'])
  })
  it('改了但检查仍报 → still；脚本路按图例判', () => {
    expect(livePhaseOf(prog({ ylabel: 'Conversion' }), false)).toBe('still')
    expect(livePhaseOf(prog({ legendMoved: true, issues: [{ rule: 'legend-over-data', gid: null }] }), true)).toBe('still')
    expect(livePhaseOf(prog({ legendMoved: true, issues: [] }), true)).toBe('done')
    expect(livePhaseOf(prog({ legendMoved: true, issues: [{ rule: 'unapplied-override', gid: null }] }), true)).toBe('render')
    expect(livePhaseOf(null, true)).toBe('pick')
  })
  it('丢了（换了工具 / 退出图内编辑）只在可操作的阶段、引擎就绪、宽窗时才说', () => {
    expect(lostOf(prog({ tool: 'text' }), 'pick', false)).toBe('tool')
    expect(lostOf(prog({ elementEdit: false }), 'still', false)).toBe('exited')
    expect(lostOf(prog({ tool: 'text' }), 'render', false)).toBeNull()
    expect(lostOf(prog({ tool: 'text' }), 'pick', true)).toBeNull()
    expect(lostOf(prog({ tool: 'text', live: 'opening' }), 'pick', false)).toBeNull()
  })
  it('离线退路：选「T」→ 放下 → 输入 → 改过才算做完', () => {
    const first: Record<string, string> = {}
    expect(typedText([], first)).toBeNull()
    expect(typedText([{ id: 'a', text: '文字' }], first)).toBeNull()
    expect(typedText([{ id: 'a', text: ' n = 3 ' }], first)).toBe('n = 3')
    expect(notePhaseOf(null, 0, 'select')).toBe('tool')
    expect(notePhaseOf(null, 0, 'text')).toBe('place')
    expect(notePhaseOf(null, 1, 'select')).toBe('type')
    expect(notePhaseOf('n = 3', 1, 'select')).toBe('done')
  })
})

describe('左栏每一屏', () => {
  it('用到的文案键中英两套都在', () => {
    const seen = new Set<string>()
    for (const s of allStates()) for (const m of messages(screenOf(s))) seen.add(m.key)
    expect(seen.size).toBeGreaterThan(30)
    for (const key of seen) {
      expect(typeof lookup(zh, key), `zh-CN ${key}`).toBe('string')
      expect(typeof lookup(en, key), `en-US ${key}`).toBe('string')
    }
  })

  it('同一屏里各阶段：主按钮的动作与文字不变（只有可按 / 不可按会变），标题主句至多从「进行中」翻成「做完」一次', () => {
    const groups = new Map<string, Screen[]>()
    for (const s of allStates()) {
      // 导出站按下「导出」前后本来就是两颗按钮（导出 → 继续），按「是否已导出」分组；精修站按接不接引擎、哪条路分组；
      // 助手站按「连没连 AI」分组（没连是「稍后」、连上是「继续」——连上那一刻换按钮是本意）
      const g = [
        s.source,
        s.narrow,
        s.returnTo,
        s.step,
        s.liveOn,
        s.step === 'export' ? s.exported : '',
        s.step === 'refine' && !s.liveOn ? s.source : '',
        s.step === 'assistant' ? s.connected : '',
      ].join('|')
      groups.set(g, [...(groups.get(g) ?? []), screenOf(s)])
    }
    for (const [g, screens] of groups) {
      expect(new Set(screens.map((x) => `${x.primary.action}|${x.primary.label.key}|${JSON.stringify(x.primary.label.values ?? {})}`)).size, g).toBe(1)
      expect(new Set(screens.map((x) => x.options)).size, g).toBe(1)
      expect(new Set(screens.map((x) => x.back)).size, g).toBe(1)
      expect(new Set(screens.map((x) => x.lead.key)).size, g).toBeLessThanOrEqual(2)
    }
  })

  it('精修站沿着真实的进展走一遍：标题主句不来回换', () => {
    for (const source of ['data', 'script'] as const) {
      const order: LivePhase[] = source === 'data' ? ['pick', 'type', 'render', 'still', 'render', 'done'] : ['pick', 'render', 'still', 'render', 'done']
      const leads = order.map((livePhase) => screenOf(st({ source, step: 'refine', liveOn: true, livePhase, ylabel: 'x' })).lead.key)
      const changes = leads.filter((k, i) => i > 0 && k !== leads[i - 1]).length
      expect(changes, source).toBe(1)
      expect(leads.at(-1)).toMatch(/DoneLead$/)
    }
  })

  it('精修站：宽窗没做完时主按钮不可按，窄窗下可按（右侧不可见，不要求动手）', () => {
    for (const liveOn of [true, false]) {
      expect(screenOf(st({ source: 'data', step: 'refine', liveOn })).primary.disabled).toBe(true)
      expect(screenOf(st({ source: 'data', step: 'refine', liveOn, narrow: true })).primary.disabled).toBe(false)
    }
    expect(screenOf(st({ source: 'data', step: 'refine', liveOn: true, livePhase: 'done' })).primary.disabled).toBe(false)
    // 退路只在检查仍报或丢了时给
    expect(screenOf(st({ source: 'data', step: 'refine', liveOn: true, livePhase: 'pick' })).links).toEqual([])
    expect(screenOf(st({ source: 'data', step: 'refine', liveOn: true, livePhase: 'still' })).links).toEqual(['redo', 'skipStep'])
    expect(screenOf(st({ source: 'data', step: 'refine', liveOn: true, livePhase: 'pick', lost: 'tool' })).links).toEqual(['redo', 'skipStep'])
  })
})

describe('窄窗（只留左栏）换用不提右侧的说法', () => {
  const rest = (over: Partial<StoryState>) => keyOf(screenOf(st({ narrow: true, ...over })).rest)
  const wideRest = (over: Partial<StoryState>) => keyOf(screenOf(st(over)).rest)
  it('九处都换了', () => {
    expect(rest({ source: 'data', step: 'assistant' })).toBe('onboarding.story.assistant.restNarrow')
    expect(rest({ source: 'data', step: 'refine', liveOn: true, livePhase: 'pick' })).toBe('onboarding.story.live.dataPickNarrow')
    // dataType 与上一条合并
    expect(rest({ source: 'data', step: 'refine', liveOn: true, livePhase: 'type' })).toBe('onboarding.story.live.dataPickNarrow')
    expect(rest({ source: 'script', step: 'refine', liveOn: true, livePhase: 'pick' })).toBe('onboarding.story.live.scriptMoveNarrow')
    for (const notePhase of ['tool', 'place', 'type'] as const) expect(rest({ source: 'data', step: 'refine', notePhase })).toBe('onboarding.story.note.phaseToolNarrow')
    expect(rest({ source: 'script', step: 'run' })).toBe('onboarding.story.script.restNarrow')
    expect(screenOf(st({ narrow: true, source: 'script', step: 'open' })).lead.key).toBe('onboarding.story.open.leadNarrow')
    expect(keyOf(screenOf(st({ narrow: true, source: 'script', step: 'open' })).rest)).toBe('onboarding.story.open.rest')
    expect(rest({ source: 'data', step: 'export', exportAt: 'button' })).toBe('onboarding.story.export.whereNarrow')
    for (const demoPhase of ['typing', 'done'] as const) expect(screenOf(st({ narrow: true, source: 'data', step: 'assistant', demoPhase })).demoLine).toBeNull()
  })
  it('数据路窄窗下「可直接使用」那一行保留', () => {
    expect(screenOf(st({ narrow: true, source: 'data', step: 'refine', liveOn: true, livePhase: 'pick' })).answer).toBe(true)
  })
  it('宽窗文案不变', () => {
    expect(wideRest({ source: 'data', step: 'assistant' })).toBe('onboarding.story.assistant.rest')
    expect(wideRest({ source: 'data', step: 'refine', liveOn: true, livePhase: 'pick' })).toBe('onboarding.story.live.dataPick')
    expect(wideRest({ source: 'data', step: 'refine', liveOn: true, livePhase: 'type' })).toBe('onboarding.story.live.dataType')
    expect(wideRest({ source: 'script', step: 'refine', liveOn: true, livePhase: 'pick' })).toBe('onboarding.story.live.scriptMove')
    expect(wideRest({ source: 'data', step: 'refine', notePhase: 'place' })).toBe('onboarding.story.note.phasePlace')
    expect(wideRest({ source: 'script', step: 'run' })).toBe('onboarding.story.script.rest')
    expect(screenOf(st({ source: 'script', step: 'open' })).lead.key).toBe('onboarding.story.open.lead')
    expect(wideRest({ source: 'data', step: 'export', exportAt: 'button' })).toBe('onboarding.story.export.where')
    expect(screenOf(st({ source: 'data', step: 'assistant', demoPhase: 'typing' })).demoLine).toBe('playing')
    expect(screenOf(st({ source: 'data', step: 'assistant', demoPhase: 'done' })).demoLine).toBe('replay')
  })
})

describe('收尾', () => {
  it('新用户：做真实的第一步', () => {
    expect(screenOf(st({ source: 'data', step: 'finish' })).primary).toMatchObject({ action: 'finish', label: { key: 'onboarding.story.finish.primaryData' } })
    expect(screenOf(st({ source: 'script', step: 'finish' })).primary).toMatchObject({ action: 'finish', label: { key: 'onboarding.story.finish.primaryScript' } })
  })
  it('老用户：主按钮回到原项目', () => {
    const sc = screenOf(st({ source: 'script', step: 'finish', returnTo: 'Paper 2' }))
    expect(sc.primary).toMatchObject({ action: 'return', label: { key: 'onboarding.story.finish.primaryReturn', values: { name: 'Paper 2' } } })
    expect(sc.rest).toBeNull()
  })
})

describe('助手站：主按钮、四件事、高度档', () => {
  it('没连 AI：主按钮「稍后」且降为文字样式；连上：「继续」、正常样式；两种都往下一站走', () => {
    for (const narrow of [false, true]) {
      expect(screenOf(st({ source: 'data', step: 'assistant', narrow })).primary).toMatchObject({ action: 'next', label: { key: 'onboarding.story.connect.later' }, quiet: true, disabled: false })
      const on = screenOf(st({ source: 'data', step: 'assistant', narrow, connected: true })).primary
      expect(on).toMatchObject({ action: 'next', label: { key: 'onboarding.story.continue' }, disabled: false })
      expect(on.quiet ?? false).toBe(false)
      // 已连接后点「更换」走到某一家的第三层：表单的「连接」是唯一实心按钮，「继续」让位为文字样式（仍可按、仍往下走）
      const form = screenOf(st({ source: 'data', step: 'assistant', narrow, connected: true, connectForm: true })).primary
      expect(form).toMatchObject({ action: 'next', label: { key: 'onboarding.story.continue' }, quiet: true, disabled: false })
      // 没连时「稍后」本来就是文字样式，第三层不改它
      expect(screenOf(st({ source: 'data', step: 'assistant', narrow, connectForm: true })).primary).toMatchObject({ label: { key: 'onboarding.story.connect.later' }, quiet: true })
    }
  })
  it('四件事只在助手站出现（宽窗、窄窗、连没连都在）；示例播放时第四格点亮，播完与窄窗下都不点亮', () => {
    for (const s of allStates()) {
      const sc = screenOf(s)
      if (s.step !== 'assistant') expect(sc.tasks, s.step).toBeNull()
      else {
        expect(sc.tasks).not.toBeNull()
        expect(sc.tasks!.active).toBe(sc.demoLine === 'playing' ? DEMO_TASK : null)
      }
    }
    expect(DEMO_TASK).toBe('edit')
    expect(screenOf(st({ source: 'data', step: 'assistant', demoPhase: 'typing' })).tasks!.active).toBe('edit')
    expect(screenOf(st({ source: 'data', step: 'assistant', demoPhase: 'done' })).tasks!.active).toBeNull()
    expect(screenOf(st({ source: 'data', step: 'assistant', demoPhase: 'typing', narrow: true })).tasks!.active).toBeNull()
  })
  it('四件事的有序表：第一格「分析数据并出图」按能力表开关决定是否列出，其余三格总在、顺序不变', () => {
    expect(ASSISTANT_TASKS.map((x) => x.id)).toEqual(['data', 'env', 'review', 'edit'])
    expect(ASSISTANT_TASKS.filter((x) => x.requires).map((x) => [x.id, x.requires])).toEqual([['data', 'data_figure']])
    expect(assistantTasksOf({ data_figure: false }).map((x) => x.id)).toEqual(['env', 'review', 'edit'])
    expect(assistantTasksOf({ data_figure: true }).map((x) => x.id)).toEqual(['data', 'env', 'review', 'edit'])
  })
  it('排版档的降级顺序：先藏说明、再收成一行（只留简称）、一行放不下时两列，最后才收紧连接区；不按窗口高度写死阈值', () => {
    expect(LEFT_FITS.map((f) => `${f.tier}${f.grid ? '/grid' : ''}${f.dense ? '/dense' : ''}${f.compact ? '/compact' : ''}`)).toEqual([
      'full',
      'full/dense',
      'names/dense',
      'row/dense',
      'row/grid/dense',
      'row/dense/compact',
      'row/grid/dense/compact',
    ])
    const [full, , names, row, rowGrid] = LEFT_FITS
    expect(taskLayoutOf(full!, 4)).toEqual({ cols: 2, hint: true, short: false })
    expect(taskLayoutOf(names!, 4)).toEqual({ cols: 2, hint: false, short: false })
    expect(taskLayoutOf(row!, 4)).toEqual({ cols: 4, hint: false, short: true })
    // 左栏窄到一行放不下：2×2 的纯名称，不折成 3 + 1
    expect(taskLayoutOf(rowGrid!, 4)).toEqual({ cols: 2, hint: false, short: true })
    // 三格（第一格不列）：仍是两列（2 + 1），不排成与下面连接区同构的一列；一行档排成一行
    expect(taskLayoutOf(full!, 3)).toEqual({ cols: 2, hint: true, short: false })
    expect(taskLayoutOf(names!, 3)).toEqual({ cols: 2, hint: false, short: false })
    expect(taskLayoutOf(row!, 3)).toEqual({ cols: 3, hint: false, short: true })
    expect(taskLayoutOf(rowGrid!, 3)).toEqual({ cols: 2, hint: false, short: true })
  })
  it('各块高度与可用高度 → 档：第一档放得下的；都放不下停在最后一档并可滚动；没量到的档先挂上再量', () => {
    const sample = (blocks: number[], room: number, clipped = false) => ({ padding: 20, blocks, room, clipped })
    expect(leftFits(sample([100, 200, 300], 620))).toBe(true)
    expect(leftFits(sample([100, 200, 300], 621))).toBe(true)
    // 留 1px 舍入
    expect(leftFits(sample([100, 200, 300], 619))).toBe(true)
    expect(leftFits(sample([100, 200, 300], 618))).toBe(false)
    // 说明被截 / 名称横向溢出：高度够也不算放得下
    expect(leftFits(sample([100, 200, 300], 900, true))).toBe(false)
    // 最高一档放得下
    expect(leftFitOf([sample([100, 200, 300], 700)])).toEqual({ level: 0, scroll: false, pending: false })
    // 前两档放不下、第三档还没量：挂第三档再量
    expect(leftFitOf([sample([100, 200, 300], 500), sample([100, 190, 300], 500)])).toEqual({ level: 2, scroll: false, pending: true })
    // 第三档放得下（后面的档不用量）
    expect(leftFitOf([sample([100, 200, 300], 500), sample([100, 190, 300], 500), sample([100, 80, 300], 500)])).toEqual({ level: 2, scroll: false, pending: false })
    // 一行档横向放不下（clipped）而两列放得下：用两列
    const rows = [sample([100, 200, 300], 480), sample([100, 190, 300], 480), sample([100, 120, 300], 480), sample([100, 24, 300], 480, true), sample([100, 50, 300], 480)]
    expect(leftFitOf(rows)).toEqual({ level: 4, scroll: false, pending: false })
    // 全都放不下：停在最后一档、可滚动（说明照样完整出现，不裁不藏）
    const none = LEFT_FITS.map(() => sample([100, 200, 300], 300))
    expect(leftFitOf(none)).toEqual({ level: LEFT_FITS.length - 1, scroll: true, pending: false })
    // 量过的档：同样的输入同样的结果（纯函数）
    expect(leftFitOf(rows)).toEqual(leftFitOf([...rows]))
  })
  it('示例待办回显去掉「示例：」/「Example: 」前缀', () => {
    expect(todoText('示例：坐标轴标题改为常规字重')).toBe('坐标轴标题改为常规字重')
    expect(todoText('Example: set axis titles to regular weight')).toBe('set axis titles to regular weight')
    expect(todoText(null)).toBeNull()
  })
})

describe('「从数据到图」关着：只有脚本路', () => {
  const off = (over: Partial<StoryState> = {}) => st({ dataFigure: false, source: initialSourceOf(false), ...over })

  it('来源一开始就是脚本路；开着时还没选', () => {
    expect(initialSourceOf(false)).toBe('script')
    expect(initialSourceOf(true)).toBeNull()
  })

  it('站序与站名线路按脚本路', () => {
    expect(stepsFor(off().source)).toEqual(['start', 'run', 'open', 'refine', 'assistant', 'export', 'finish'])
    expect(routeFor(off().source)[0]).toBe('script')
    expect(stepAfter('start', off().source)).toBe('run')
  })

  it('第一站：一句话 + 一颗可按的主按钮，没有两选一', () => {
    const on = screenOf(st({}))
    expect(on.options).toBe('source')
    expect(on.primary.disabled).toBe(true)
    const sc = screenOf(off())
    expect(sc.options).toBeNull()
    expect(sc.lead.key).toBe('onboarding.story.start.scriptOnlyLead')
    expect(sc.primary).toMatchObject({ disabled: false, action: 'leaveStart' })
  })

  it('四件事：开着四格、关着三格（没有「分析数据并出图」）', () => {
    expect(assistantTasksOf({ data_figure: true }).map((x) => x.id)).toEqual(['data', 'env', 'review', 'edit'])
    expect(assistantTasksOf({ data_figure: false }).map((x) => x.id)).toEqual(['env', 'review', 'edit'])
  })

  it('收尾主按钮：关着时是「导入我的脚本」，不出现「选择数据文件夹」', () => {
    expect(screenOf(off({ step: 'finish' })).primary.label.key).toBe('onboarding.story.finish.primaryScript')
    expect(screenOf(st({ step: 'finish', source: 'data' })).primary.label.key).toBe('onboarding.story.finish.primaryData')
  })
})

describe('舞台取景', () => {
  it('每一屏都落在合法的时刻与镜头上', () => {
    for (const s of allStates()) {
      const shape = stageShapeOf(s)
      expect(MOMENTS).toContain(shape.moment)
      expect(STAGE_CAMERAS).toContain(shape.camera)
    }
  })
  it('精修之后几屏共用精修那一组镜头；导出先指顶栏的按钮再到对话框', () => {
    const groupOf = (s: Partial<StoryState>) => stageShapeOf(st({ source: 'data', ...s })).camera
    expect(groupOf({ step: 'refine' })).toBe('refine')
    expect(groupOf({ step: 'assistant' })).toBe('refine')
    expect(groupOf({ step: 'export', exportAt: 'button' })).toBe('topbar')
    expect(stageShapeOf(st({ source: 'data', step: 'export', exportAt: 'button' })).target).toBe('export-button')
    expect(groupOf({ step: 'export', exportAt: 'dialog' })).toBe('export')
    expect(groupOf({ step: 'finish' })).toBe('export')
  })
  it('精修指示：接引擎时指要点的那处，丢了指回来的路', () => {
    const target = (s: Partial<StoryState>) => stageShapeOf(st({ step: 'refine', liveOn: true, ...s })).target
    expect(target({ source: 'data', livePhase: 'pick' })).toBe('ylabel')
    expect(target({ source: 'data', livePhase: 'type' })).toBe('content')
    expect(target({ source: 'script', livePhase: 'pick' })).toBe('legend')
    expect(target({ source: 'data', livePhase: 'render' })).toBeNull()
    expect(target({ source: 'data', livePhase: 'pick', lost: 'tool' })).toBe('tool-select')
    expect(target({ source: 'data', livePhase: 'pick', lost: 'exited' })).toBe('figure')
  })
})

describe('onboarding.story 下没有没人用的键', () => {
  // 文案经 `storyModel` 的描述符助手取用，i18n 检查脚本只记得到动态前缀、查不到这一片的多余键，这里补上
  const sources = ['StoryOnboarding.tsx', 'storyModel.ts', 'StageFrame.tsx', 'StoryPro.tsx', '../../../onboardingStage/StageApp.tsx'].map((f) => readFileSync(resolve(HERE, f), 'utf8')).join('\n')
  // 四件事的文案按表里的 id 拼出来（`assistant.task.<id>.name / hint / short`）：表里有这个 id 就算用到
  const taskKey = (k: string) => {
    const m = /^assistant\.task\.(\w+)\.(name|hint|short)$/.exec(k)
    return m != null && ASSISTANT_TASKS.some((x) => x.id === m[1])
  }
  const leaves = (o: unknown, pre = ''): string[] =>
    o && typeof o === 'object' ? Object.entries(o as Record<string, unknown>).flatMap(([k, v]) => leaves(v, pre ? `${pre}.${k}` : k)) : [pre]
  it.each([
    ['zh-CN', zh],
    ['en-US', en],
  ])('%s', (_, res) => {
    const keys = leaves(lookup(res, 'onboarding.story'))
    expect(keys.length).toBeGreaterThan(50)
    const unused = keys.filter((k) => !taskKey(k) && !sources.includes(`'${k}'`) && !sources.includes(`'onboarding.story.${k}'`))
    expect(unused).toEqual([])
  })
})

