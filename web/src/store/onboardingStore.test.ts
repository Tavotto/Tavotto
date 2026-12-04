/**
 * onboardingStore（ADR 0040；三步原生教程 ADR 0136；故事线新手引导 ADR 0229）：状态机、持久化、迁移、提示记录、adapter。
 *
 * 守的是「坏数据回安全默认、升版本不抹历史也不把老用户拽回教程、embedded 能关掉持久化、
 * 『下一步』不能替用户声称完成」这几件靠读代码证明不了的事。
 */
import { beforeEach, describe, expect, it } from 'vitest'
import { homeVariant } from '@/lib/onboarding/tutorial'
import { REAL_STEP_IDS, STEP_IDS, STEP_ROUTES } from '@/lib/onboarding/stepIds'
import {
  configureOnboardingPersistence,
  FIRST_STEP_TTL_MS,
  hintSeen,
  migratePersisted,
  ONBOARDING_DEFAULTS,
  ONBOARDING_FLOW_VERSION,
  ONBOARDING_KEY,
  ONBOARDING_SCHEMA_VERSION,
  useOnboardingStore,
  type OnboardingPersistence,
} from './onboardingStore'

const s = () => useOnboardingStore.getState()
const stored = () => JSON.parse(localStorage.getItem(ONBOARDING_KEY) ?? 'null')

beforeEach(() => {
  localStorage.clear()
  // 回到 localStorage 后端并按空存储重读
  configureOnboardingPersistence({
    read: () => localStorage.getItem(ONBOARDING_KEY),
    write: (raw) => localStorage.setItem(ONBOARDING_KEY, raw),
    remove: () => localStorage.removeItem(ONBOARDING_KEY),
  })
  useOnboardingStore.setState({ surface: 'none' })
})

describe('状态机', () => {
  it('引导的站名 + 收尾；真实步骤不含收尾', () => {
    // 故事线新手引导（ADR 0229）：站名 + 收尾。闭集，不是一条线性顺序：前进 / 返回 / 迁移按两条互斥的路（STEP_ROUTES）走
    expect(STEP_IDS).toEqual(['data', 'script', 'figure', 'open', 'refine', 'assistant', 'export', 'done'])
    expect(REAL_STEP_IDS).toEqual(['data', 'script', 'figure', 'open', 'refine', 'assistant', 'export'])
  })

  it('start → active、第一步、清进度；不清提示；不绑任何项目', () => {
    s().markHintSeen('multi_select')
    s().start()
    s().markStep('data')
    s().goTo('figure')
    s().start()
    expect(s().status).toBe('active')
    expect(s().currentStep).toBe('data')
    expect(s().completedSteps).toEqual([])
    expect(s().tutorialProjectId).toBeNull()
    expect(s().tutorialDocumentId).toBeNull()
    expect(s().startedAt).toBeTypeOf('number')
    expect(hintSeen('multi_select')).toBe(true)
  })

  it('next 只在这一步做到了之后前进，沿着历史所在的那条路；完成页之后没有下一步', () => {
    for (const route of Object.values(STEP_ROUTES)) {
      s().start()
      s().goTo(route[0]!)
      s().next()
      expect(s().currentStep).toBe(route[0])
      for (const id of route.slice(0, -1)) {
        s().markStep(id)
        s().next()
        expect(s().currentStep).toBe(route[route.indexOf(id) + 1])
        s().next() // 下一站还没做：不动
        expect(s().currentStep).toBe(route[route.indexOf(id) + 1])
      }
      expect(s().currentStep).toBe('done')
      s().markStep('done')
      s().next()
      expect(s().currentStep).toBe('done')
    }
  })

  it('back 只挪指针：不撤完成；路头 back 是 no-op；共用站按历史退回自己那条路', () => {
    s().start()
    s().back()
    expect(s().currentStep).toBe('data')
    s().markStep('data')
    s().markStep('data')
    s().next()
    s().markStep('figure')
    s().back()
    expect(s().currentStep).toBe('data')
    expect(s().completedSteps).toEqual(['data', 'figure'])
    // 回来时「下一步」照样亮（做过的事仍然做过）
    s().next()
    expect(s().currentStep).toBe('figure')
    // 脚本路上的共用站退回 open，不退到数据路的 figure
    s().start()
    s().goTo('script')
    for (const id of ['script', 'open', 'refine'] as const) {
      s().markStep(id)
      s().next()
    }
    expect(s().currentStep).toBe('assistant')
    s().back()
    expect(s().currentStep).toBe('refine')
    s().back()
    expect(s().currentStep).toBe('open')
    s().back()
    s().back()
    expect(s().currentStep).toBe('script')
  })

  it('openTutorial：没开始 / 终态 → 从头；进行中 / 暂停 → 接着那一步（暂停的恢复成进行中）', () => {
    expect(s().openTutorial()).toBe('started')
    expect(s().surface).toBe('story')
    s().markStep('data')
    s().next()
    s().closeSurface()
    expect(s().status).toBe('active') // 收起不改状态
    expect(s().openTutorial()).toBe('resumed')
    expect(s().currentStep).toBe('figure')
    useOnboardingStore.setState({ status: 'paused', pausedBy: 'user' })
    expect(s().openTutorial()).toBe('resumed')
    expect(s().status).toBe('active')
    expect(s().pausedBy).toBeNull()
    s().skip()
    expect(s().openTutorial()).toBe('started')
    expect(s().currentStep).toBe('data')
  })

  it('openStory 只显示、不改状态、不记「看过」：关窗 / 退出应用后下次仍自动出现一次（2026-10-30 裁决，ADR 0229 沿用）', () => {
    s().openStory()
    expect(s().surface).toBe('story')
    expect(s().status).toBe('not_started')
    expect(s().welcomeSeenAt).toBeNull()
    expect(stored()?.welcomeSeenAt ?? null).toBeNull()
    s().closeSurface() // 关窗 / Esc 一类：不是选择
    expect(s().welcomeSeenAt).toBeNull()
    // 模拟退出应用后重启：重读落盘的那一格，仍是「没看过」
    configureOnboardingPersistence({
      read: () => localStorage.getItem(ONBOARDING_KEY),
      write: (raw) => localStorage.setItem(ONBOARDING_KEY, raw),
      remove: () => localStorage.removeItem(ONBOARDING_KEY),
    })
    expect(s().welcomeSeenAt).toBeNull()
    expect(s().status).toBe('not_started')
  })

  it('用户做了选择才记「看过」：开始教程 / markWelcomeSeen 记且只写第一次的时间', () => {
    s().markWelcomeSeen()
    const at = s().welcomeSeenAt
    expect(at).toBeTypeOf('number')
    expect(stored().welcomeSeenAt).toBe(at)
    s().markWelcomeSeen()
    expect(s().welcomeSeenAt).toBe(at)
    expect(s().status).toBe('not_started')
    // 开始教程（欢迎页「开始」、各入口、顶栏胶囊都经 openTutorial → start）
    s().resetOnboarding()
    expect(s().welcomeSeenAt).toBeNull()
    s().openTutorial()
    expect(s().status).toBe('active')
    expect(s().welcomeSeenAt).toBeTypeOf('number')
    expect(stored().welcomeSeenAt).toBe(s().welcomeSeenAt)
  })

  it('skip / complete 是终态并收起教程层；跳过不记完成时间', () => {
    s().openTutorial()
    s().skip()
    expect(s().status).toBe('skipped')
    expect(s().surface).toBe('none')
    expect(s().currentStep).toBeNull()
    expect(s().completedAt).toBeNull()
    s().openTutorial()
    for (const id of ['script', 'open', 'refine'] as const) s().markStep(id)
    s().complete()
    expect(s().status).toBe('completed')
    expect(s().surface).toBe('none')
    // 走过的站 + 收尾；没走的那条路不替用户记成走过（诊断包的 completed_steps 照实说）
    expect(s().completedSteps).toEqual(['script', 'open', 'refine', 'done'])
    expect(s().completedAt).toBeTypeOf('number')
    s().skip() // 终态不再变
    expect(s().status).toBe('completed')
  })

  it('markStep 从 v2 留下的跳过账里移出（做过就不是跳过）', () => {
    useOnboardingStore.setState({ status: 'active', currentStep: 'data', skippedSteps: ['data'] })
    s().markStep('data')
    expect(s().skippedSteps).toEqual([])
    expect(s().completedSteps).toEqual(['data'])
  })

  it('resetOnboarding 清状态、提示，删掉那格存储；resetHints 只清提示', () => {
    s().start()
    s().markHintSeen('panel_editable')
    s().resetHints()
    expect(s().hintSeen).toEqual({})
    expect(s().status).toBe('active')
    s().markHintSeen('panel_editable')
    s().resetOnboarding()
    expect(s().status).toBe('not_started')
    expect(s().hintSeen).toEqual({})
    expect(s().surface).toBe('none')
    expect(localStorage.getItem(ONBOARDING_KEY)).toBeNull()
  })
})

describe('收尾交给主页的那一步（firstStep）', () => {
  it('取走即清；超过时效的照样清掉、回 null（不在很久之后突然弹选择器）', () => {
    s().requestFirstStep('data')
    const at = s().firstStep!.at
    expect(s().takeFirstStep(at + 10)).toBe('data')
    expect(s().firstStep).toBeNull()
    expect(s().takeFirstStep()).toBeNull()
    s().requestFirstStep('script')
    expect(s().takeFirstStep(s().firstStep!.at + FIRST_STEP_TTL_MS + 1)).toBeNull()
    expect(s().firstStep).toBeNull()
  })
  it('不持久化：不进本机那一格', () => {
    s().start()
    s().requestFirstStep('data')
    expect('firstStep' in stored()).toBe(false)
  })
})

describe('持久化与迁移', () => {
  it('写进本机的是白名单字段，没有 DOM / 文案 / 路径；surface 不落盘', () => {
    s().openTutorial()
    const raw = stored()
    expect(Object.keys(raw).sort()).toEqual(
      [
        'schemaVersion',
        'flowVersion',
        'status',
        'currentStep',
        'completedSteps',
        'skippedSteps',
        'hintSeen',
        'hintStats',
        'hintsOff',
        'activeDays',
        'lastActiveDay',
        'startedAt',
        'completedAt',
        'tutorialProjectId',
        'tutorialDocumentId',
        'pausedBy',
        'welcomeSeenAt',
      ].sort(),
    )
    expect(raw.schemaVersion).toBe(ONBOARDING_SCHEMA_VERSION)
    expect(raw.flowVersion).toBe(ONBOARDING_FLOW_VERSION)
    expect(raw.demo).toBeUndefined()
  })

  it('坏 blob / 非对象 / schema 不认识 → 安全默认，不抛', () => {
    expect(migratePersisted('garbage')).toEqual(ONBOARDING_DEFAULTS)
    expect(migratePersisted([1, 2])).toEqual(ONBOARDING_DEFAULTS)
    expect(migratePersisted({ schemaVersion: 99, status: 'active' })).toEqual(ONBOARDING_DEFAULTS)
    localStorage.setItem(ONBOARDING_KEY, '{not json')
    configureOnboardingPersistence({
      read: () => localStorage.getItem(ONBOARDING_KEY),
      write: () => {},
      remove: () => {},
    })
    expect(s().status).toBe('not_started')
  })

  it('v3 三步教程留下的演示改动（demo）读时丢掉，其余进度照常', () => {
    const m = migratePersisted({
      schemaVersion: 1,
      flowVersion: ONBOARDING_FLOW_VERSION,
      status: 'completed',
      completedSteps: ['done'],
      demo: { legendOffset: [0, -20], titleSizePt: 11 },
    })
    expect('demo' in m).toBe(false)
    expect(m.status).toBe('completed')
  })

  it('逐字段校验：坏的那几个字段丢掉，能保住的进度保住', () => {
    const m = migratePersisted({
      schemaVersion: 1,
      flowVersion: ONBOARDING_FLOW_VERSION,
      status: 'active',
      currentStep: 'no_such_step',
      completedSteps: ['welcome', 'bogus', 42, 'data'],
      hintSeen: { multi_select: 123, nope: 1, problem_found: 'x' },
      startedAt: 'yesterday',
      welcomeSeenAt: 'never',
      tutorialProjectId: 7,
      tutorialDocumentId: 'tavotto-tutorial',
    })
    expect(m.status).toBe('active')
    expect(m.completedSteps).toEqual(['data'])
    // 记的步骤不存在 → 历史所在那条路上第一个未完成的
    expect(m.currentStep).toBe('figure')
    expect(m.hintSeen).toEqual({ multi_select: 123 })
    expect(m.startedAt).toBeNull()
    expect(m.welcomeSeenAt).toBeNull()
    expect(m.tutorialProjectId).toBeNull()
    expect(m.tutorialDocumentId).toBe('tavotto-tutorial')
  })

  it('v2 → v3：八步教程进行到一半（active / paused）同样回到新手态（2026-10-21 裁决），不再记成暂停', () => {
    for (const status of ['active', 'paused'] as const) {
      const m = migratePersisted({
        schemaVersion: 1,
        flowVersion: 2,
        status,
        pausedBy: status === 'paused' ? 'system' : null,
        currentStep: 'export_canvas',
        completedSteps: ['open_fast_edit', 'select_text', 'change_typography'],
        skippedSteps: ['select_text'],
        hintSeen: { multi_select: 7 },
        tutorialProjectId: 'p_tut',
        tutorialDocumentId: 'tavotto-tutorial',
        demo: { legendOffset: [5, 5], titleSizePt: 12 },
      })
      expect(m).toEqual({
        ...ONBOARDING_DEFAULTS,
        hintSeen: { multi_select: 7 },
        tutorialProjectId: 'p_tut',
        tutorialDocumentId: 'tavotto-tutorial',
      })
    }
  })

  it('旧版 completed / skipped → not_started：新手态（welcomeSeenAt 清空以便自动弹一次），hintSeen 保留，历史清掉', () => {
    for (const status of ['completed', 'skipped'] as const) {
      for (const flowVersion of [2, 1, undefined]) {
        const m = migratePersisted({
          schemaVersion: 1,
          flowVersion,
          status,
          currentStep: null,
          completedSteps: ['open_fast_edit', 'select_text', 'done'],
          skippedSteps: ['select_text'],
          hintSeen: { problem_found: 42 },
          startedAt: 3,
          completedAt: status === 'completed' ? 9 : null,
          welcomeSeenAt: 5,
        })
        const tag = `${status} v${flowVersion}`
        expect(m.status, tag).toBe('not_started')
        expect(m.currentStep, tag).toBeNull()
        expect(m.completedSteps, tag).toEqual([])
        expect(m.skippedSteps, tag).toEqual([])
        expect(m.completedAt, tag).toBeNull()
        expect(m.startedAt, tag).toBeNull()
        expect(m.welcomeSeenAt, tag).toBeNull()
        expect(m.hintSeen, tag).toEqual({ problem_found: 42 })
        expect(m.flowVersion, tag).toBe(ONBOARDING_FLOW_VERSION)
        expect(homeVariant(m.status), tag).toBe('newcomer')
      }
    }
  })

  it('旧版 not_started 但看过欢迎页：welcomeSeenAt 清空，升级后照样自动弹一次', () => {
    const m = migratePersisted({ schemaVersion: 1, flowVersion: 2, status: 'not_started', welcomeSeenAt: 5, hintSeen: { problem_found: 42 } })
    expect(m.status).toBe('not_started')
    expect(m.welcomeSeenAt).toBeNull()
    expect(m.hintSeen).toEqual({ problem_found: 42 })
    expect(m.flowVersion).toBe(ONBOARDING_FLOW_VERSION)
  })

  it('被 v3 代码读过并写回的旧 completed / skipped（flowVersion 已被规范成 3）也迁回新手态一次', () => {
    for (const status of ['completed', 'skipped'] as const) {
      const m = migratePersisted({
        schemaVersion: 1,
        flowVersion: 3,
        status,
        completedSteps: ['done'],
        hintSeen: { problem_found: 42 },
        welcomeSeenAt: 5,
      })
      expect(m.status, status).toBe('not_started')
      expect(m.welcomeSeenAt, status).toBeNull()
      expect(m.hintSeen, status).toEqual({ problem_found: 42 })
      expect(m.flowVersion, status).toBe(ONBOARDING_FLOW_VERSION)
      expect(homeVariant(m.status), status).toBe('newcomer')
    }
    expect(ONBOARDING_FLOW_VERSION).toBeGreaterThanOrEqual(4)
  })

  it('当前 flowVersion 的 completed / skipped 原样不动（不被重新打扰）', () => {
    for (const status of ['completed', 'skipped'] as const) {
      const m = migratePersisted({
        schemaVersion: 1,
        flowVersion: ONBOARDING_FLOW_VERSION,
        status,
        completedSteps: ['data', 'script', 'figure', 'done'],
        completedAt: status === 'completed' ? 9 : null,
        welcomeSeenAt: 5,
      })
      expect(m.status).toBe(status)
      expect(m.completedAt).toBe(status === 'completed' ? 9 : null)
      expect(m.welcomeSeenAt).toBe(5)
      expect(m.completedSteps).toEqual(['data', 'script', 'figure', 'done'])
    }
  })

  it('迁移只发生一次：迁完再写回、再读，不会又被迁；新版里完成 / 跳过后重读保持终态', () => {
    const first = migratePersisted({ schemaVersion: 1, flowVersion: 2, status: 'completed', welcomeSeenAt: 5 })
    expect(first.status).toBe('not_started')
    // 模拟用户在新版里走完：start → complete，持久化后重读
    useOnboardingStore.getState().start()
    useOnboardingStore.getState().complete()
    const raw = stored()
    expect(raw.flowVersion).toBe(ONBOARDING_FLOW_VERSION)
    expect(migratePersisted(raw).status).toBe('completed')
    useOnboardingStore.getState().resetOnboarding()
    useOnboardingStore.getState().start()
    useOnboardingStore.getState().skip()
    expect(migratePersisted(stored()).status).toBe('skipped')
  })

  it('更早的 welcome 步骤：停在它上面的进行中用户同样回到新手态', () => {
    const m = migratePersisted({
      schemaVersion: 1,
      flowVersion: 1,
      status: 'active',
      currentStep: 'welcome',
      completedSteps: [],
    })
    expect(m.currentStep).toBeNull()
    expect(m.status).toBe('not_started')
  })

  it('记的步骤越过了没完成的步骤（手改 / 半截写入）：回到那条路上第一个未完成的，往回翻的位置照常保留', () => {
    const base = { schemaVersion: 1, flowVersion: ONBOARDING_FLOW_VERSION, status: 'active' }
    expect(migratePersisted({ ...base, currentStep: 'done', completedSteps: [] }).currentStep).toBe('data')
    expect(migratePersisted({ ...base, currentStep: 'done', completedSteps: ['data', 'figure'] }).currentStep).toBe('refine')
    expect(migratePersisted({ ...base, currentStep: 'export', completedSteps: ['script', 'open'] }).currentStep).toBe('refine')
    // 路头与已走到的那一站之后一站都可以停
    expect(migratePersisted({ ...base, currentStep: 'script', completedSteps: [] }).currentStep).toBe('script')
    expect(migratePersisted({ ...base, currentStep: 'refine', completedSteps: ['script', 'open'] }).currentStep).toBe('refine')
    // 合法：各站都做完停在完成页；做完前两站又翻回第一站
    expect(
      migratePersisted({ ...base, currentStep: 'done', completedSteps: [...STEP_ROUTES.script.slice(0, -1)] }).currentStep,
    ).toBe('done')
    expect(migratePersisted({ ...base, currentStep: 'data', completedSteps: ['data', 'figure'] }).currentStep).toBe('data')
  })

  it('两条路的中途历史（含精修站跳过的空位、返回第一屏换了来源）原样保住，重启后接着那一站', () => {
    const base = { schemaVersion: 1, flowVersion: ONBOARDING_FLOW_VERSION, status: 'paused' }
    const cases: [string[], string][] = [
      [['data', 'figure', 'refine'], 'assistant'],
      [['script', 'open', 'refine'], 'assistant'],
      [['script'], 'open'],
      // 精修站「跳过这一步」不记完成
      [['data', 'figure', 'assistant', 'export'], 'done'],
      [['script', 'open', 'assistant'], 'export'],
      // 数据路走到出图后返回第一屏换成脚本路
      [['data', 'figure', 'script', 'open'], 'refine'],
    ]
    for (const [history, at] of cases) {
      const m = migratePersisted({ ...base, currentStep: at, completedSteps: history })
      expect(m.completedSteps).toEqual(history)
      expect(m.currentStep).toBe(at)
      // 写回再读：不再变
      expect(migratePersisted(JSON.parse(JSON.stringify(m)))).toEqual(m)
    }
  })

  it('前一站还没走过就记上的（乱序 / 跳着记 / 混了另一条路才到得了的站）逐条丢掉', () => {
    const base = { schemaVersion: 1, flowVersion: ONBOARDING_FLOW_VERSION, status: 'active' }
    const m = (completedSteps: unknown[], currentStep: string = 'data') =>
      migratePersisted({ ...base, currentStep, completedSteps })
    expect(m(['figure']).completedSteps).toEqual([])
    expect(m(['figure', 'data']).completedSteps).toEqual(['data']) // 乱序
    expect(m(['data', 'open']).completedSteps).toEqual(['data']) // open 只有脚本路才到得了
    expect(m(['script', 'figure', 'refine']).completedSteps).toEqual(['script'])
    expect(m(['data', 'figure', 'export']).completedSteps).toEqual(['data', 'figure']) // 只能跳过精修，助手不能跳
    expect(m(['refine', 'assistant', 'export', 'done']).completedSteps).toEqual([])
    expect(m(['data', 'data', 'demo_import', 7, 'figure']).completedSteps).toEqual(['data', 'figure'])
    const gap = m(['data', 'figure', 'export'], 'export')
    expect(gap.currentStep).toBe('refine') // 越过了没完成的助手：回到那条路上第一个没走过的
  })

  it('同一版里的进行中用户：状态与步骤原样（重启后接着来）', () => {
    const m = migratePersisted({
      schemaVersion: 1,
      flowVersion: ONBOARDING_FLOW_VERSION,
      status: 'active',
      currentStep: 'figure',
      completedSteps: ['data', 'script'],
    })
    expect(m.status).toBe('active')
    expect(m.currentStep).toBe('figure')
  })

  it('embedded：persistence 为 null 时纯内存，localStorage 一个字节不写', () => {
    configureOnboardingPersistence(null)
    s().start()
    s().markHintSeen('fast_edit_entered')
    expect(s().status).toBe('active')
    expect(localStorage.getItem(ONBOARDING_KEY)).toBeNull()
  })

  it('宿主 adapter：读写都经它', () => {
    let blob: string | null = null
    const adapter: OnboardingPersistence = {
      read: () => blob,
      write: (raw) => {
        blob = raw
      },
      remove: () => {
        blob = null
      },
    }
    configureOnboardingPersistence(adapter)
    s().start()
    expect(JSON.parse(blob!).status).toBe('active')
    expect(localStorage.getItem(ONBOARDING_KEY)).toBeNull()
    s().resetOnboarding()
    expect(blob).toBeNull()
  })
})
