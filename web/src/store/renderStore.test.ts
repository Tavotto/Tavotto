/**
 * 渲染态按「文件 + 变体」分键（Phase F）。
 *
 * 关键约定三条：同一文件的不同 overrides 各存各的；SVG 与 manifest 来自
 * **同一次响应**（inline_svg，不再第二跳 GET）；自己那份还没画出来时
 * 退回该文件最近画好的那张，而不是让画布闪回磁盘原图。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { EngineRenderOptions, Manifest } from '@/lib/api'
import {
  captureThumbSources,
  exactPanelManifest,
  panelDisplayView,
  panelRender,
  renderKey,
  renderFailureOwner,
  renderKeyOf,
  settleRenderFailureToast,
  useRenderStore,
} from './renderStore'
import { msg } from '@/i18n'
import { currentProjectId } from '@/lib/session'
import { useUiStore } from '@/store/uiStore'
import { EDITOR_SVG_HARD_LIMIT_BYTES } from '@/lib/previewBudget'
import type { PanelObject } from '@/types/document'

const engineRender = vi.fn()
const enginePreviewPngSnapshotMock = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  engineRender: (id: string, patches: unknown[], opts?: EngineRenderOptions) =>
    engineRender(id, patches, opts),
  enginePreviewPngSnapshot: (...args: unknown[]) => enginePreviewPngSnapshotMock(...args),
}))

const manifest = (stem: string): Manifest =>
  ({ stem, size_mm: [80, 60], elements: [] }) as unknown as Manifest

const panel = (id: string, fileId: string, overrides: unknown[] = []): PanelObject =>
  ({
    id,
    type: 'panel',
    x: 0,
    y: 0,
    w: 40,
    h: 30,
    fileId,
    fileKind: 'pdf',
    nativeW: 40,
    nativeH: 30,
    script: 'fig.py',
    overrides,
  }) as unknown as PanelObject

beforeEach(() => {
  engineRender.mockReset()
  useRenderStore.getState().clear()
})

describe('二道闸：超大 SVG 不进 store（ADR 0022）', () => {
  it('后端说 raster 时不存 svg，但 manifest / status 照常', async () => {
    const p = panel('a', 'Fig1.pdf')
    engineRender.mockResolvedValue({
      rev: 1,
      manifest: manifest('Fig1'),
      warnings: [],
      preview: {
        mode: 'raster',
        reason: 'svg_hard_limit',
        svg_bytes: 126_132_735,
        rasterized_artist_count: 0,
      },
    })
    await useRenderStore.getState().render('Fig1.pdf', [])

    const entry = useRenderStore.getState().get(renderKeyOf(p))
    // **不是渲染失败**：manifest 在，状态是 ready，只是没有矢量图
    expect(entry.status).toBe('ready')
    expect(entry.manifest).not.toBeNull()
    expect(entry.svg).toBeNull()
    expect(entry.preview.mode).toBe('raster')
  })

  it('后端异常地给了一份超大 svg：当场丢掉，绝不 prepareSvg 后存进来', async () => {
    engineRender.mockResolvedValue({
      rev: 1,
      manifest: manifest('Fig1'),
      warnings: [],
      // 老后端 / 绕过了闸的后端：没有 preview 字段，svg 却大得离谱
      svg: `<svg>${'x'.repeat(EDITOR_SVG_HARD_LIMIT_BYTES)}</svg>`,
    })
    await useRenderStore.getState().render('Fig1.pdf', [])

    const entry = useRenderStore.getState().get(renderKey('Fig1.pdf', []))
    expect(entry.svg).toBeNull()
    expect(entry.preview.mode).toBe('raster')
    expect(entry.preview.reason).toBe('fallback')
  })

  it('raster 之后再画成矢量：svg 回得来（这道闸不是单向门）', async () => {
    engineRender.mockResolvedValue({
      rev: 1,
      manifest: manifest('Fig1'),
      warnings: [],
      preview: {
        mode: 'raster',
        reason: 'svg_hard_limit',
        svg_bytes: 1e8,
        rasterized_artist_count: 0,
      },
    })
    await useRenderStore.getState().render('Fig1.pdf', [])
    engineRender.mockResolvedValue({
      rev: 2,
      manifest: manifest('Fig1'),
      warnings: [],
      svg: '<svg id="back"/>',
    })
    await useRenderStore.getState().render('Fig1.pdf', [])

    const entry = useRenderStore.getState().get(renderKey('Fig1.pdf', []))
    expect(entry.svg).toContain('id="back"')
    expect(entry.preview.mode).toBe('vector')
  })
})

describe('失败 toast：本变体落定之后再问一次（Codex #710 第四轮）', () => {
  it('SSE 的 render.done 先于响应到：那一刻撤不掉，响应回来、busy 松开后撤掉', async () => {
    useUiStore.getState().setStatus(msg('status.renderFailed', { name: 'Fig1' }, 'workspace'), 'error', {
      owner: renderFailureOwner(currentProjectId(), 'Fig1.pdf'),
    })
    let resolve: (v: unknown) => void = () => {}
    engineRender.mockReturnValue(new Promise((r) => (resolve = r)))
    const pending = useRenderStore.getState().render('Fig1.pdf', [])
    settleRenderFailureToast(currentProjectId(), 'Fig1.pdf') // SSE 的 done 先到
    expect(useUiStore.getState().statusTone).toBe('error')
    resolve({ rev: 1, manifest: manifest('Fig1'), warnings: [] })
    await pending
    expect(useUiStore.getState().status).toBeNull()
  })
})

describe('变体键', () => {
  it('同文件不同 overrides 是不同的键，相同 overrides 是同一个键', () => {
    const a = panel('a', 'Fig1.pdf', [{ gid: 'g', prop: 'color', value: '#f00' }])
    const b = panel('b', 'Fig1.pdf', [{ gid: 'g', prop: 'color', value: '#00f' }])
    const c = panel('c', 'Fig1.pdf', [{ gid: 'g', prop: 'color', value: '#f00' }])
    expect(renderKeyOf(a)).not.toBe(renderKeyOf(b))
    expect(renderKeyOf(a)).toBe(renderKeyOf(c))
  })

  it('文件名里带空格也不会撞键（变体串必然以 [ 开头）', () => {
    expect(renderKey('my figs/a [1].pdf', [])).not.toBe(renderKey('my figs/a', [1, []]))
  })
})

describe('render：SVG 与 manifest 同一次响应', () => {
  it('inline 回来的 SVG 直接入库（去掉 width/height 铺满容器）', async () => {
    engineRender.mockResolvedValue({
      rev: 3,
      manifest: manifest('Fig1'),
      svg: '<svg width="216pt" height="144pt" viewBox="0 0 216 144"><g/></svg>',
    })

    await useRenderStore.getState().render('Fig1.pdf', [])

    const st = useRenderStore.getState().byKey[renderKey('Fig1.pdf', [])]
    expect(st.rev).toBe(3)
    expect(st.svg).toContain('preserveAspectRatio="none"')
    expect(st.svg).not.toContain('width="216pt"')
    // 一次请求拿齐，不再有第二跳
    expect(engineRender).toHaveBeenCalledTimes(1)
  })

  it('两个变体各存各的，互不覆盖', async () => {
    const v1 = [{ gid: 'g', prop: 'text', value: 'A' }]
    const v2 = [{ gid: 'g', prop: 'text', value: 'B' }]
    engineRender.mockImplementation(async (_id: string, patches: { value: string }[]) => ({
      rev: 1,
      manifest: manifest(`Fig1-${patches[0].value}`),
      svg: `<svg>${patches[0].value}</svg>`,
    }))

    await useRenderStore.getState().render('Fig1.pdf', v1)
    await useRenderStore.getState().render('Fig1.pdf', v2)

    const { byKey } = useRenderStore.getState()
    expect(byKey[renderKey('Fig1.pdf', v1)].manifest?.stem).toBe('Fig1-A')
    expect(byKey[renderKey('Fig1.pdf', v2)].manifest?.stem).toBe('Fig1-B')
  })

  it('降质渲染把 preview_dpi 带下去并记在条目上', async () => {
    engineRender.mockResolvedValue({ rev: 1, manifest: manifest('Fig1'), svg: '<svg/>' })
    await useRenderStore.getState().render('Fig1.pdf', [], 100)
    expect(engineRender.mock.calls[0][2]).toMatchObject({ previewDpi: 100 })
    expect(useRenderStore.getState().byKey[renderKey('Fig1.pdf', [])].previewDpi).toBe(100)

    await useRenderStore.getState().render('Fig1.pdf', [])
    expect(useRenderStore.getState().byKey[renderKey('Fig1.pdf', [])].previewDpi).toBeNull()
  })
})

describe('panelRender：新变体还没画出来时接着显示上一张', () => {
  it('自己那份没有 manifest 就退回该文件最近画好的那份', async () => {
    engineRender.mockResolvedValue({ rev: 2, manifest: manifest('Fig1'), svg: '<svg>old</svg>' })
    await useRenderStore.getState().render('Fig1.pdf', [])

    // 用户刚改了一个值：新变体只有排期，还没有图
    const next = panel('a', 'Fig1.pdf', [{ gid: 'g', prop: 'text', value: 'new' }])
    useRenderStore.getState().patch(renderKeyOf(next), {
      fileId: 'Fig1.pdf',
      wantPatches: JSON.stringify(next.overrides),
      status: 'rendering',
    })

    const view = panelRender(useRenderStore.getState(), next)
    expect(view?.manifest?.stem).toBe('Fig1')          // 上一张还在
    expect(view?.svg).toContain('old')
    expect(view?.status).toBe('rendering')             // 状态仍是自己的
  })

  it('自己那份画好之后就是 store 里那个对象（引用稳定）', async () => {
    engineRender.mockResolvedValue({ rev: 1, manifest: manifest('Fig1'), svg: '<svg/>' })
    await useRenderStore.getState().render('Fig1.pdf', [])
    const p = panel('a', 'Fig1.pdf', [])
    const st = useRenderStore.getState()
    expect(panelRender(st, p)).toBe(st.byKey[renderKeyOf(p)])
  })
})

describe('building：文件级的构建提示不写进变体条目', () => {
  it('置位/清除都只动 building 表', () => {
    const store = useRenderStore.getState()
    store.patch(renderKey('Fig1.pdf', []), { fileId: 'Fig1.pdf', status: 'ready' })
    store.noteBuilding('Fig1.pdf', { cold: true, cost: 'heavy' })

    let s = useRenderStore.getState()
    expect(s.building['Fig1.pdf']).toEqual({ cold: true, cost: 'heavy', phase: 'rendering', startedAt: expect.any(Number) })
    // 另一个副本的条目没被盖成「渲染中」——那样它会永远转圈（没人来收）
    expect(s.byKey[renderKey('Fig1.pdf', [])].status).toBe('ready')

    store.noteBuilding('Fig1.pdf', null)
    s = useRenderStore.getState()
    expect(s.building['Fig1.pdf']).toBeUndefined()
  })
})

describe('building：SSE 终局事件丢了也不会一直挂着「首次构建中」', () => {
  const ok = () => ({ rev: 1, manifest: manifest('Fig1'), warnings: [], preview: { mode: 'vector' } })

  it('渲染响应回来、没有 render.done：响应落定时撤掉文件级 building', async () => {
    const store = useRenderStore.getState()
    // render.started（cold）到了，render.done 没到（事件流被缓冲 / 断线 / 队列满）
    store.noteBuilding('Fig1.pdf', { cold: true, cost: '' })
    engineRender.mockResolvedValue(ok())
    await store.render('Fig1.pdf', [])
    expect(useRenderStore.getState().building['Fig1.pdf']).toBeUndefined()
  })

  it('渲染失败、没有 render.failed：同样撤掉', async () => {
    const store = useRenderStore.getState()
    store.noteBuilding('Fig1.pdf', { cold: true, cost: '' })
    engineRender.mockRejectedValue(new Error('boom'))
    await store.render('Fig1.pdf', [])
    expect(useRenderStore.getState().building['Fig1.pdf']).toBeUndefined()
  })

  it('同一文件另一个变体还在渲染：先落定的那个不撤（文件级提示仍有人在等）', async () => {
    const store = useRenderStore.getState()
    let release: (v: unknown) => void = () => {}
    engineRender.mockImplementationOnce(() => new Promise((r) => { release = r }))
    engineRender.mockResolvedValueOnce(ok())
    const slow = store.render('Fig1.pdf', [{ gid: 'a', prop: 'x', value: 1 }] as never)
    store.noteBuilding('Fig1.pdf', { cold: true, cost: '' })
    await store.render('Fig1.pdf', [])
    expect(useRenderStore.getState().building['Fig1.pdf']).toBeDefined()
    release(ok())
    await slow
    expect(useRenderStore.getState().building['Fig1.pdf']).toBeUndefined()
  })
})

describe('首开确认（U03）：失败路径把后端的「需要输入」交给 envStore，但只交给发请求时那个项目', () => {
  const confirmation = () => ({
    kind: 'workdir' as const,
    code: 'workdir_confirmation_required' as const,
    script: 'scripts/entry.py',
    reason: 'project_root_evidence' as const,
    recommended: 'project_root' as const,
    options: [],
    conflicts: [],
    reads: ['data/points.csv'],
  })

  it('同一个项目：载荷交给 envStore，也留在渲染条目上', async () => {
    const { EngineError } = await import('@/lib/api')
    const { useEnvStore } = await import('@/store/envStore')
    const { setCurrentProjectId } = await import('@/lib/session')
    useEnvStore.setState({ workdirConfirmation: null })
    setCurrentProjectId('proj-a')
    try {
      engineRender.mockRejectedValue(
        new EngineError('要先选目录', '', 'workdir_confirmation_required', '', undefined, undefined, {
          confirmation: confirmation(),
        }),
      )
      await useRenderStore.getState().render('Fig1.pdf', [])
      const entry = useRenderStore.getState().get(renderKeyOf(panel('a', 'Fig1.pdf')))
      expect(entry.status).toBe('error')
      expect(entry.code).toBe('workdir_confirmation_required')
      expect(entry.confirmation).toEqual(confirmation())
      expect(useEnvStore.getState().workdirConfirmation).toEqual(confirmation())
    } finally {
      setCurrentProjectId(null)
      useEnvStore.setState({ workdirConfirmation: null })
    }
  })

  it('在途中切了项目：A 的失败回来时不把 A 的问题弹到 B 上（Codex #456 P1）', async () => {
    const { EngineError } = await import('@/lib/api')
    const { useEnvStore } = await import('@/store/envStore')
    const { setCurrentProjectId } = await import('@/lib/session')
    useEnvStore.setState({ workdirConfirmation: null })
    setCurrentProjectId('proj-a')
    try {
      let reject!: (e: unknown) => void
      engineRender.mockImplementation(
        () =>
          new Promise((_, rej) => {
            reject = rej
          }),
      )
      const pending = useRenderStore.getState().render('Fig1.pdf', [])
      await Promise.resolve()
      setCurrentProjectId('proj-b') // 用户切到了 B
      reject(
        new EngineError('要先选目录', '', 'workdir_confirmation_required', '', undefined, undefined, {
          confirmation: confirmation(),
        }),
      )
      await pending
      expect(useEnvStore.getState().workdirConfirmation).toBeNull()
    } finally {
      setCurrentProjectId(null)
      useEnvStore.setState({ workdirConfirmation: null })
    }
  })
})

describe('native 图与文档不一致（Codex #549 第八轮）：文件级，按响应顺序记', () => {
  const ok = (unrestored?: number) => ({
    rev: 1,
    manifest: manifest('Fig1'),
    warnings: [],
    ...(unrestored === undefined ? {} : { unrestored }),
  })
  const ID = 'runtime:fig.py#Fig1'

  it('unrestored > 0 置位；同一份列表重渲染干净（0）后自动解除', async () => {
    engineRender.mockResolvedValue(ok(2))
    await useRenderStore.getState().render(ID, [])
    expect(useRenderStore.getState().inconsistent[ID]).toBe(true)
    engineRender.mockResolvedValue(ok(0))
    await useRenderStore.getState().render(ID, [{ gid: 'g', prop: 'p', value: 1 }])
    expect(useRenderStore.getState().inconsistent[ID]).toBe(false)
  })

  it('老后端不给 unrestored：按 0 读，不挂标记', async () => {
    engineRender.mockResolvedValue(ok())
    await useRenderStore.getState().render(ID, [])
    expect(useRenderStore.getState().inconsistent[ID]).toBe(false)
  })

  it('后端以 native_figure_inconsistent 拒绝换列表的渲染：同样置位，别的错误码不碰它', async () => {
    const { EngineError } = await import('@/lib/api')
    engineRender.mockRejectedValue(new EngineError('不一致', '', 'native_figure_inconsistent'))
    await useRenderStore.getState().render(ID, [])
    expect(useRenderStore.getState().inconsistent[ID]).toBe(true)
    useRenderStore.getState().clear()
    engineRender.mockRejectedValue(new EngineError('超时', '', 'native_relay_failed'))
    await useRenderStore.getState().render(ID, [])
    expect(useRenderStore.getState().inconsistent[ID]).toBeUndefined()
  })

  it('不按变体记：撤销落到早先画干净的变体（命中缓存、不发请求）时标记还在', async () => {
    engineRender.mockResolvedValue(ok(0))
    await useRenderStore.getState().render(ID, [])
    engineRender.mockResolvedValue(ok(1))
    await useRenderStore.getState().render(ID, [{ gid: 'g', prop: 'p', value: 1 }])
    // 早先那个变体的条目仍是干净的，但这张 Figure 的事实是「不一致」
    expect(useRenderStore.getState().get(renderKey(ID, [])).status).toBe('ready')
    expect(useRenderStore.getState().inconsistent[ID]).toBe(true)
  })

  it('reset / clear 清掉标记（重新运行原命令 = 新会话、新 Figure）', async () => {
    engineRender.mockResolvedValue(ok(1))
    await useRenderStore.getState().render(ID, [])
    useRenderStore.getState().reset(ID)
    expect(useRenderStore.getState().inconsistent[ID]).toBeUndefined()
  })
})

describe('渲染条件在途中变了（改指表，ADR 0106）：invalidateInflight 之前发出的回包丢弃', () => {
  it('旧条件的回包晚到：不清 stale、不当权威；请求被 abort；随后的同键渲染立刻发出', async () => {
    const p = panel('a', 'fig1.pdf')
    engineRender.mockResolvedValueOnce({ rev: 1, manifest: manifest('old'), svg: '<svg>old</svg>' })
    await useRenderStore.getState().render('fig1.pdf', [])
    let release: (v: unknown) => void = () => {}
    let signal: AbortSignal | undefined
    engineRender.mockImplementationOnce(
      (_id: string, _p: unknown[], opts?: EngineRenderOptions) =>
        new Promise((res) => {
          signal = opts?.signal
          release = res
        }),
    )
    const inFlight = useRenderStore.getState().render('fig1.pdf', [])
    await Promise.resolve()

    useRenderStore.getState().invalidateInflight()
    useRenderStore.getState().markStale(['fig1.pdf'])
    expect(signal?.aborted).toBe(true)
    release({ rev: 2, manifest: manifest('stale-rule'), svg: '<svg>stale-rule</svg>' })
    await inFlight

    const after = useRenderStore.getState().get(renderKeyOf(p))
    expect(after.stale).toBe(true)
    expect(after.svg ?? '').not.toContain('stale-rule')
    expect(exactPanelManifest(useRenderStore.getState(), p)).toBeNull()

    // 同步器按新条件重排：同键的新请求不排在死掉的旧槽位后面，当场发出
    engineRender.mockResolvedValueOnce({ rev: 3, manifest: manifest('new'), svg: '<svg>new</svg>' })
    await useRenderStore.getState().render('fig1.pdf', [])
    expect(engineRender).toHaveBeenCalledTimes(3)
    const fresh = useRenderStore.getState().get(renderKeyOf(p))
    expect(fresh.stale).toBe(false)
    expect(fresh.svg).toContain('new')
  })
})

describe('后端说这一版按旧改指表画的（input_remap_changed，ADR 0106 §五）', () => {
  it('不留错误块：标 stale，同步器按新表重排', async () => {
    const { EngineError } = await import('@/lib/api')
    const p = panel('a', 'fig1.pdf')
    engineRender.mockRejectedValueOnce(new EngineError('改指表已变', '', 'input_remap_changed'))
    await useRenderStore.getState().render('fig1.pdf', [])
    const entry = useRenderStore.getState().get(renderKeyOf(p))
    expect(entry.status).not.toBe('error')
    expect(entry.error).toBeNull()
    expect(entry.stale).toBe(true)
    expect(entry.lastPatches).toBeNull()
  })
})

describe('项目代际（STATE-06）：clear() 之前发出的渲染，回包不落进换过之后的项目', () => {
  /** 挂起下一次 engineRender，返回它的 resolve / reject 两个把手 */
  const holdNextRender = () => {
    const h: { resolve: (v: unknown) => void; reject: (e: unknown) => void } = {
      resolve: () => {},
      reject: () => {},
    }
    engineRender.mockImplementationOnce(
      () =>
        new Promise((res, rej) => {
          h.resolve = res
          h.reject = rej
        }),
    )
    return h
  }
  const ok = (stem: string) => ({ rev: 7, manifest: manifest(stem), svg: `<svg>${stem}</svg>` })
  // 两个项目里都有一张叫 fig1.pdf 的图、面板都没有 override：变体键完全相同
  const b = panel('pB', 'fig1.pdf')

  it('同键的异项目渲染不喂给正文归属项目的显示（SVG 与退路同口径）', () => {
    const p = panel('pA', 'fig1.pdf')
    useRenderStore.getState().patch(renderKeyOf(p), {
      fileId: 'fig1.pdf', rev: 3, status: 'ready', manifest: manifest('B-fig1'), svg: '<svg>B</svg>',
      lastPatches: JSON.stringify(p.overrides), projectId: 'proj-b',
    })
    const st = useRenderStore.getState()
    // 不按项目筛：同键的 B 渲染就是它（这正是要挡的那一格）
    expect(panelRender(st, p)?.svg).toContain('B')
    // 正文属于 A：只收 A 的渲染，B 的同名文件不能冒充
    expect(panelRender(st, p, 'proj-a')).toBeUndefined()
    expect(panelDisplayView(st, p, 'proj-a').kind).toBe('empty')
  })

  it('A 的成功回包在切到 B 之后才到：B 的 byKey / latest / 几何权威里都没有它', async () => {
    const a = holdNextRender()
    const pendingA = useRenderStore.getState().render('fig1.pdf', [])
    await Promise.resolve()
    useRenderStore.getState().clear() // resetForNewProject() 做的正是这一句

    a.resolve(ok('A-fig1'))
    await pendingA

    const st = useRenderStore.getState()
    expect(st.byKey[renderKeyOf(b)]).toBeUndefined()
    expect(st.latest['fig1.pdf']).toBeUndefined()
    expect(st.recent['fig1.pdf']).toBeUndefined()
    expect(exactPanelManifest(st, b)).toBeNull()
    expect(panelDisplayView(st, b)?.kind).toBe('empty')
  })

  it('B 自己的同键渲染先回来、A 的旧回包后到：B 的几何权威不被覆盖', async () => {
    const a = holdNextRender()
    const pendingA = useRenderStore.getState().render('fig1.pdf', [])
    await Promise.resolve()
    useRenderStore.getState().clear()

    engineRender.mockResolvedValueOnce({ ...ok('B-fig1'), rev: 1 })
    await useRenderStore.getState().render('fig1.pdf', [])
    expect(exactPanelManifest(useRenderStore.getState(), b)?.stem).toBe('B-fig1')

    a.resolve(ok('A-fig1'))
    await pendingA
    const st = useRenderStore.getState()
    expect(exactPanelManifest(st, b)?.stem).toBe('B-fig1')
    expect(st.byKey[renderKeyOf(b)].rev).toBe(1)
    expect(st.byKey[renderKeyOf(b)].svg).toContain('B-fig1')
  })

  it('A → B → A 来回切：pj 又对上了，旧回包照样作废（只比 pj 挡不住这一条）', async () => {
    const { setCurrentProjectId } = await import('@/lib/session')
    setCurrentProjectId('proj-a')
    try {
      const a = holdNextRender()
      const pendingA = useRenderStore.getState().render('fig1.pdf', [])
      await Promise.resolve()
      setCurrentProjectId('proj-b')
      useRenderStore.getState().clear()
      setCurrentProjectId('proj-a')
      useRenderStore.getState().clear()

      a.resolve(ok('stale-A'))
      await pendingA
      expect(useRenderStore.getState().byKey[renderKeyOf(b)]).toBeUndefined()
      expect(useRenderStore.getState().latest['fig1.pdf']).toBeUndefined()
    } finally {
      setCurrentProjectId(null)
    }
  })

  it('A 的失败回包在切到 B 之后才到：B 里不出现 A 的错误块', async () => {
    const { EngineError } = await import('@/lib/api')
    const a = holdNextRender()
    const pendingA = useRenderStore.getState().render('fig1.pdf', [])
    await Promise.resolve()
    useRenderStore.getState().clear()

    a.reject(new EngineError('A 的脚本炸了', '', 'script_error', ''))
    await pendingA
    expect(useRenderStore.getState().byKey[renderKeyOf(b)]).toBeUndefined()
  })

  it('对照：没换项目时同一个挂起的回包照常入库（闸不是把所有迟到的都挡了）', async () => {
    const a = holdNextRender()
    const pendingA = useRenderStore.getState().render('fig1.pdf', [])
    await Promise.resolve()
    a.resolve(ok('A-fig1'))
    await pendingA
    const st = useRenderStore.getState()
    expect(st.byKey[renderKeyOf(b)].manifest?.stem).toBe('A-fig1')
    expect(st.latest['fig1.pdf']).toBe(renderKeyOf(b))
  })

  it('防抖窗口里换了项目：旧项目排下的那次到点也不发、不落进新项目（Codex #597 P2）', async () => {
    // 代际要在**排渲染那一刻**记下，不是到点发出那一刻——到点时 clear() 早换过代了，
    // 那时再取就是新项目的代，旧请求会带着新代际一路畅通地写进新项目
    const { requestRender } = await import('./renderScheduler')
    vi.useFakeTimers()
    try {
      requestRender(panel('pA', 'fig1.pdf'), 'defer')
      useRenderStore.getState().clear()
      engineRender.mockResolvedValue(ok('A-fig1'))
      await vi.advanceTimersByTimeAsync(1000)
      expect(engineRender).not.toHaveBeenCalled()
      expect(useRenderStore.getState().byKey[renderKeyOf(b)]).toBeUndefined()
      expect(useRenderStore.getState().latest['fig1.pdf']).toBeUndefined()
    } finally {
      vi.useRealTimers()
    }
  })

  it('对照：防抖窗口里没换项目，到点照常发出并入库', async () => {
    const { requestRender } = await import('./renderScheduler')
    vi.useFakeTimers()
    try {
      engineRender.mockResolvedValue(ok('A-fig1'))
      requestRender(panel('pA', 'fig1.pdf'), 'defer')
      await vi.advanceTimersByTimeAsync(1000)
      expect(engineRender).toHaveBeenCalledTimes(1)
      expect(useRenderStore.getState().byKey[renderKeyOf(b)].manifest?.stem).toBe('A-fig1')
    } finally {
      vi.useRealTimers()
    }
  })

  it('对照：没换项目时挂起的失败照常落成错误块', async () => {
    const { EngineError } = await import('@/lib/api')
    const a = holdNextRender()
    const pendingA = useRenderStore.getState().render('fig1.pdf', [])
    await Promise.resolve()
    a.reject(new EngineError('炸了', '', 'script_error', ''))
    await pendingA
    expect(useRenderStore.getState().byKey[renderKeyOf(b)].status).toBe('error')
  })
})

describe('后台（neighbour）补渲染的意图与暂缓（会话池自适应上限）', () => {
  it('前台请求不带 purpose 字段（老请求逐字节不变）；neighbour 才带', async () => {
    engineRender.mockResolvedValue({ rev: 1, manifest: manifest('Fig1'), svg: '<svg/>' })
    await useRenderStore.getState().render('Fig1.pdf', [])
    expect(engineRender.mock.calls[0][2]).not.toHaveProperty('purpose')
    await useRenderStore.getState().render('Fig2.pdf', [], undefined, undefined, undefined, undefined, 'neighbour')
    expect(engineRender.mock.calls[1][2]).toMatchObject({ purpose: 'neighbour' })
  })

  it('后端暂缓：不是失败——无错误块、状态回 idle、wantPatches 清掉并记下 deferredPatches', async () => {
    const { EngineError } = await import('@/lib/api')
    const { RENDER_DEFERRED_CODE } = await import('@/lib/renderPurpose')
    engineRender.mockRejectedValue(new EngineError('池已满', '', RENDER_DEFERRED_CODE, ''))
    const p = panel('a', 'Fig1.pdf')
    useRenderStore.getState().patch(renderKeyOf(p), { fileId: 'Fig1.pdf', wantPatches: '[]' })
    await useRenderStore.getState().render('Fig1.pdf', [], undefined, undefined, undefined, undefined, 'neighbour')
    const entry = useRenderStore.getState().get(renderKeyOf(p))
    expect(entry.status).toBe('idle')
    expect(entry.error).toBeNull()
    expect(entry.code).toBe('')
    expect(entry.wantPatches).toBeNull()
    expect(entry.deferredPatches).toBe('[]')
  })

  it('暂缓时有过一版：仍是 ready，旧画面（manifest / svg）原样保留', async () => {
    const { EngineError } = await import('@/lib/api')
    const { RENDER_DEFERRED_CODE } = await import('@/lib/renderPurpose')
    const p = panel('a', 'Fig1.pdf')
    engineRender.mockResolvedValueOnce({ rev: 1, manifest: manifest('Fig1'), svg: '<svg>old</svg>' })
    await useRenderStore.getState().render('Fig1.pdf', [])
    engineRender.mockRejectedValueOnce(new EngineError('池已满', '', RENDER_DEFERRED_CODE, ''))
    await useRenderStore.getState().render('Fig1.pdf', [], undefined, undefined, undefined, undefined, 'neighbour')
    const entry = useRenderStore.getState().get(renderKeyOf(p))
    expect(entry.status).toBe('ready')
    expect(entry.svg).toContain('old')
    expect(entry.manifest).not.toBeNull()
  })

  it('暂缓之后的成功渲染清掉 deferredPatches', async () => {
    const { EngineError } = await import('@/lib/api')
    const { RENDER_DEFERRED_CODE } = await import('@/lib/renderPurpose')
    const p = panel('a', 'Fig1.pdf')
    engineRender.mockRejectedValueOnce(new EngineError('池已满', '', RENDER_DEFERRED_CODE, ''))
    await useRenderStore.getState().render('Fig1.pdf', [], undefined, undefined, undefined, undefined, 'neighbour')
    engineRender.mockResolvedValueOnce({ rev: 1, manifest: manifest('Fig1'), svg: '<svg/>' })
    await useRenderStore.getState().render('Fig1.pdf', [])
    expect(useRenderStore.getState().get(renderKeyOf(p)).deferredPatches).toBeNull()
  })
})

describe('/2 计算图表的缩略图图源', () => {
  it('带来源附件时请求显式带 render_profile，不让后端默认 /1 出图', async () => {
    const p = {
      ...panel('thumb', 'fig1.svg'),
      fileKind: 'svg',
      chart: { model: {}, binding: {} },
      chartSource: { schema: 1, sourceId: 'fig1.svg', bytesSha256: 'a'.repeat(64), sizeBytes: 1, sceneDigest: 'd'.repeat(64) },
      chartFrame: { version: 1, renderProfile: 'native-manifest/2', originPt: [0, 0] },
    } as unknown as PanelObject
    enginePreviewPngSnapshotMock.mockResolvedValue({
      url: 'data:image/png;base64,AA==', manifest: manifest('Fig1'), chartRevision: 'rev-1',
    })
    const sources = captureThumbSources({ page: { w: 100, h: 100 }, objects: [p], guides: [] } as never, 'proj')
    await sources!.get('thumb')!.png
    expect(enginePreviewPngSnapshotMock).toHaveBeenCalledTimes(1)
    expect(enginePreviewPngSnapshotMock.mock.calls[0]?.[4]).toMatchObject({ render_profile: 'native-manifest/2' })
  })
})
