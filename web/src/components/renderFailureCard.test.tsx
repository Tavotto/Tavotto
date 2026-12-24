/**
 * 右下角图渲染失败卡（`RenderFailureCard` + 单包修复的 `RepairEnvironmentDialog`，2026-12 用户实测：
 * 底部胶囊放不下完整原因、修复入口还要先选中图再开属性栏）。
 *
 * 钉六件事：① 两张图同缺一个包只出一张卡、写明几张；② 一键修复装好之后这些图都重新渲染；
 * ③ 渲染成功 / 图被删 / 切项目，卡自己没了；④ 关掉的同一次失败不重弹、重新失败才再弹；
 * ⑤ 没选中任何图也能点一键修复（打开「准备环境」对话框，正文是那张修复卡）；
 * ⑥ 不同原因只露最新一张并写还有几项；其余失败类型的主按钮是「查看详情」。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const scheduled: string[] = []
vi.mock('@/store/renderScheduler', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/renderScheduler')>()),
  requestRender: vi.fn((p: { id: string }) => {
    scheduled.push(p.id)
  }),
}))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createDependencyPlan: vi.fn(),
  installDependencyPlan: vi.fn(),
  fetchEngineEnvironment: vi.fn(),
}))

import { createDependencyPlan, fetchEngineEnvironment, installDependencyPlan, type DependencyRepairOffer, type DependencyRepairPlan } from '@/lib/api'
import { RenderFailureCard, useFailureCardCovers } from '@/components/RenderFailureCard'
import { RepairEnvironmentDialog } from '@/components/RepairEnvironmentDialog'
import { i18n, literal, msg, t } from '@/i18n'
import { __resetDepRepairParkingForTests, useDepRepairStore } from '@/store/depRepairStore'
import { useDocumentStore } from '@/store/documentStore'
import { renderKeyOf, useRenderStore } from '@/store/renderStore'
import { useRenderFailureCardStore } from '@/store/renderFailureCardStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useEnvStore } from '@/store/envStore'
import { keyOfTarget, scriptTarget, useProjectPreparationStore } from '@/store/projectPreparationStore'
import { useDialogLayerStore } from '@/store/dialogLayerStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { useUnexpectedErrorStore } from '@/store/unexpectedErrorStore'
import { setCurrentProjectId } from '@/lib/session'
import type { PanelObject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const planMock = vi.mocked(createDependencyPlan)
const installMock = vi.mocked(installDependencyPlan)

const MANAGED_PLAN: DependencyRepairPlan = {
  plan_id: 'plan-managed',
  impact_digest: 'dg-managed',
  target_kind: 'tavotto_managed',
  python: '',
  creates_environment: true,
  modifies_user_environment: false,
  network_required: true,
  expires_at: 0,
  import_name: 'openpyxl',
  distribution: 'openpyxl',
  specifier: '',
  requirement: 'openpyxl',
  resolution_source: 'curated',
  confidence: 'high',
  installable: true,
  private_python: null,
}

const OFFER: DependencyRepairOffer = {
  import_name: 'openpyxl',
  script: 'figs.py',
  requirement: {
    import_name: 'openpyxl',
    distribution: 'openpyxl',
    specifier: '',
    requirement: 'openpyxl',
    resolution_source: 'curated',
    confidence: 'high',
    installable: true,
  },
  targets: [
    {
      kind: 'tavotto_managed',
      venv: '',
      python: '',
      modifies_user_environment: false,
      creates_environment: true,
      available: true,
      reason: '',
    },
  ],
  rounds_remaining: 3,
  python_supported: { min: '3.10', max: '3.14' },
}

const MISSING = literal('脚本用到的 openpyxl 在当前渲染环境里没有。')

let host: HTMLDivElement
let root: Root

const panel = (id: string, fileId: string): PanelObject =>
  ({
    id, type: 'panel', fileId, fileKind: 'pdf', script: 'figs.py', name: fileId,
    nativeW: 50, nativeH: 40, x: 0, y: 0, w: 50, h: 40, overrides: [],
  }) as unknown as PanelObject

const seed = (...panels: PanelObject[]) =>
  useDocumentStore.getState().commit(literal('seed'), (d) => {
    d.objects.splice(0, d.objects.length, ...panels)
  })

let seq = 0
const fail = (p: PanelObject, over: Record<string, unknown> = {}) =>
  act(() => {
    useRenderStore.getState().patch(renderKeyOf(p), {
      fileId: p.fileId,
      status: 'error',
      failSeq: ++seq,
      code: 'missing_dependency',
      module: 'openpyxl',
      dependencyRepair: OFFER,
      error: MISSING,
      ...over,
    } as never)
  })
const succeed = (p: PanelObject) =>
  act(() => {
    useRenderStore.getState().patch(renderKeyOf(p), { fileId: p.fileId, status: 'ready', code: '', error: null } as never)
  })

const card = () => document.querySelector<HTMLElement>('[data-render-failure-card]')
const q = (sel: string) => document.querySelector<HTMLElement>(sel)
const click = async (el: HTMLElement | null) => {
  expect(el, '找不到要点的按钮').toBeTruthy()
  await act(async () => el!.click())
  await act(async () => {})
}

beforeEach(async () => {
  vi.useFakeTimers()
  await i18n.changeLanguage('zh-CN')
  __resetDepRepairParkingForTests()
  planMock.mockReset()
  scheduled.length = 0
  installMock.mockReset()
  vi.mocked(fetchEngineEnvironment).mockResolvedValue({} as never)
  useDepRepairStore.getState().reset()
  useDepRepairStore.setState({ managedPreviews: {}, managedSelftestFailed: {} })
  useRenderFailureCardStore.getState().clear()
  useRenderStore.getState().clear()
  useSelectionStore.getState().set([])
  useDiagSendStore.setState({ capability: null, open: false })
  useUnexpectedErrorStore.getState().dismiss()
  setCurrentProjectId('p1')
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <>
        <RenderFailureCard />
        <RepairEnvironmentDialog />
      </>,
    )
  })
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
  seed()
  useRenderStore.getState().clear()
  useRenderFailureCardStore.getState().clear()
  vi.useRealTimers()
})

describe('同一原因同时让多张图失败：只出一张卡', () => {
  it('两张图都缺 openpyxl：一张卡，标题写几张，正文是完整原因，主按钮「一键修复」', async () => {
    const a = panel('pa', 'Fig10_a.pdf')
    const b = panel('pb', 'Fig10_b.pdf')
    seed(a, b)
    fail(a)
    fail(b)
    await act(async () => {})
    expect(document.querySelectorAll('[data-render-failure-card]')).toHaveLength(1)
    const c = card()!
    expect(c.getAttribute('data-failure-count')).toBe('2')
    expect(q('[data-render-failure-title]')!.textContent).toBe(t('renderFailure.titleMany', { ns: 'workspace', count: 2 }))
    // 缺包的原因句按包名现翻（渲染响应不带 params，通用文案会留着没填的占位符）
    expect(q('[data-render-failure-body]')!.textContent).toBe(t('engine.missingModuleTitle', { ns: 'errors', module: 'openpyxl' }))
    expect(q('[data-render-failure-body]')!.textContent).not.toContain('{{')
    expect(q('[data-render-failure-primary]')!.textContent).toBe(t('engine.oneClickRepair', { ns: 'errors' }))
    // 播报：每次新失败一句 assertive
    expect(q('[data-render-failure-live]')!.getAttribute('aria-live')).toBe('assertive')
    expect(q('[data-render-failure-live]')!.textContent).toContain('openpyxl')
  })

  it('一张图失败：标题是「无法渲染」+ 图名（整名放得下时原样）', async () => {
    const a = panel('pa', 'Fig10_a.pdf')
    seed(a)
    fail(a)
    await act(async () => {})
    expect(card()!.getAttribute('data-failure-count')).toBe('1')
    expect(q('[data-render-failure-title]')!.textContent).toContain(t('renderFailure.titleOne', { ns: 'workspace' }))
    expect(q('[data-render-failure-title]')!.textContent).toContain('Fig10_a')
  })
})

describe('卡随渲染态消失', () => {
  it('图渲染成功：卡撤掉（两张都成功才撤，只好一张还在）', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    const b = panel('pb', 'Fig_b.pdf')
    seed(a, b)
    fail(a)
    fail(b)
    await act(async () => {})
    succeed(a)
    await act(async () => {})
    expect(card()!.getAttribute('data-failure-count')).toBe('1')
    succeed(b)
    await act(async () => {
      vi.advanceTimersByTime(500)
    })
    expect(card()).toBeNull()
  })

  it('图被删：卡撤掉', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    seed(a)
    fail(a)
    await act(async () => {})
    expect(card()).not.toBeNull()
    act(() => seed())
    await act(async () => {
      vi.advanceTimersByTime(500)
    })
    expect(card()).toBeNull()
  })

  it('切换项目：渲染态与文档一起清掉，卡没了；A 关掉的记录不压住 B', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    seed(a)
    fail(a)
    await act(async () => {})
    await click(q('[data-render-failure-close]'))
    expect(useRenderFailureCardStore.getState().dismissed).not.toEqual({})
    // 换项目的那一步（`resetForNewProject` 清渲染态并清失败卡的关闭记录）
    act(() => {
      useRenderStore.getState().clear()
      useRenderFailureCardStore.getState().clear()
      seed()
    })
    await act(async () => {
      vi.advanceTimersByTime(500)
    })
    expect(card()).toBeNull()
    expect(useRenderFailureCardStore.getState().dismissed).toEqual({})
  })
})

describe('关掉', () => {
  it('关掉后同一次失败不重弹；重新失败（发生序号变大）才再弹', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    seed(a)
    fail(a)
    await act(async () => {})
    await click(q('[data-render-failure-close]'))
    await act(async () => {
      vi.advanceTimersByTime(500)
    })
    expect(card()).toBeNull()
    // 同一次失败的渲染态被别处重写（例如缩略图重读）：序号没变，不重弹
    act(() => {
      useRenderStore.getState().patch(renderKeyOf(a), { fileId: a.fileId, warnings: ['x'] } as never)
    })
    expect(card()).toBeNull()
    // 重新失败：再弹
    succeed(a)
    fail(a)
    await act(async () => {})
    expect(card()).not.toBeNull()
  })
})

describe('不需要选中图 / 打开属性栏：一键修复', () => {
  it('没选中任何图，点一下「一键修复」：对话框打开、修复当场开始（只装一次），进度在对话框里', async () => {
    planMock.mockResolvedValue({ plan: MANAGED_PLAN })
    installMock.mockResolvedValue({ plan_id: 'plan-managed', state: 'preparing', log: '', error: null, code: '' } as never)
    const a = panel('pa', 'Fig_a.pdf')
    const b = panel('pb', 'Fig_b.pdf')
    seed(a, b)
    fail(a)
    fail(b)
    await act(async () => {})
    expect(useSelectionStore.getState().ids).toEqual([])
    await click(q('[data-render-failure-primary]'))
    await act(async () => {})
    const dlg = document.querySelector('[role="dialog"]')
    expect(dlg, '对话框没开').toBeTruthy()
    expect(dlg!.textContent).toContain(t('engine.dependencyPrepareHeading', { ns: 'errors' }))
    expect(q('[data-render-failure-repair]')!.getAttribute('data-render-failure-repair')).toBe('openpyxl')
    // 一次点击 = 一次安装，没有第二颗「一键修复」要点
    expect(installMock).toHaveBeenCalledTimes(1)
    expect(dlg!.querySelector('[data-one-click-repair-button]')).toBeNull()
  })

  it('一键修复：装完后两张缺包的图都重新排上', async () => {
    planMock.mockResolvedValue({ plan: MANAGED_PLAN })
    installMock.mockResolvedValue({ plan_id: 'plan-managed', state: 'preparing', log: '', error: null, code: '' } as never)
    const a = panel('pa', 'Fig_a.pdf')
    const b = panel('pb', 'Fig_b.pdf')
    seed(a, b)
    fail(a)
    fail(b)
    // 两张图各自带着「已经画过一版」的记号：重排 = 记号被清掉、标成过期
    act(() => {
      for (const p of [a, b]) useRenderStore.getState().patch(renderKeyOf(p), { lastPatches: '[]', stale: false } as never)
    })
    await act(async () => {})
    await click(q('[data-render-failure-primary]'))
    await act(async () => {})
    expect(installMock).toHaveBeenCalledTimes(1)
    await act(async () => {
      useDepRepairStore.getState().onProgress({
        plan_id: 'plan-managed', state: 'done', log: '', error: null, code: '', import_name: 'openpyxl', script: 'figs.py',
      })
    })
    for (const p of [a, b]) {
      const r = useRenderStore.getState().byKey[renderKeyOf(p)]
      expect(r.stale, `${p.fileId} 应被重新排上`).toBe(true)
      expect(r.lastPatches).toBeNull()
    }
  })

  it('修复进行中 / 已有进度时再打开对话框：不再起第二次', async () => {
    planMock.mockResolvedValue({ plan: MANAGED_PLAN })
    installMock.mockResolvedValue({ plan_id: 'plan-managed', state: 'preparing', log: '', error: null, code: '' } as never)
    const a = panel('pa', 'Fig_a.pdf')
    seed(a)
    fail(a)
    await act(async () => {})
    await click(q('[data-render-failure-primary]'))
    await act(async () => {})
    expect(installMock).toHaveBeenCalledTimes(1)
    // 进行中：关不掉（「稍后」被禁用），直接让对话框关再开
    act(() => useRenderFailureCardStore.getState().closeDialog())
    await act(async () => {})
    await click(q('[data-render-failure-primary]'))
    await act(async () => {})
    expect(document.querySelector('[role="dialog"]')).toBeTruthy()
    expect(installMock, '重新打开不起第二次').toHaveBeenCalledTimes(1)
  })

  it('一次授权要先说出口的东西（要下载私有 Python）不被绕过：停在修复卡上，等用户自己点', async () => {
    planMock.mockResolvedValue({
      plan: { ...MANAGED_PLAN, private_python: { version: '3.12.4', download_bytes: 41_000_000, url: 'x', sha256: 'y' } } as never,
    })
    installMock.mockResolvedValue({ plan_id: 'plan-managed', state: 'preparing', log: '', error: null, code: '' } as never)
    const a = panel('pa', 'Fig_a.pdf')
    seed(a)
    fail(a)
    await act(async () => {})
    await click(q('[data-render-failure-primary]'))
    await act(async () => {})
    const dlg = document.querySelector('[role="dialog"]')!
    expect(dlg).toBeTruthy()
    expect(installMock, '披露还没看就开始装了').not.toHaveBeenCalled()
    // 用户看过之后点修复卡自己的按钮才开始
    await click(dlg.querySelector<HTMLElement>('[data-one-click-repair-button]'))
    expect(installMock).toHaveBeenCalledTimes(1)
  })

  it('装好（渲染成功）后这一组没了，对话框自己关', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    seed(a)
    fail(a)
    await act(async () => {})
    await click(q('[data-render-failure-primary]'))
    expect(document.querySelector('[role="dialog"]')).toBeTruthy()
    succeed(a)
    await act(async () => {
      vi.advanceTimersByTime(500)
    })
    expect(useRenderFailureCardStore.getState().dialogGroup).toBeNull()
  })
})

describe('不同原因 / 其他失败类型', () => {
  it('不同原因：最新一张在前，旁边写还有几项；关掉它露下一张', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    const b = panel('pb', 'Fig_b.pdf')
    seed(a, b)
    fail(a)
    fail(b, { code: 'script_error', module: '', dependencyRepair: null, error: literal('脚本第 3 行出错'), traceback: 'Traceback…' })
    await act(async () => {})
    expect(document.querySelectorAll('[data-render-failure-card]')).toHaveLength(1)
    expect(q('[data-render-failure-body]')!.textContent).toBe('脚本第 3 行出错')
    expect(q('[data-render-failure-more]')!.textContent).toBe(t('renderFailure.more', { ns: 'workspace', count: 1 }))
    // 普通脚本错误：主按钮「让 AI 修复」，次按钮「重试渲染」，不再有「查看详情」
    expect(q('[data-render-failure-primary]')!.textContent).toBe(t('prep.btn.aiFix', { ns: 'workspace' }))
    expect(q('[data-render-failure-secondary]')!.textContent).toBe(t('element.retryRender', { ns: 'inspector' }))
    await click(q('[data-render-failure-close]'))
    await act(async () => {
      vi.advanceTimersByTime(500)
    })
    expect(q('[data-render-failure-body]')!.textContent).toContain('openpyxl')
    expect(q('[data-render-failure-more]')).toBeNull()
  })

  it('属性栏让位：卡说全了才让；卡关掉、错误块另有出口时照旧显示', async () => {
    const seen: Record<string, boolean> = {}
    const Probe = ({ id }: { id: string }) => {
      seen[id] = useFailureCardCovers(id)
      return null
    }
    const b = panel('pb', 'Fig_b.pdf')
    seed(b)
    const probeHost = document.createElement('div')
    const probeRoot = createRoot(probeHost)
    await act(async () => probeRoot.render(<><Probe id="pb" /><Probe id="other" /></>))
    expect(seen).toEqual({ pb: false, other: false })
    fail(b, { code: 'script_error', module: '', dependencyRepair: null, error: literal('出错') })
    await act(async () => {})
    expect(seen).toEqual({ pb: true, other: false })
    await click(q('[data-render-failure-close]'))
    expect(seen.pb, '卡关掉了').toBe(false)
    fail(b, { code: 'no_figures_captured', module: '', dependencyRepair: null, error: literal('没出图') })
    await act(async () => {})
    expect(seen.pb, '错误块里有换运行目录的出口').toBe(false)
    fail(b, { code: 'no_worker_python', module: '', dependencyRepair: null, error: literal('出错') })
    await act(async () => {})
    expect(seen.pb, '环境类的出口在属性栏').toBe(false)
    await act(async () => probeRoot.unmount())
  })

  it('同组里脚本或调用栈与卡上那张不同的图：属性栏照旧显示它自己的详情', async () => {
    const seen: Record<string, boolean> = {}
    const Probe = ({ id }: { id: string }) => {
      seen[id] = useFailureCardCovers(id)
      return null
    }
    const a = panel('pa', 'Fig_a.pdf')
    const b = panel('pb', 'Fig_b.pdf')
    seed(a, b)
    const probeRoot = createRoot(document.createElement('div'))
    await act(async () => probeRoot.render(<><Probe id="pa" /><Probe id="pb" /></>))
    const same = { code: 'script_error', module: '', dependencyRepair: null, error: literal('出错') }
    fail(a, { ...same, traceback: 'line 1' })
    fail(b, { ...same, traceback: 'line 1' })
    await act(async () => {})
    expect(q('[data-render-failure-card]')!.getAttribute('data-failure-count'), '两张并成一组').toBe('2')
    expect(seen).toEqual({ pa: true, pb: true })
    fail(a, { ...same, traceback: 'line 9' })
    await act(async () => {})
    expect(Object.values(seen).filter(Boolean), '只有卡上说的那张让位').toHaveLength(1)
    await act(async () => probeRoot.unmount())
  })

  it('没装这张卡的应用（试用版、MCP 内嵌画布）里，属性栏不让位：失败与重试只有它能说', async () => {
    let covers: boolean | undefined
    const Probe = () => {
      covers = useFailureCardCovers('pb')
      return null
    }
    const b = panel('pb', 'Fig_b.pdf')
    seed(b)
    const probeRoot = createRoot(document.createElement('div'))
    await act(async () => probeRoot.render(<Probe />))
    fail(b, { code: 'script_error', module: '', dependencyRepair: null, error: literal('出错') })
    await act(async () => {})
    expect(covers, '卡在场').toBe(true)
    await act(async () => root.render(null))
    expect(covers, '失败组还在，卡没装').toBe(false)
    await act(async () => probeRoot.unmount())
  })

  it('「查看详情」选中那张图（右侧属性栏的入口）：环境类失败它是主按钮', async () => {
    const b = panel('pb', 'Fig_b.pdf')
    seed(b)
    fail(b, { code: 'no_worker_python', module: '', dependencyRepair: null, error: literal('出错') })
    await act(async () => {})
    await click(q('[data-render-failure-primary]'))
    expect(useSelectionStore.getState().ids).toEqual(['pb'])
  })

  it('来源采用失败 / 背景可见性确认不是失败卡的事', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    seed(a)
    fail(a, { code: 'artifact_source_unavailable', module: '', dependencyRepair: null })
    await act(async () => {})
    expect(card()).toBeNull()
    fail(a, { code: 'x', module: '', dependencyRepair: null, error: msg('artifact.backgroundVisibilityRequired', undefined, 'workspace') })
    await act(async () => {})
    expect(card()).toBeNull()
  })

  it('有模态对话框开着时不画卡（状态不丢，关掉后回来）；反馈卡在场时让位', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    seed(a)
    fail(a)
    await act(async () => {})
    expect(card()).not.toBeNull()
    act(() => useDialogLayerStore.setState({ open: 1 }))
    await act(async () => {
      vi.advanceTimersByTime(500)
    })
    expect(card()).toBeNull()
    act(() => useDialogLayerStore.setState({ open: 0 }))
    await act(async () => {})
    expect(card()).not.toBeNull()
  })

  it('复制详情带标题 + 原因 + 回溯', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    const b = panel('pb', 'Fig_b.pdf')
    seed(b)
    fail(b, { code: 'script_error', module: '', dependencyRepair: null, error: literal('出错了'), traceback: 'Traceback X' })
    await act(async () => {})
    await click(q('[data-copy-details]'))
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('出错了'))
    expect(writeText).toHaveBeenCalledWith(expect.stringContaining('Traceback X'))
  })
})

describe('其他出口：同属性栏错误块一样，不用先选图', () => {
  it('次按钮「重试渲染」把同一原因的每张图都重排', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    const b = panel('pb', 'Fig_b.pdf')
    seed(a, b)
    fail(a, { code: 'script_error', module: '', dependencyRepair: null, error: literal('出错') })
    fail(b, { code: 'script_error', module: '', dependencyRepair: null, error: literal('出错') })
    await act(async () => {})
    expect(card()!.getAttribute('data-failure-action')).toBe('ai')
    expect(useSelectionStore.getState().ids).toEqual([])
    await click(q('[data-render-failure-secondary]'))
    for (const p of [a, b]) expect(scheduled).toContain(p.id)
  })

  it('先选运行目录 / 找不到数据：主按钮是属性栏同一颗，交给 envStore 同一个入口', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    seed(a)
    const confirmation = { script: 'figs.py', source: 'runtime' } as never
    fail(a, { code: 'workdir_confirmation_required', module: '', dependencyRepair: null, error: literal('先选运行目录'), confirmation })
    await act(async () => {})
    expect(card()!.getAttribute('data-failure-action')).toBe('workdir')
    expect(q('[data-render-failure-primary]')!.textContent).toBe(t('engine.workdirChooseButton', { ns: 'errors' }))
    const spy = vi.fn()
    const prev = useEnvStore.getState().requestWorkdirConfirmation
    useEnvStore.setState({ requestWorkdirConfirmation: spy })
    await click(q('[data-render-failure-primary]'))
    useEnvStore.setState({ requestWorkdirConfirmation: prev })
    expect(spy).toHaveBeenCalledWith(confirmation, expect.anything())
  })

  it('脚本自己报错、准备会话里还没有失败运行：点「让 AI 修复」按现有的「打开并运行」入口跑一次，不用先选图', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    seed(a)
    fail(a, { code: 'script_error', module: '', dependencyRepair: null, error: literal('出错') })
    await act(async () => {})
    const open = vi.fn(async () => {})
    const prev = useProjectPreparationStore.getState().open
    useProjectPreparationStore.setState({ open: open as never })
    expect(useSelectionStore.getState().ids).toEqual([])
    await click(q('[data-render-failure-primary]'))
    useProjectPreparationStore.setState({ open: prev })
    expect(open).toHaveBeenCalledWith(scriptTarget('figs.py'), { show: true, run: true })
    expect(q('[data-render-failure-secondary]')!.textContent).toBe(t('element.retryRender', { ns: 'inspector' }))
    expect(q('[data-render-failure-secondary]')!.textContent).not.toBe(t('renderFailure.viewDetails', { ns: 'workspace' }))
  })

  it('准备会话已给出「让 AI 修复」：主按钮同一个入口、同一条件', async () => {
    const a = panel('pa', 'Fig_a.pdf')
    seed(a)
    const key = keyOfTarget(scriptTarget('figs.py'))
    useProjectPreparationStore.setState({
      entries: {
        [key]: {
          key,
          report: { session_id: 's1', outcome: { kind: 'failed' }, remedy: { kind: 'ai_fix' }, provider: { attempt_id: 'at1' } },
        },
      } as never,
    })
    fail(a, { code: 'script_error', module: '', dependencyRepair: null, error: literal('出错') })
    await act(async () => {})
    expect(card()!.getAttribute('data-failure-action')).toBe('ai')
    expect(q('[data-render-failure-primary]')!.textContent).toBe(t('prep.btn.aiFix', { ns: 'workspace' }))
    useProjectPreparationStore.setState({ entries: {} })
  })
})
