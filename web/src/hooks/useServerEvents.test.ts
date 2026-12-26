/**
 * SSE 事件 → 画布（Prompt 06 §六 / §七 / §九）。
 *
 * 这一份钉的是闭环里前端那一段：收到一条事件之后，素材清单、画布上已有面板
 * 的派生元数据、渲染缓存、图内编辑态、状态提示各自变成什么样。
 *
 * 直接驱动 `handleServerEvent`（与 `useEngineSync` 导出 `syncEngine` 同一条
 * 纪律）：经 EventSource 去测的话，测的是 jsdom 的 SSE 实现，而不是这里的判断。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchPanels: vi.fn(),
  engineRender: vi.fn(),
  // 渲染 hook 的用例要拿到它交给 SSE 订阅的两个回调（事件 / 重连）；其余用例直接驱动 `handleServerEvent`
  subscribeEvents: vi.fn(() => () => {}),
  refreshProject: vi.fn().mockResolvedValue({}),
  fetchRuntimeAssets: vi.fn().mockResolvedValue({ assets: [] }),
  fetchRegistry: vi.fn().mockResolvedValue({
    source: '', scripts: {}, candidates: [], conflicts: {}, all_scripts: [],
  }),
}))
vi.mock('@/lib/session', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/session')>()),
  currentProjectId: vi.fn(() => project),
}))

import {
  fetchPanels,
  fetchRegistry,
  fetchRuntimeAssets,
  refreshProject,
  engineRender,
  type PanelInfo,
  type ServerEvent,
} from '@/lib/api'
import type { CanvasData, PanelObject, ProjectDocument } from '@/types/document'
import { canvasToDoc } from '@/types/document'
import { resetAssetLoadBookkeeping, useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import {
  recoverAfterReconnect,
  refreshProjectNow,
  resetReconnectThrottle,
  startDocumentLoadSync,
  syncLoadedDocument,
} from '@/store/liveSync'
import { useScriptLibraryStore } from '@/store/scriptLibraryStore'
import { useProjectStore } from '@/store/projectStore'
import { useAiStore } from '@/store/aiStore'
import { useAgentConfirmStore } from '@/store/agentConfirmStore'
import { useEnvStore } from '@/store/envStore'
import { trackDirectRender, useRenderStore } from '@/store/renderStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { formatMessage, literal } from '@/i18n'
import { useProjectReadinessStore } from '@/store/projectReadinessStore'
import { useDiagSendStore } from '@/store/diagSendStore'
import { useDepRepairStore } from '@/store/depRepairStore'
import { act, createElement } from 'react'
import { createRoot } from 'react-dom/client'
import { subscribeEvents } from '@/lib/api'
import { handleServerEvent, reconcileInstalls, resetProjectErrorSeq, useServerEvents } from './useServerEvents'
import { forgetProjectCentering } from '@/test/forgetProjectCentering'

const mockPanels = vi.mocked(fetchPanels)
const mockRefresh = vi.mocked(refreshProject)

let project: string | null = 'p1'

const info = (id: string, over: Partial<PanelInfo> = {}): PanelInfo => ({
  id,
  name: id.replace(/\.[^.]+$/, ''),
  folder: '.',
  kind: 'pdf',
  native_w_mm: 80,
  native_h_mm: 60,
  mtime: 1,
  ...over,
})

const panels = (list: PanelInfo[]) => ({ figures_dir: '/figs', panels: list })

const panelObj = (id: string, fileId: string, over: Partial<PanelObject> = {}): PanelObject => ({
  id,
  type: 'panel',
  fileId,
  fileKind: 'pdf',
  nativeW: 80,
  nativeH: 60,
  overrides: [],
  x: 10, y: 20, w: 40, h: 30,
  ...over,
})

function seed(objects: PanelObject[]): void {
  const canvas: CanvasData = {
    id: 'c1', name: 'Fig 1', page: { w: 150, h: 100 }, objects, guides: [],
  }
  useDocumentStore.setState({
    doc: canvasToDoc(canvas),
    canvases: [canvas],
    activeCanvasId: 'c1',
    openTabs: ['c1'],
    canvasSessions: {},
    past: [], future: [], txn: null,
    dirty: false, saveState: 'clean',
    derivedSeq: 0,
    loadSeq: useDocumentStore.getState().loadSeq + 1,
  })
}

const ev = (raw: unknown): ServerEvent => raw as ServerEvent
const tick = async () => {
  for (let i = 0; i < 12; i++) await Promise.resolve()
}
const statusKey = () => useUiStore.getState().status?.key

beforeEach(() => {
  forgetProjectCentering()
  project = 'p1'
  mockPanels.mockReset()
  mockRefresh.mockReset().mockResolvedValue({} as never)
  resetAssetLoadBookkeeping()
  resetReconnectThrottle()
  useAssetStore.setState({ panels: [], byId: {}, loading: false, loaded: false, error: null })
  useProjectStore.setState({
    phase: 'open',
    project: { open: true, id: 'p1' },
    recent: [],
    opened: [],
  })
  useRenderStore.getState().clear()
  useSelectionStore.getState().set([])
  useUiStore.setState({
    status: null,
    statusTone: 'info',
    statusPassive: false,
    statusOwner: null,
    elementPanelId: null,
    selectedGids: [],
  })
  seed([])
})

describe('registry.changed', () => {
  for (const event of [
    { kind: 'registry.changed' as const, pj: 'p1', scripts: ['fig1.py'] },
    { kind: 'assets.changed' as const, pj: 'p1', ids: ['Fig1.pdf'], added: [], removed: [], changed: ['Fig1.pdf'] },
  ]) {
    it(`${event.kind} 在首次运行时素材请求中到达，合并补问后才交付最新结果`, async () => {
      const query = vi.mocked(fetchRuntimeAssets).mockClear()
      const store = useRuntimeAssetStore.getState()
      store.clear()
      mockPanels.mockResolvedValue(panels([]))
      const observed: string[] = []
      const stop = useRuntimeAssetStore.subscribe((s) => {
        if (s.assets) observed.push(...s.assets.map((a) => a.id))
      })
      try {
        query.mockResolvedValueOnce({ assets: [{ id: 'before' } as never] })
          .mockResolvedValueOnce({ assets: [{ id: 'after' } as never] })
        const loaded = store.loadAssets()
        for (let i = 0; i < 20; i++) handleServerEvent(ev(event))
        await loaded
        expect(query).toHaveBeenCalledTimes(2)
        expect(observed).not.toContain('before')
        expect(useRuntimeAssetStore.getState().assets?.[0].id).toBe('after')
        expect(useRuntimeAssetStore.getState().assetsLoading).toBe(false)
      } finally {
        stop()
        store.clear()
        query.mockReset().mockResolvedValue({ assets: [] })
        await tick()
      }
    })
  }

  it('首次请求在途时的真实变更共用一次补问，未打开过脚本区则不发请求', async () => {
    mockPanels.mockResolvedValue(panels([]))
    const query = vi.mocked(fetchRegistry).mockClear()
    const library = useScriptLibraryStore.getState()
    library.clear()
    try {
      const changed = () =>
        handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
      changed()
      await tick()
      expect(query).not.toHaveBeenCalled()
      const snapshot = { scripts: {}, candidates: [], conflicts: {}, all_scripts: [] }
      query.mockResolvedValueOnce({ ...snapshot, source: 'before' })
        .mockResolvedValueOnce({ ...snapshot, source: 'after' })
      const first = library.load()
      changed()
      changed()
      await first
      await tick()
      expect(query).toHaveBeenCalledTimes(2)
      expect(useScriptLibraryStore.getState().view?.source).toBe('after')
      expect(useScriptLibraryStore.getState().loading).toBe(false)
    } finally {
      library.clear()
    }
  })

  it('刷新素材并把画布上已有的面板原地升级', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: null })])
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf', { script: 'fig1.py' })]))

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
    await tick()

    expect(mockPanels).toHaveBeenCalledTimes(1)
    expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBe('fig1.py')
    expect(statusKey()).toBe('status.sourceLinked')
  })

  it('升级的面板转入引擎跟踪（下一轮同步会按新脚本重建）', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: null })])
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf', { script: 'fig1.py' })]))

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
    await tick()

    expect(useRenderStore.getState().tracked['Fig1.pdf']).toBe(true)
  })

  it('无差异时不弹提示', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: 'fig1.py' })])
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf', { script: 'fig1.py' })]))

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['other.py'] }))
    await tick()

    expect(statusKey()).toBeUndefined()
  })
})

describe('assets.changed', () => {
  it('刷新素材清单（mtime 换代 → 静态图片 URL 跟着换）', async () => {
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf', { mtime: 99 })]))

    handleServerEvent(
      ev({ kind: 'assets.changed', pj: 'p1', ids: ['Fig1.pdf'], added: [], removed: [], changed: ['Fig1.pdf'] }),
    )
    await tick()

    expect(useAssetStore.getState().byId['Fig1.pdf'].mtime).toBe(99)
  })

  it('删掉的素材不动文档对象', async () => {
    const o = panelObj('o1', 'Gone.pdf', { script: 'gone.py' })
    seed([o])
    mockPanels.mockResolvedValue(panels([]))

    handleServerEvent(
      ev({ kind: 'assets.changed', pj: 'p1', ids: ['Gone.pdf'], added: [], removed: ['Gone.pdf'], changed: [] }),
    )
    await tick()

    expect(useDocumentStore.getState().doc.objects[0]).toBe(o)
    expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBe('gone.py')
  })
})

describe('panel.file_changed', () => {
  it('既有行为不变：按 stem 找到面板、转入引擎跟踪、提示脚本已更新', async () => {
    seed([panelObj('o1', 'main_text_panels/Fig1.pdf', { script: 'fig1.py' })])
    mockPanels.mockResolvedValue(panels([info('main_text_panels/Fig1.pdf', { script: 'fig1.py' })]))

    handleServerEvent(
      ev({ kind: 'panel.file_changed', pj: 'p1', scripts: ['fig1.py'], stems: ['Fig1'] }),
    )

    // 重建**不等**素材刷新：markStale 是同步的
    expect(useRenderStore.getState().tracked['main_text_panels/Fig1.pdf']).toBe(true)
    expect(statusKey()).toBe('status.scriptChanged')
    await tick()
    expect(mockPanels).toHaveBeenCalledTimes(1)
  })

  describe('同脚本里两张图写同 stem 的不同文件（#1251）', () => {
    describe('事件直接带 files（不依赖素材清单）', () => {
      const seedTwo = () => {
        seed([
          panelObj('jia', 'panel.png', { script: 'f.py', fileKind: 'raster' }),
          panelObj('yi', 'panel.pdf', { script: 'f.py' }),
        ])
        useRenderStore.setState({ tracked: {} })
        mockPanels.mockResolvedValue(panels([]))
      }
      const tracked = () => Object.keys(useRenderStore.getState().tracked).sort()
      const fire = (extra: Record<string, unknown>) =>
        handleServerEvent(ev({ kind: 'panel.file_changed', pj: 'p1', scripts: ['f.py'], ...extra } as never))

      it('byId 为空也能精确标乙、不标甲：fileId 直接对 files', () => {
        seedTwo()
        expect(useAssetStore.getState().byId).toEqual({})
        fire({ stems: ['panel-2'], files: ['panel.pdf'] })
        expect(tracked()).toEqual(['panel.pdf'])
      })

      it('files 只有甲时只标甲，即使乙的文件名 stem 也是 panel', () => {
        seedTwo()
        fire({ stems: ['panel'], files: ['panel.png'] })
        expect(tracked()).toEqual(['panel.png'])
      })

      it('文档里只剩被矢量版让位隐藏的 PNG 面板：files 含它，照样标 stale（素材盘点不再列它也一样）', () => {
        seed([panelObj('jia', 'panel.png', { script: 'f.py', fileKind: 'raster' })])
        useRenderStore.setState({ tracked: {} })
        mockPanels.mockResolvedValue(panels([info('panel.pdf', { script: 'f.py' })])) // 清单里只有 pdf
        fire({ stems: ['panel'], files: ['panel.pdf', 'panel.png'] })
        expect(tracked()).toEqual(['panel.png'])
      })

      it('老事件没有 files：行为不变，按文件名 stem', () => {
        seedTwo()
        fire({ stems: ['panel'] })
        expect(tracked()).toEqual(['panel.pdf', 'panel.png'])
      })

      it('files 是空数组 = 后端算出「没有文件」：什么都不标（不退回按 stem 猜）', () => {
        seedTwo()
        fire({ stems: ['panel'], files: [] })
        expect(tracked()).toEqual([])
      })

      it('没有任何跨事件状态：A 项目的事件不会影响之后 B 项目的面板', () => {
        seedTwo()
        fire({ stems: ['panel-2'], files: ['panel.pdf'] })
        project = 'p2'
        seed([panelObj('b1', 'panel.pdf', { script: 'g.py' })])
        useRenderStore.setState({ tracked: {} })
        // 之后一次无关的刷新（assets.changed）不会拿 A 的旧事件去标 B 的面板
        handleServerEvent(
          ev({ kind: 'assets.changed', pj: 'p2', ids: [], added: [], removed: [], changed: [] }),
        )
        expect(tracked()).toEqual([])
      })
    })

    it('老后端（事件没有 files、面板清单没有 stem）：仍按文件名 stem，行为不变', () => {
      seed([panelObj('o1', 'Fig1.pdf', { script: 'f.py' })])
      useRenderStore.setState({ tracked: {} })
      mockPanels.mockResolvedValue(panels([]))
      handleServerEvent(ev({ kind: 'panel.file_changed', pj: 'p1', scripts: ['f.py'], stems: ['Fig1'] }))
      expect(Object.keys(useRenderStore.getState().tracked)).toEqual(['Fig1.pdf'])
    })
  })

  it('设置里的改写备份跟着重读：状态是按磁盘现算的，挂着旧的「恢复原脚本」点下去是整份覆盖', () => {
    mockPanels.mockResolvedValue(panels([]))
    const before = useEnvStore.getState().scriptBackupGeneration
    handleServerEvent(ev({ kind: 'panel.file_changed', pj: 'p1', scripts: ['fig1.py'], stems: [] }))
    expect(useEnvStore.getState().scriptBackupGeneration).toBe(before + 1)
  })

  it('当前文档里没有对应面板时照样刷新，不报错', async () => {
    mockPanels.mockResolvedValue(panels([]))
    handleServerEvent(ev({ kind: 'panel.file_changed', pj: 'p1', stems: ['Nobody'] }))
    await tick()
    expect(useUiStore.getState().statusTone).toBe('info')
    expect(mockPanels).toHaveBeenCalledTimes(1)
  })
})

describe('input_remap_changed（ADR 0106 §五）', () => {
  it('同项目的另一个窗口收到改指表换代：走同一个作废入口；别的项目的事件不理', () => {
    const calls: [number, string][] = []
    const real = useEnvStore.getState().onInputRemapChanged
    useEnvStore.setState({
      onInputRemapChanged: (generation: number, reason: string) => void calls.push([generation, reason]),
    } as never)
    try {
      handleServerEvent(ev({ kind: 'input_remap_changed', pj: 'p1', generation: 3, reason: 'added' }))
      handleServerEvent(ev({ kind: 'input_remap_changed', pj: 'p-other', generation: 1, reason: 'removed' }))
    } finally {
      useEnvStore.setState({ onInputRemapChanged: real })
    }
    expect(calls).toEqual([[3, 'added']])
  })
})

describe('一批事件', () => {
  it('registry.changed + assets.changed 合并成一次在途请求 + 一次补问，只写一次文档', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: null })])
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf', { script: 'fig1.py' })]))

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
    handleServerEvent(
      ev({ kind: 'assets.changed', pj: 'p1', ids: ['Fig1.pdf'], added: [], removed: [], changed: ['Fig1.pdf'] }),
    )
    await tick()

    // 一次在途 + 一次补问。**补问不是没合并**：第二条事件是在第一次请求发出
    // 之后到的，那份响应完全可能读目录读在它前面，把它原样还回去等于让这条
    // 事件的改动一直看不见。来几条事件都只补这一次（assetStore 那份用例）。
    expect(mockPanels).toHaveBeenCalledTimes(2)
    expect(statusKey()).toBe('status.sourceLinked')
    // 补问那一轮的同步是零差异，因此没有第二次写文档
    expect(useDocumentStore.getState().derivedSeq).toBe(1)
  })
})

describe('项目隔离', () => {
  it('pj 不是本标签页的项目：整条事件无视', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: null })])
    handleServerEvent(ev({ kind: 'registry.changed', pj: 'other', scripts: ['fig1.py'] }))
    await tick()

    expect(mockPanels).not.toHaveBeenCalled()
    expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBeNull()
  })

  it('切项目途中到达的旧事件：响应不落进新项目', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: null })])
    let release!: () => void
    mockPanels.mockReturnValue(
      new Promise((resolve) => {
        release = () => resolve(panels([info('Fig1.pdf', { script: 'fig1.py' })]))
      }),
    )

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
    project = 'p2' // 用户切了图库
    release()
    await tick()

    expect(useAssetStore.getState().panels).toEqual([])
    expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBeNull()
  })
})

describe('降级', () => {
  const enterEditing = () => {
    useUiStore.setState({ elementPanelId: 'o1', selectedGids: ['axes_0'] })
    useSelectionStore.getState().set(['o1'])
  }

  it('正在图内编辑的面板失去脚本：退回画布，画布选择保留', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: 'fig1.py', overrides: [{ gid: 'axes_0', prop: 'title', value: 'x' }] })])
    enterEditing()
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf')]))

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
    await tick()

    expect(useUiStore.getState().elementPanelId).toBeNull()
    expect(useUiStore.getState().selectedGids).toEqual([])
    expect(useSelectionStore.getState().ids).toEqual(['o1'])
    expect(statusKey()).toBe('status.sourceLostEditing')
    expect(useUiStore.getState().statusTone).toBe('error')
  })

  describe('「重新关联脚本」按钮', () => {
    const lose = async () => {
      seed([panelObj('o1', 'Fig1.pdf', { script: 'fig1.py' })])
      enterEditing()
      mockPanels.mockResolvedValue(panels([info('Fig1.pdf')]))
      handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
      await tick()
    }
    const readiness = () => useProjectReadinessStore.getState()
    beforeEach(() => { useUiStore.setState({ registryOpen: false }); readiness().closeCenter() })

    it('提示带「重新关联脚本」，点下去打开项目接入状态并聚焦这张图，提示收掉', async () => {
      await lose()
      expect(formatMessage(useUiStore.getState().statusAction?.label ?? null)).toBe('重新关联脚本')
      useUiStore.getState().statusAction!.run()
      expect(useUiStore.getState().registryOpen).toBe(true)
      expect(readiness().focusId).toBe('Fig1.pdf')
      expect(useUiStore.getState().status).toBeNull()
    })

    it('点的时候已换了项目：只收提示，不打开别的项目的接入状态', async () => {
      await lose()
      const click = useUiStore.getState().statusAction!
      project = 'p2'
      click.run()
      expect(useUiStore.getState().registryOpen).toBe(false)
      expect(useUiStore.getState().status).toBeNull()
    })

    it('点的时候这张图已不在文档里：只收提示', async () => {
      await lose()
      const click = useUiStore.getState().statusAction!
      useDocumentStore.getState().commit(literal('删'), (d) => { d.objects = [] })
      click.run()
      expect(useUiStore.getState().registryOpen).toBe(false)
    })
  })

  it('overrides 与排版一个都不删', async () => {
    const overrides = [{ gid: 'axes_0', prop: 'title', value: 'x' }]
    seed([panelObj('o1', 'Fig1.pdf', { script: 'fig1.py', overrides, x: 11, y: 22 })])
    enterEditing()
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf')]))

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
    await tick()

    const o = useDocumentStore.getState().doc.objects[0] as PanelObject
    expect(o.overrides).toEqual(overrides)
    expect([o.x, o.y]).toEqual([11, 22])
  })

  it('失效的 manifest / 渲染缓存跟着清掉——否则界面还显示"可编辑"', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: 'fig1.py' })])
    useRenderStore.setState({
      tracked: { 'Fig1.pdf': true },
      latest: { 'Fig1.pdf': 'Fig1.pdf#0' },
    })
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf')]))

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
    await tick()

    expect(useRenderStore.getState().tracked['Fig1.pdf']).toBeUndefined()
    expect(useRenderStore.getState().latest['Fig1.pdf']).toBeUndefined()
  })

  it('没在编辑那张图时用较轻的提示，不打断当前工作', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: 'fig1.py' })])
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf')]))

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
    await tick()

    expect(statusKey()).toBe('status.sourceLost')
    expect(useUiStore.getState().elementPanelId).toBeNull()
  })

  it('同一批里既有升级又有降级时，说的是**失去**的那件事', async () => {
    // 得而复失里，用户必须知道的是"失"：得到的那份下次双击自然会发现，
    // 失去的那份不说就变成"点进去什么都没有"
    seed([
      panelObj('o1', 'A.pdf', { script: null }),
      panelObj('o2', 'B.pdf', { script: 'b.py' }),
    ])
    mockPanels.mockResolvedValue(panels([info('A.pdf', { script: 'a.py' }), info('B.pdf')]))

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['a.py', 'b.py'] }))
    await tick()

    expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBe('a.py')
    expect((useDocumentStore.getState().doc.objects[1] as PanelObject).script).toBeNull()
    expect(statusKey()).toBe('status.sourceLost')
  })

  it('升级不会自动把用户拽进图内编辑', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: null })])
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf', { script: 'fig1.py' })]))

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
    await tick()

    expect(useUiStore.getState().elementPanelId).toBeNull()
  })
})

describe('刷新失败', () => {
  it('不拿上一轮的旧清单去同步文档，也不弹「已找到源脚本」', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: null })])
    // 上一轮成功刷新留下的清单：它此刻已经不能代表磁盘了
    useAssetStore.setState({
      byId: { 'Fig1.pdf': info('Fig1.pdf', { script: 'fig1.py' }) },
      loaded: true,
    })
    mockPanels.mockRejectedValue(new Error('后端不可达'))

    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: ['fig1.py'] }))
    await tick()

    expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBeNull()
    expect(statusKey()).toBeUndefined()
    // 已有的素材数据原样留着，下一条事件还能恢复
    expect(useAssetStore.getState().byId['Fig1.pdf']).toBeDefined()
    expect(useAssetStore.getState().error).toBe('后端不可达')
  })
})

describe('project.error', () => {
  it('已知的 code 按当前语言显示，并且是常驻错误（不是模态框）', () => {
    handleServerEvent(
      ev({ kind: 'project.error', pj: 'p1', code: 'scan_failed', params: { reason: '坏了' } }),
    )
    expect(useUiStore.getState().status).toEqual({
      key: 'backend.scan_failed',
      ns: 'errors',
      values: { reason: '坏了' },
    })
    expect(useUiStore.getState().statusTone).toBe('error')
  })

  it('本构建还不认识的 code 退回一句通用的可恢复说明', () => {
    handleServerEvent(ev({ kind: 'project.error', pj: 'p1', code: 'from_the_future' }))
    expect(statusKey()).toBe('status.projectBackgroundError')
  })
})

describe('渲染通知的语气（2026-10-07 审计 P0）', () => {
  it('准备阶段先记文件级进度，started 保留起点，终局清除且不污染其它项目', () => {
    const now = vi.spyOn(Date, 'now').mockReturnValue(1000)
    try {
      handleServerEvent(ev({ kind: 'render.preparing', pj: 'other', id: 'Fig1.pdf' }))
      expect(useRenderStore.getState().building['Fig1.pdf']).toBeUndefined()
      handleServerEvent(ev({ kind: 'render.preparing', pj: 'p1', id: 'Fig1.pdf' }))
      expect(useRenderStore.getState().building['Fig1.pdf']).toMatchObject({ phase: 'preparing', startedAt: 1000 })
      now.mockReturnValue(16000)
      handleServerEvent(ev({ kind: 'render.started', pj: 'p1', id: 'Fig1.pdf', cold: true, cost: 'medium' }))
      expect(useRenderStore.getState().building['Fig1.pdf']).toMatchObject({ phase: 'rendering', startedAt: 1000, cold: true })
      handleServerEvent(ev({ kind: 'render.done', pj: 'p1', id: 'Fig1.pdf' }))
      expect(useRenderStore.getState().building['Fig1.pdf']).toBeUndefined()
      handleServerEvent(ev({ kind: 'render.preparing', pj: 'p1', id: 'Fig1.pdf' }))
      handleServerEvent(ev({ kind: 'render.failed', pj: 'p1', id: 'Fig1.pdf', error: 'unavailable' }))
      expect(useRenderStore.getState().building['Fig1.pdf']).toBeUndefined()
    } finally {
      now.mockRestore()
    }
  })

  it('render.progress 续上看门狗租约；别的项目的同名文件不续（#1207）', async () => {
    vi.useFakeTimers()
    try {
      let signal: AbortSignal | undefined
      vi.mocked(engineRender).mockImplementation((_id, _p, opts) => {
        signal = opts?.signal
        return new Promise(() => {})
      })
      useRenderStore.getState().clear()
      void useRenderStore.getState().render('Fig1.pdf', [])
      await vi.advanceTimersByTimeAsync(4 * 60_000)
      handleServerEvent(ev({ kind: 'render.progress', pj: 'other', id: 'Fig1.pdf' }))
      await vi.advanceTimersByTimeAsync(2 * 60_000)
      expect(signal?.aborted).toBe(true) // 别的项目的进度没续上，默认 5 分钟窗口到点

      useRenderStore.getState().clear()
      void useRenderStore.getState().render('Fig1.pdf', [])
      await vi.advanceTimersByTimeAsync(4 * 60_000)
      handleServerEvent(ev({ kind: 'render.progress', pj: 'p1', id: 'Fig1.pdf' }))
      await vi.advanceTimersByTimeAsync(2 * 60_000)
      expect(signal?.aborted).toBe(false)
    } finally {
      useRenderStore.getState().clear()
      vi.useRealTimers()
    }
  })

  it('冷启动不再挂顶栏「正在构建…」胶囊（进度在左栏「正在准备图」）；渲染完成只收掉文件级构建中', () => {
    handleServerEvent(ev({ kind: 'render.started', pj: 'p1', id: 'Fig1.pdf', cold: true }))
    expect(useUiStore.getState().status).toBeNull()
    expect(useRenderStore.getState().building['Fig1.pdf']?.cold).toBe(true)
    handleServerEvent(ev({ kind: 'render.done', pj: 'p1', id: 'Fig1.pdf' }))
    expect(useUiStore.getState().status).toBeNull()
    expect(useRenderStore.getState().building['Fig1.pdf']).toBeUndefined()
  })
})

describe('图渲染失败不再挂底部胶囊（右下角失败卡读渲染态，见 renderFailureCard.test）', () => {
  // 2026-12 用户实测：胶囊截断了原因、修复入口还要先选中图。失败由 `components/RenderFailureCard` 说；
  // SSE 的 render.failed 只收掉文件级的「构建中」，不再写状态胶囊
  const failed = (id: string, pj = 'p1') =>
    handleServerEvent(ev({ kind: 'render.failed', pj, id, error: '脚本用到的 adjustText 在当前渲染环境里没有。' }))
  const done = (id: string, pj = 'p1') => handleServerEvent(ev({ kind: 'render.done', pj, id }))

  it('render.failed 不写状态胶囊；也不顶掉别的提示', () => {
    failed('Fig_labels.pdf')
    expect(useUiStore.getState().status).toBeNull()
    useUiStore.getState().setStatus(literal('别的事'), 'info')
    failed('Fig_labels.pdf')
    expect(useUiStore.getState().status).toEqual(literal('别的事'))
    useUiStore.getState().setStatus(null)
  })

  it('render.failed 仍收掉这个文件的「构建中」标记', () => {
    handleServerEvent(ev({ kind: 'render.started', pj: 'p1', id: 'Fig_labels.pdf', cold: true }))
    expect(useRenderStore.getState().building['Fig_labels.pdf']).toBeTruthy()
    failed('Fig_labels.pdf')
    expect(useRenderStore.getState().building['Fig_labels.pdf']).toBeUndefined()
    useUiStore.getState().setStatus(null)
  })

  it('失败后同一张图渲染成功：什么都不说（卡自己随渲染态消失）', () => {
    failed('Fig_labels.pdf')
    done('Fig_labels.pdf')
    expect(useUiStore.getState().status).toBeNull()
  })

  it('没有失败提示时渲染成功：什么都不说（成功是常态）', () => {
    done('Fig_ok.pdf')
    expect(useUiStore.getState().status).toBeNull()
  })

  it('渲染完成不碰任何 progress 提示（problems.fixing / 带主人的重建都留着）', () => {
    const ui = useUiStore.getState()
    ui.setStatus({ key: 'problems.fixing', ns: 'errors' }, 'progress')
    done('Fig_ok.pdf')
    expect(statusKey(), '非被动 progress 仍在').toBe('problems.fixing')

    ui.setStatus({ key: 'artifact.rebuilding', ns: 'workspace' }, 'progress', { owner: 'artifact.rebuild:x' })
    done('Fig_ok.pdf')
    expect(statusKey(), '带主人的 progress 仍在').toBe('artifact.rebuilding')

    ui.setStatus(null)
  })

  it('用户已经关掉的不会被重新挂回来', () => {
    failed('Fig1.pdf')
    useUiStore.getState().setStatus(null)
    done('Fig1.pdf')
    expect(useUiStore.getState().status, '没有可见的失败提示要替换：成功不用报').toBeNull()
  })
})

describe('项目打开时的对账', () => {
  it('文档装载完就按手里的清单原地升级——**不发请求**', () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: null })])
    useAssetStore.setState({
      byId: { 'Fig1.pdf': info('Fig1.pdf', { script: 'fig1.py' }) },
      loaded: true,
    })

    syncLoadedDocument()

    expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBe('fig1.py')
    expect(mockPanels).not.toHaveBeenCalled()
  })

  it('清单还没取回来时是彻底的 no-op（不会把面板判成失去脚本）', () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: 'fig1.py' })])
    useAssetStore.setState({ byId: {}, loaded: false })

    syncLoadedDocument()

    expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBe('fig1.py')
    expect(useDocumentStore.getState().derivedSeq).toBe(0)
  })
})

/**
 * 工作台**已经挂载之后**才换进来的文档（教程「重新开始」/ 在别的项目里点「开始教程」/
 * 切回教程项目 / 载入画布文件 / 最近文档）：挂载那一次对账早就跑完了，这些文档
 * 里的面板要是没带 `script`（教程的 Tutorial.json 就是这样），双击就落进裁剪而不是
 * 图内编辑——用户反馈 01「新手教学里双击示例图进不了图内编辑」的根因。
 */
describe('换文档之后的对账（loadSeq 变了就按手里的清单对一次）', () => {
  const pristine = (script: string | null | undefined): ProjectDocument => ({
    schema: 3,
    project: { id: 'tut', name: 'Tutorial' },
    canvases: [
      {
        id: 'c1',
        name: 'Figure 1',
        page: { w: 180, h: 90 },
        objects: [panelObj('p1', 'Fig1.pdf', script === undefined ? {} : { script })],
        guides: [],
      },
    ],
    activeCanvasId: 'c1',
    createdAt: 1,
    updatedAt: 1,
  })

  it('switchDocument 换进来的面板没有 script：按清单原地补上，不发请求', async () => {
    useAssetStore.setState({ byId: { 'Fig1.pdf': info('Fig1.pdf', { script: 'fig1.py' }) }, loaded: true })
    const stop = startDocumentLoadSync()
    try {
      await useDocumentStore.getState().switchDocument(pristine(undefined), 'doc-late')
      await tick()
      expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBe('fig1.py')
      expect(mockPanels).not.toHaveBeenCalled()
    } finally {
      stop()
    }
  })

  it('停掉订阅之后换文档不再对账（工作台卸载 = 没有人替它对账）', async () => {
    useAssetStore.setState({ byId: { 'Fig1.pdf': info('Fig1.pdf', { script: 'fig1.py' }) }, loaded: true })
    const stop = startDocumentLoadSync()
    stop()
    await useDocumentStore.getState().switchDocument(pristine(null), 'doc-stopped')
    await tick()
    expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBeNull()
  })

  it('不是换文档的普通编辑不触发（对账只认 loadSeq，不认 doc 引用变化）', async () => {
    useAssetStore.setState({ byId: { 'Fig1.pdf': info('Fig1.pdf', { script: 'fig1.py' }) }, loaded: true })
    const stop = startDocumentLoadSync()
    try {
      await useDocumentStore.getState().switchDocument(pristine(null), 'doc-edit')
      await tick()
      // 先把对账的结果抹回去，再做一次普通编辑：编辑不该把它再补回来
      useDocumentStore.setState((st) => ({
        doc: { ...st.doc, objects: st.doc.objects.map((o) => (o.type === 'panel' ? { ...o, script: null } : o)) },
      }))
      const seq = useDocumentStore.getState().derivedSeq
      useDocumentStore.getState().commit({ key: 'literal', ns: 'common', values: { text: 'x' } }, (d) => {
        d.guides.push({ axis: 'x', pos: 5 })
      })
      await tick()
      expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBeNull()
      expect(useDocumentStore.getState().derivedSeq).toBe(seq)
    } finally {
      stop()
    }
  })
})

describe('SSE 重连恢复', () => {
  it('重新连上就补一次素材刷新与派生同步', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: null })])
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf', { script: 'fig1.py' })]))

    recoverAfterReconnect()
    await tick()

    expect(mockPanels).toHaveBeenCalledTimes(1)
    expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBe('fig1.py')
    // 恢复**不调**后端的静态刷新：一次网络抖动不该换来一次扫盘
    expect(mockRefresh).not.toHaveBeenCalled()
  })

  it('连着重连几次只补一次（节流）', async () => {
    mockPanels.mockResolvedValue(panels([]))
    recoverAfterReconnect()
    await tick()
    recoverAfterReconnect()
    recoverAfterReconnect()
    await tick()
    expect(mockPanels).toHaveBeenCalledTimes(1)
  })

  it('没有打开的项目时什么都不做', async () => {
    useProjectStore.setState({ phase: 'none', project: null })
    recoverAfterReconnect()
    await tick()
    expect(mockPanels).not.toHaveBeenCalled()
  })

  it('重连时清掉无在途请求的残留 building，但保留仍在途的直调渲染（#3621）', async () => {
    mockPanels.mockResolvedValue(panels([]))
    useRenderStore.getState().noteBuilding('orphan.png', { cold: true, cost: 'medium', phase: 'rendering' })
    useRenderStore.getState().noteBuilding('active.png', { cold: true, cost: 'medium', phase: 'rendering' })

    let release!: () => void
    const inflight = trackDirectRender('active.png', () => new Promise<void>((r) => { release = r }))

    recoverAfterReconnect()
    await tick()

    expect(useRenderStore.getState().building['orphan.png']).toBeUndefined()
    expect(useRenderStore.getState().building['active.png']).toBeDefined()

    release()
    await inflight
    expect(useRenderStore.getState().building['active.png']).toBeUndefined()
  })
})

describe('AI 修改之后（ADR 0041）', () => {
  beforeEach(() => {
    // panel.file_changed 会顺手刷一次素材清单：给它一份空清单，别让在途请求悬着
    mockPanels.mockResolvedValue(panels([]))
    // `ai.done` 只对本标签页持有的会话起作用（#589）：这批用例说的都是自己发起的那一次
    useAiStore.setState({ sessions: [{ id: 's1', status: 'running', entries: [] } as never] })
  })

  it('没做成：这一轮正显示在助手里就不再弹提示；不在屏幕上照旧提示', () => {
    const failed = () => handleServerEvent(ev({ kind: 'ai.done', pj: 'p1', session: 's1', status: 'failed', changed: false, diff: '' }))
    const turn = document.createElement('div')
    turn.setAttribute('data-ai-session-id', 's1')
    document.body.append(turn)
    failed()
    expect(statusKey()).toBeUndefined()
    turn.remove()
    useAiStore.setState({ sessions: [{ id: 's1', status: 'running', entries: [] } as never] })
    failed()
    expect(statusKey()).toBe('status.aiFailed')
  })

  it('ai.done 不再自己 markStale：stale 只由 panel.file_changed（reason=ai）置一次', () => {
    seed([panelObj('p1', 'Fig1.pdf', { script: 'fig1.py' })])
    const markStale = vi.spyOn(useRenderStore.getState(), 'markStale')
    handleServerEvent(
      ev({ kind: 'panel.file_changed', pj: 'p1', scripts: ['fig1.py'], stems: ['Fig1'], reason: 'ai' }),
    )
    // reason=ai 的那条**自己不弹**「脚本已更新」——提示留给紧跟着的 ai.done
    expect(statusKey()).toBeUndefined()
    handleServerEvent(
      ev({
        kind: 'ai.done', pj: 'p1', session: 's1', status: 'done', changed: true, diff: '+x',
        script: 'fig1.py', refresh: { status: 'ok', registry_changed: false, assets_changed: false, published: [] },
      }),
    )
    expect(markStale).toHaveBeenCalledTimes(1)
    expect(markStale).toHaveBeenCalledWith(['Fig1.pdf'])
    // 一次修改只留一条可理解的提示：AI 的那条，不是「脚本已更新」
    expect(statusKey()).toBe('status.aiChanged')
    markStale.mockRestore()
  })

  it('做成过对外动作：完成提示与状态行同一句', () => {
    handleServerEvent(
      ev({
        kind: 'ai.done', pj: 'p1', session: 's1', status: 'done', changed: false, diff: '',
        script: 'fig1.py', task: { outward: ['reply_sent'] },
      }),
    )
    expect(useUiStore.getState().status).toMatchObject({ values: { text: '已完成，发送了回复' } })
  })

  it('watcher 发的 panel.file_changed（没有 reason）照旧提示「脚本已更新」', () => {
    seed([panelObj('p1', 'Fig1.pdf', { script: 'fig1.py' })])
    handleServerEvent(ev({ kind: 'panel.file_changed', pj: 'p1', scripts: ['fig1.py'], stems: ['Fig1'] }))
    expect(statusKey()).toBe('status.scriptChanged')
  })

  it('代码改成了、刷新失败：单独说出来（错误码翻成当前语言），不伪装成全部成功', () => {
    handleServerEvent(
      ev({
        kind: 'ai.done', pj: 'p1', session: 's1', status: 'done', changed: true, diff: '+x',
        script: 'fig1.py', refresh: { status: 'failed', code: 'project_closed' },
      }),
    )
    expect(statusKey()).toBe('status.aiChangedRefreshFailed')
    expect(useUiStore.getState().statusTone).toBe('error')
    const reason = (useUiStore.getState().status as { values?: { reason?: string } })?.values?.reason ?? ''
    expect(reason).not.toBe('project_closed')
    expect(reason.length).toBeGreaterThan(0)
  })

  describe('刷新失败那条提示的出口（失败出口三种结局）', () => {
    const refreshFailedDone = () =>
      handleServerEvent(
        ev({
          kind: 'ai.done', pj: 'p1', session: 's1', status: 'done', changed: true, diff: '+x',
          script: 'fig1.py', refresh: { status: 'failed', code: 'project_closed' },
        }),
      )
    const action = () => useUiStore.getState().statusAction
    const label = () => formatMessage(action()?.label ?? null)
    const callsBefore = () => mockRefresh.mock.calls.length

    it('带「刷新项目」按钮，点下去走与顶栏同一个刷新，并收掉这条提示', async () => {
      refreshFailedDone()
      expect(label()).toBe('刷新项目')
      const before = callsBefore()
      action()!.run()
      await vi.waitFor(() => expect(callsBefore()).toBe(before + 1))
      expect(useUiStore.getState().status).toBeNull()
    })

    it('点的时候已换到别的项目：只收提示，不替另一个项目刷新', async () => {
      refreshFailedDone()
      const before = callsBefore()
      const was = project
      project = 'p-other'
      try {
        action()!.run()
        await Promise.resolve()
      } finally {
        project = was
      }
      expect(callsBefore()).toBe(before)
      expect(useUiStore.getState().status).toBeNull()
    })

    it('重试又失败：换成「发送问题报告」，不再给一个多半还会失败的刷新', async () => {
      useDiagSendStore.setState({ capability: { enabled: true } as never })
      refreshFailedDone()
      mockRefresh.mockRejectedValueOnce(new Error('还是不行'))
      action()!.run()
      await vi.waitFor(() => expect(useUiStore.getState().status).not.toBeNull())
      expect(statusKey()).toBe('status.aiChangedRefreshFailed')
      expect(label()).toBe('发送问题反馈')
      action()!.run()
      expect(useDiagSendStore.getState().open).toBe(true)
    })
  })

  it('刷新失败但文件没变：按普通结局提示（没有可失败的刷新）', () => {
    handleServerEvent(
      ev({
        kind: 'ai.done', pj: 'p1', session: 's1', status: 'done', changed: false, diff: '',
        script: 'fig1.py', refresh: { status: 'skipped' },
      }),
    )
    expect(statusKey()).toBe('status.aiNoChange')
  })

  it('ai.task 只改本标签页持有、还没收尾的会话的 task.phase（没有 task 就由事件建立）', () => {
    useAiStore.setState({
      sessions: [
        { id: 's1', status: 'running', entries: [], task: { task_type: 'figure_edit', outcome: null } },
        { id: 's2', status: 'running', entries: [] },
        { id: 's3', status: 'done', entries: [], finalized: true, task: { task_type: 'figure_edit', outcome: 'completed' } },
      ] as never,
    })
    for (const sid of ['s1', 's2', 's3', 'nope']) {
      handleServerEvent(ev({ kind: 'ai.task', pj: 'p1', session: sid, task_type: 'figure_edit', phase: 'correcting' }))
    }
    const byId = Object.fromEntries(useAiStore.getState().sessions.map((s) => [s.id, s.task?.phase]))
    expect(byId).toEqual({ s1: 'correcting', s2: 'correcting', s3: undefined })
    // 收尾的 ai.done 带回的 task（后端已去掉 phase）整体替换
    handleServerEvent(
      ev({
        kind: 'ai.done', pj: 'p1', session: 's1', status: 'done', changed: true, diff: '+x', script: 'fig1.py',
        task: { task_type: 'figure_edit', outcome: 'completed', corrections: 1 },
      }),
    )
    const s1 = useAiStore.getState().sessions.find((s) => s.id === 's1')!
    expect(s1.task).toEqual({ task_type: 'figure_edit', outcome: 'completed', corrections: 1 })
  })

  it('ai.stalled 只标本标签页持有、运行中的会话的静默秒数；stalled:false 复位', () => {
    useAiStore.setState({
      sessions: [
        { id: 's1', status: 'running', entries: [] },
        { id: 's3', status: 'done', entries: [], finalized: true },
      ] as never,
    })
    for (const sid of ['s1', 's3', 'nope']) {
      handleServerEvent(ev({ kind: 'ai.stalled', pj: 'p1', session: sid, stalled: true, idle_s: 120 }))
    }
    const stalled = () => Object.fromEntries(useAiStore.getState().sessions.map((s) => [s.id, s.stalledS]))
    expect(stalled()).toEqual({ s1: 120, s3: undefined })
    handleServerEvent(ev({ kind: 'ai.stalled', pj: 'p1', session: 's1', stalled: false, idle_s: 0 }))
    expect(stalled()).toEqual({ s1: undefined, s3: undefined })
  })

  it('新发起的会话（本地没有 task）收到 ai.task 后有 correcting 阶段，收尾的 ai.done 不带 phase 就消失', () => {
    // 与 aiStore.accept 的 fresh 分支同形：没有 task 字段
    useAiStore.setState({
      sessions: [
        {
          id: 'fresh1', project: 'p1', agent: 'claude', agentLabel: 'Claude', prompt: 'x', script: 'fig1.py',
          panelId: null, fileId: 'f1', entries: [], status: 'running', changed: false, diff: '', startedAt: 1,
        },
      ] as never,
    })
    expect(useAiStore.getState().sessions[0].task).toBeUndefined()
    handleServerEvent(ev({ kind: 'ai.task', pj: 'p1', session: 'fresh1', task_type: 'figure_edit', phase: 'correcting' }))
    expect(useAiStore.getState().sessions[0].task).toEqual({ task_type: 'figure_edit', outcome: null, phase: 'correcting' })
    handleServerEvent(
      ev({
        kind: 'ai.done', pj: 'p1', session: 'fresh1', status: 'done', changed: true, diff: '+x', script: 'fig1.py',
        task: { task_type: 'figure_edit', outcome: 'completed', corrections: 1 },
      }),
    )
    expect(useAiStore.getState().sessions[0].task?.phase).toBeUndefined()
  })

  it('老后端没有 refresh 字段：行为不变', () => {
    handleServerEvent(
      ev({ kind: 'ai.done', pj: 'p1', session: 's1', status: 'done', changed: true, diff: '+x', script: 'fig1.py' }),
    )
    expect(statusKey()).toBe('status.aiChanged')
  })
})

describe('手动刷新', () => {
  it('走统一刷新端点，然后经同一个合并函数取素材', async () => {
    seed([panelObj('o1', 'Fig1.pdf', { script: null })])
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf', { script: 'fig1.py' })]))

    await refreshProjectNow()

    expect(mockRefresh).toHaveBeenCalledWith('manual')
    expect(mockPanels).toHaveBeenCalledTimes(1)
    expect((useDocumentStore.getState().doc.objects[0] as PanelObject).script).toBe('fig1.py')
  })

  it('后端刷新失败也照样取一次素材，并把错误抛给调用方去显示', async () => {
    mockRefresh.mockRejectedValue(new Error('扫描失败'))
    mockPanels.mockResolvedValue(panels([info('Fig1.pdf')]))

    await expect(refreshProjectNow()).rejects.toThrow('扫描失败')
    expect(mockPanels).toHaveBeenCalledTimes(1)
    expect(useAssetStore.getState().loaded).toBe(true)
  })
})

/**
 * UI 审计 T06：runtime 素材清单要在 `assets.changed` 时跟着重取。
 *
 * 「哪张图有自己的原件」正是在素材变化那一刻改变的（脚本在外面 savefig 出了
 * PDF）：不重取的话，后端已经让位给 FileAsset 的那条 runtime 条目仍留在前端
 * 清单里，「尚未运行」的运行时卡与同名 PDF 卡并排挂到下一次注册表变化为止。
 * 与 `registry.changed` 同一条纪律：只重取**已经取过的**。
 */
describe('assets.changed → runtime 素材清单', () => {
  const mockRuntime = vi.mocked(fetchRuntimeAssets)

  beforeEach(() => {
    mockRuntime.mockClear()
    useRuntimeAssetStore.getState().clear()
    mockPanels.mockResolvedValue(panels([]))
  })

  it('清单取过 → 重取', async () => {
    useRuntimeAssetStore.setState({ assets: [] })
    handleServerEvent(
      ev({ kind: 'assets.changed', pj: 'p1', ids: ['Fig1.pdf'], added: ['Fig1.pdf'], removed: [], changed: [] }),
    )
    await tick()
    expect(mockRuntime).toHaveBeenCalledTimes(1)
  })

  it('没打开过素材面板（清单从没取过）→ 不为它发请求', async () => {
    expect(useRuntimeAssetStore.getState().assets).toBeNull()
    handleServerEvent(
      ev({ kind: 'assets.changed', pj: 'p1', ids: ['Fig1.pdf'], added: ['Fig1.pdf'], removed: [], changed: [] }),
    )
    await tick()
    expect(mockRuntime).not.toHaveBeenCalled()
  })
})

describe('engine.environment_adopted', () => {
  it('本项目的：记下改用了哪个（通知轨据此说一句）；别的项目的不认', async () => {
    useEnvStore.getState().dismissAdoptedEnvironment()
    handleServerEvent({ kind: 'engine.environment_adopted', pj: 'other', id: 'x', source: 'conda', label: 'lab', python_version: '3.12.4' })
    expect(useEnvStore.getState().adoptedEnvironment).toBeNull()
    handleServerEvent({ kind: 'engine.environment_adopted', pj: 'p1', id: 'x', source: 'conda', label: 'lab', python_version: '3.12.4' })
    expect(useEnvStore.getState().adoptedEnvironment).toMatchObject({ source: 'conda', label: 'lab', python_version: '3.12.4' })
    useEnvStore.getState().dismissAdoptedEnvironment()
  })
})

describe('reconcileInstalls（SSE 重连 / 页面恢复）', () => {
  it('依赖作业总是对账；引擎 bootstrap 只在还显示「安装中」时才刷环境', () => {
    const reconcile = vi.fn().mockResolvedValue(undefined)
    const refresh = vi.fn().mockResolvedValue(undefined)
    useDepRepairStore.setState({ reconcile })
    useEnvStore.setState({ refresh, installing: false })
    reconcileInstalls()
    expect(reconcile).toHaveBeenCalledTimes(1)
    expect(refresh).not.toHaveBeenCalled()
    useEnvStore.setState({ installing: true })
    reconcileInstalls()
    expect(refresh).toHaveBeenCalledTimes(1)
    useEnvStore.setState({ installing: false })
  })
})

describe('project.error 的撤销', () => {
  beforeEach(() => {
    mockPanels.mockResolvedValue(panels([]))
  })
  it('后台刷新失败挂常驻提示（有主人）；registry.changed / assets.changed 说明恢复了就撤', () => {
    useUiStore.getState().setStatus(null)
    handleServerEvent(ev({ kind: 'project.error', pj: 'p1', code: 'no_such_code_xyz' }))
    expect(useUiStore.getState().status).not.toBeNull()
    expect(useUiStore.getState().statusOwner).toBe('project.error:p1')
    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: [] }))
    expect(useUiStore.getState().status).toBeNull()

    handleServerEvent(ev({ kind: 'project.error', pj: 'p1', code: 'no_such_code_xyz' }))
    handleServerEvent(
      ev({ kind: 'assets.changed', pj: 'p1', ids: [], added: [], removed: [], changed: [] }),
    )
    expect(useUiStore.getState().status).toBeNull()
  })

  it('刷新恢复但没有语义差异（不发 registry.changed）：project.error 带 recovered 也撤', () => {
    useUiStore.getState().setStatus(null)
    handleServerEvent(ev({ kind: 'project.error', pj: 'p1', code: 'no_such_code_xyz' }))
    expect(useUiStore.getState().status).not.toBeNull()
    handleServerEvent(ev({ kind: 'project.error', pj: 'p1', code: '', recovered: true }))
    expect(useUiStore.getState().status).toBeNull()
  })

  it('seq：恢复之后迟到的旧错误（seq 更小）不把 toast 顶回来；重连清零后新进程的 seq 从头计也认', () => {
    resetProjectErrorSeq()
    useUiStore.getState().setStatus(null)
    handleServerEvent(ev({ kind: 'project.error', pj: 'p1', code: 'no_such_code_xyz', seq: 4 }))
    expect(useUiStore.getState().status).not.toBeNull()
    handleServerEvent(ev({ kind: 'project.error', pj: 'p1', code: '', recovered: true, seq: 6 }))
    expect(useUiStore.getState().status).toBeNull()
    handleServerEvent(ev({ kind: 'project.error', pj: 'p1', code: 'no_such_code_xyz', seq: 5 })) // 迟到
    expect(useUiStore.getState().status).toBeNull()
    handleServerEvent(ev({ kind: 'project.error', pj: 'p1', code: 'no_such_code_xyz', seq: 7 })) // 更新的错误照常
    expect(useUiStore.getState().status).not.toBeNull()
    resetProjectErrorSeq() // SSE 重连（后端可能重启，seq 从头计）
    handleServerEvent(ev({ kind: 'project.error', pj: 'p1', code: '', recovered: true, seq: 1 }))
    expect(useUiStore.getState().status).toBeNull()
  })

  it('对照：recovered 不顶出新的错误 toast，也撤不掉别的主人的', () => {
    useUiStore.getState().setStatus(literal('别的'), 'error', { owner: 'render.failed:p1:x' })
    handleServerEvent(ev({ kind: 'project.error', pj: 'p1', code: '', recovered: true }))
    expect(useUiStore.getState().statusOwner).toBe('render.failed:p1:x')
    useUiStore.getState().setStatus(null)
  })

  it('对照：别的主人的 toast 不被恢复事件撤掉', () => {
    useUiStore.getState().setStatus(literal('别的'), 'error', { owner: 'render.failed:p1:x' })
    handleServerEvent(ev({ kind: 'registry.changed', pj: 'p1', scripts: [] }))
    expect(useUiStore.getState().status).not.toBeNull()
    useUiStore.getState().setStatus(null)
  })
})

describe('useServerEvents 的 SSE 重连回调', () => {
  it('重连清零 project.error 的 seq：已见 seq=5 之后，新进程从头计的 recovered(seq=1) 仍能撤掉 toast', async () => {
    ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
    mockPanels.mockResolvedValue({ figures_dir: '/f', panels: [] } as never)
    const sub = vi.mocked(subscribeEvents)
    sub.mockClear()
    const Probe = () => {
      useServerEvents()
      return null
    }
    const host = document.createElement('div')
    const root = createRoot(host)
    await act(async () => { root.render(createElement(Probe)) })
    const call = sub.mock.calls.at(-1)!
    const onEvent = call[0]
    const onOpen = call[1]!
    resetProjectErrorSeq()
    useUiStore.getState().setStatus(null)
    act(() => onEvent(ev({ kind: 'project.error', pj: 'p1', code: 'no_such_code_xyz', seq: 5 })))
    expect(useUiStore.getState().status).not.toBeNull()
    // 对照：没重连时 seq=1 是迟到的旧事件，撤不掉
    act(() => onEvent(ev({ kind: 'project.error', pj: 'p1', code: '', recovered: true, seq: 1 })))
    expect(useUiStore.getState().status).not.toBeNull()
    await act(async () => { onOpen() }) // SSE 重连（后端可能重启，seq 从头计）
    act(() => onEvent(ev({ kind: 'project.error', pj: 'p1', code: '', recovered: true, seq: 1 })))
    expect(useUiStore.getState().status).toBeNull()
    await act(async () => { root.unmount() })
  })
})

describe('改图助手的确认卡与 SSE 重连', () => {
  it('重连后重读正在等的那张卡（断线期间收卡的事件收不到）', async () => {
    ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
    mockPanels.mockResolvedValue({ figures_dir: '/f', panels: [] } as never)
    const sub = vi.mocked(subscribeEvents)
    sub.mockClear()
    const Probe = () => {
      useServerEvents()
      return null
    }
    const root = createRoot(document.createElement('div'))
    await act(async () => { root.render(createElement(Probe)) })
    const onOpen = sub.mock.calls.at(-1)![1]!
    const refresh = vi.fn(async () => {})
    const real = useAgentConfirmStore.getState().refresh
    useAgentConfirmStore.setState({
      refresh,
      cards: { s1: { card: { id: 'cf_1' } as never, project: 'p1', busy: false } },
    })
    try {
      await act(async () => { onOpen() })
      expect(refresh).toHaveBeenCalledWith('s1', 'p1')
    } finally {
      useAgentConfirmStore.setState({ refresh: real, cards: {} })
      await act(async () => { root.unmount() })
    }
  })
})

describe('PNG 采用被拒的说明不被后端原句顶掉（ADR 0139 PR1）', () => {
  it('render.failed 不碰挂着的采用失败说明（失败卡自己也不为来源采用失败出卡，见 renderFailureCard.test）', () => {
    useUiStore.getState().setStatus(literal('原因 + 出路'), 'info', { owner: 'png.admit:pp' })
    handleServerEvent(ev({ kind: 'render.failed', pj: 'p1', id: 'plot.png', error: '后端原句' }))
    expect(useUiStore.getState().statusOwner).toBe('png.admit:pp')
    expect(useUiStore.getState().statusTone).toBe('info')
    useUiStore.getState().setStatus(null)
  })
})
