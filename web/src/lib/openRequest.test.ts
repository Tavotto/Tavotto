import { formatMessage, msg } from '@/i18n'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { applyOpenRequest, readOpenRequestFromUrl, stemOf } from '@/lib/openRequest'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { useFigurePickerStore } from '@/store/figurePickerStore'
import { useNativeSessionStore } from '@/store/nativeSessionStore'
import { useProjectStore } from '@/store/projectStore'
import { emptyRender, renderKey, renderKeyOf, useRenderStore } from '@/store/renderStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { useScriptRunStore } from '@/store/scriptRunStore'
import { setCurrentProjectId } from '@/lib/session'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import type { CapturedFigureDescriptor, PanelInfo, RuntimeAssetInfo } from '@/lib/api'

function panel(id: string, extra: Partial<PanelInfo> = {}): PanelInfo {
  return {
    id,
    name: id,
    folder: '.',
    kind: id.endsWith('.pdf') ? 'pdf' : 'raster',
    native_w_mm: 80,
    native_h_mm: 60,
    mtime: 1,
    script: 'fig1.py',
    ...extra,
  }
}

function setPanels(panels: PanelInfo[]) {
  useAssetStore.setState({
    panels,
    byId: Object.fromEntries(panels.map((p) => [p.id, p])),
    loaded: true,
  })
}

function descriptor(script: string, stem: string): CapturedFigureDescriptor {
  return {
    asset_id: `runtime:${script}#${stem}`,
    script,
    entry: '__main__',
    stem,
    capture_source: 'pyplot',
    execution_profile: 'safe',
    original_artifact: null,
    size_mm: [80, 60],
    source_fingerprint: 'sha256:x',
    can_writeback_artifact: false,
    can_writeback_source: false,
  }
}

function runtimeAsset(script: string, stem: string, cached = true): RuntimeAssetInfo {
  return {
    id: `runtime:${script}#${stem}`,
    script,
    stem,
    entry: '__main__',
    status: cached ? 'fresh' : 'needs_rerun',
    cached,
    size_mm: cached ? [80, 60] : null,
    capture_source: cached ? 'pyplot' : null,
    descriptor: cached ? descriptor(script, stem) : null,
  }
}

function setRuntimeAssets(assets: RuntimeAssetInfo[]) {
  useRuntimeAssetStore.setState({
    assets,
    loadAssets: vi.fn(async () => {}),
  } as never)
}

beforeEach(() => {
  useAssetStore.setState({ panels: [], byId: {}, loaded: false, error: null })
  useRuntimeAssetStore.setState({ assets: [], assetsError: null, loadAssets: vi.fn(async () => {}) } as never)
  useFigurePickerStore.setState({ script: null })
  useSelectionStore.getState().set([])
  useProjectStore.setState({
    phase: 'open',
    project: { open: true, id: 'p1', figures_dir: '/proj/figures', name: 'figures' } as never,
  })
  useDocumentStore.setState({
    doc: { schema: 2, name: 't', page: { w: 210, h: 297 }, objects: [], guides: [] },
  } as never)
  // native 会话的确认队列：这一层只关心「交接 ID 有没有被送过去」，
  // 取 descriptor / 批准是 nativeSessionStore 自己的用例
  receive = vi.fn(async () => {})
  useNativeSessionStore.setState({ receive } as never)
  window.history.replaceState(null, '', '/')
})

/** 32 位小写十六进制——与 `nativehandoff._ID_RE` / 壳的过滤同源 */
const NATIVE_ID = '0123456789abcdef0123456789abcdef'

/** nativeSessionStore.receive 的替身；每个用例重置一次 */
let receive: ReturnType<typeof vi.fn>

describe('stemOf', () => {
  it('去目录与扩展名', () => {
    expect(stemOf('Fig1_kinetics.pdf')).toBe('Fig1_kinetics')
    expect(stemOf('panels/Fig2.png')).toBe('Fig2')
    expect(stemOf('sub\\Fig3.pdf')).toBe('Fig3')
    expect(stemOf('no_ext')).toBe('no_ext')
  })
})

describe('readOpenRequestFromUrl', () => {
  it('认下 ?open= 并立刻从地址栏抹掉', () => {
    window.history.replaceState(null, '', '/?open=Fig1_kinetics&pj=abc')
    expect(readOpenRequestFromUrl()).toEqual({ stem: 'Fig1_kinetics' })
    // pj 不属于本模块，必须原样留给 lib/session.ts
    expect(window.location.search).toBe('?pj=abc')
  })

  it('没有参数就是 null', () => {
    expect(readOpenRequestFromUrl()).toBeNull()
  })

  it('认下 ?pick=（多 Figure 选择器）并抹掉；stem 在时以 stem 为准', () => {
    window.history.replaceState(null, '', '/?pick=sub%2Fplot.py')
    expect(readOpenRequestFromUrl()).toEqual({ pick: 'sub/plot.py' })
    expect(window.location.search).toBe('')

    window.history.replaceState(null, '', '/?open=Fig1&pick=plot.py')
    expect(readOpenRequestFromUrl()).toEqual({ stem: 'Fig1' })
    expect(window.location.search).toBe('')
  })

  /**
   * `?native=` 是 `tavotto run` **首启**这条路（壳的 `landing_query()`）。
   * 它曾经在这一层整个不存在：壳解析了、`tavotto:open` 事件也带着，只有
   * 落地 URL 与这边没接上——CLI 于是挂到 attach 超时，两边都不报错。
   */
  it('认下 ?native=（tavotto run 的交接 ID）并抹掉', () => {
    window.history.replaceState(null, '', `/?native=${NATIVE_ID}&pj=abc`)
    expect(readOpenRequestFromUrl()).toEqual({ native: NATIVE_ID })
    expect(window.location.search).toBe('?pj=abc')
  })

  it('native 与 stem **不互斥**：一次交接可以既开图又带一条待确认的会话', () => {
    window.history.replaceState(null, '', `/?open=Fig1&native=${NATIVE_ID}`)
    expect(readOpenRequestFromUrl()).toEqual({ stem: 'Fig1', native: NATIVE_ID })
    expect(window.location.search).toBe('')
  })

  it('native 与 pick 同样不互斥', () => {
    window.history.replaceState(null, '', `/?pick=plot.py&native=${NATIVE_ID}`)
    expect(readOpenRequestFromUrl()).toEqual({ pick: 'plot.py', native: NATIVE_ID })
  })
})

describe('applyOpenRequest', () => {
  it('把面板加入画布并选中', async () => {
    const load = vi.fn(async () => setPanels([panel('Fig1.pdf')]))
    useAssetStore.setState({ load } as never)

    const out = await applyOpenRequest({ stem: 'Fig1' })

    expect(out).toBe('placed')
    expect(load).toHaveBeenCalled() // 刚写出来的图必须重扫，否则永远「找不到」
    const objects = useDocumentStore.getState().doc.objects
    expect(objects).toHaveLength(1)
    expect(useSelectionStore.getState().ids).toEqual([objects[0].id])
  })

  it('同一张图再交接一次只选中，不再叠一份', async () => {
    setPanels([panel('Fig1.pdf')])
    useAssetStore.setState({ load: vi.fn(async () => {}) } as never)
    await applyOpenRequest({ stem: 'Fig1' })
    await applyOpenRequest({ stem: 'Fig1' })

    expect(useDocumentStore.getState().doc.objects).toHaveLength(1)
  })

  it('同 stem 的 PDF 与 PNG 都在时取矢量那份', async () => {
    useAssetStore.setState({
      load: vi.fn(async () => setPanels([panel('Fig1.png'), panel('Fig1.pdf')])),
    } as never)

    await applyOpenRequest({ stem: 'Fig1' })

    const obj = useDocumentStore.getState().doc.objects[0] as { fileId: string }
    expect(obj.fileId).toBe('Fig1.pdf')
  })

  describe('同脚本里两张图写同 stem 的不同文件（#1251）', () => {
    // 注册表：panel.png 是甲（stem panel）、panel.pdf 是乙（stem panel-2）；后端给 pdf 面板发 stem
    const two = () => [panel('panel.png'), panel('panel.pdf', { stem: 'panel-2' })]
    const opened = async (stem: string) => {
      useAssetStore.setState({ load: vi.fn(async () => setPanels(two())) } as never)
      const out = await applyOpenRequest({ stem })
      const objs = useDocumentStore.getState().doc.objects as { fileId: string }[]
      return { out, files: objs.map((o) => o.fileId) }
    }

    it('open=panel 落到甲（panel.png），不是同名的 panel.pdf', async () => {
      expect(await opened('panel')).toEqual({ out: 'placed', files: ['panel.png'] })
    })

    it('open=panel-2 落到乙（panel.pdf）的磁盘面板，不走运行期素材', async () => {
      expect(await opened('panel-2')).toEqual({ out: 'placed', files: ['panel.pdf'] })
    })

    it('老链接 / 老后端（面板没有 stem 字段）：仍按文件名 stem，矢量优先', async () => {
      useAssetStore.setState({
        load: vi.fn(async () => setPanels([panel('Fig1.png'), panel('Fig1.pdf')])),
      } as never)
      await applyOpenRequest({ stem: 'Fig1' })
      const obj = useDocumentStore.getState().doc.objects[0] as { fileId: string }
      expect(obj.fileId).toBe('Fig1.pdf')
    })
  })

  it('项目不同才切项目——同项目绝不调 open（会把画布清空）', async () => {
    const open = vi.fn(async () => ({}) as never)
    const load = vi.fn(async () => setPanels([panel('Fig1.pdf')]))
    useProjectStore.setState({ open } as never)
    useAssetStore.setState({ load } as never)

    await applyOpenRequest({ project: '/proj/figures/', stem: 'Fig1' })

    expect(open).not.toHaveBeenCalled() // 尾部斜杠不算不同
    expect(load).toHaveBeenCalled()
  })

  it('另一个项目：走 projectStore.open', async () => {
    const open = vi.fn(async () => {
      setPanels([panel('Fig9.pdf')])
      return {} as never
    })
    useProjectStore.setState({ open } as never)
    useAssetStore.setState({ load: vi.fn(async () => {}) } as never)

    const out = await applyOpenRequest({ project: '/other/figures', stem: 'Fig9' })

    expect(open).toHaveBeenCalledWith('/other/figures')
    expect(out).toBe('placed')
  })

  it('磁盘上没有的 stem 落到 runtime 素材：按描述符加运行时面板', async () => {
    useAssetStore.setState({ load: vi.fn(async () => setPanels([])) } as never)
    setRuntimeAssets([runtimeAsset('show.py', 'show')])

    const out = await applyOpenRequest({ stem: 'show' })

    expect(out).toBe('placed')
    const obj = useDocumentStore.getState().doc.objects[0] as {
      fileId: string
      fileKind: string
    }
    expect(obj.fileId).toBe('runtime:show.py#show')
    expect(obj.fileKind).toBe('runtime')
  })

  it('同名旧文件在磁盘上：pyplot 捕获的 runtime 素材优先（不打开陈旧文件）', async () => {
    // Codex 评审 P1：pyplot 捕获从来没有原件，同 stem 的磁盘文件只是旧样本
    useAssetStore.setState({
      load: vi.fn(async () => setPanels([panel('show.pdf', { script: 'show.py' })])),
    } as never)
    setRuntimeAssets([runtimeAsset('show.py', 'show')])

    const out = await applyOpenRequest({ stem: 'show' })

    expect(out).toBe('placed')
    const obj = useDocumentStore.getState().doc.objects[0] as { fileId: string }
    expect(obj.fileId).toBe('runtime:show.py#show')
  })

  it('runtime 素材已登记但没有描述符：如实引导，不造假面板', async () => {
    useAssetStore.setState({ load: vi.fn(async () => setPanels([])) } as never)
    setRuntimeAssets([runtimeAsset('show.py', 'show', false)])

    const out = await applyOpenRequest({ stem: 'show' })

    expect(out).toBe('runtime-uncached')
    expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
    expect(useUiStore.getState().statusTone).toBe('error')
  })

  describe('「还没运行过」那条提示带「运行」', () => {
    const run = vi.fn()
    const uncached = async () => {
      useAssetStore.setState({ load: vi.fn(async () => setPanels([])) } as never)
      setRuntimeAssets([runtimeAsset('show.py', 'show', false)])
      setCurrentProjectId('p1')
      expect(await applyOpenRequest({ stem: 'show' })).toBe('runtime-uncached')
    }
    beforeEach(() => {
      run.mockReset().mockImplementation(async () => { setRuntimeAssets([runtimeAsset('show.py', 'show')]) })
      // 与真实 store 一样，run 在首次 await 前认领代次，终态带本轮实际产出的描述符。
      useScriptRunStore.setState({ byScript: {}, run: async (script, runConfig) => {
        const state = useScriptRunStore.getState()
        const started = {
          phase: 'starting_runtime' as const, gen: (state.byScript[script]?.gen ?? 0) + 1, runConfig,
          descriptors: [], droppedFigures: 0, error: null, cancelRequested: false,
        }
        useScriptRunStore.setState({ byScript: { [script]: started } })
        await run(script, runConfig)
        if (useScriptRunStore.getState().byScript[script] !== started) return
        const output = descriptor(script, 'show')
        if (runConfig) output.run_config = runConfig
        useScriptRunStore.setState({ byScript: {
          [script]: { ...started, phase: 'captured_one', descriptors: [output] },
        } })
      } })
    })

    it('按钮「运行」：跑这张图的脚本，跑出来后接着把图放上画布并说一句', async () => {
      await uncached()
      expect(formatMessage(useUiStore.getState().status)).toContain('show')
      expect(formatMessage(useUiStore.getState().statusAction?.label ?? null)).toBe('运行')
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => expect(useDocumentStore.getState().doc.objects).toHaveLength(1))
      expect(run).toHaveBeenCalledWith('show.py', null)
      expect((useDocumentStore.getState().doc.objects[0] as { fileId: string }).fileId).toBe('runtime:show.py#show')
      expect(useUiStore.getState().status).toMatchObject({ key: 'handoff.added' })
    })

    it('提示被后来的状态挤到旁边，「运行」照样跑', async () => {
      await uncached()
      const click = useUiStore.getState().statusAction!
      useUiStore.getState().setStatus(msg('handoff.added', { name: 'other' }, 'project'), 'done')
      expect(useUiStore.getState().statusBeside?.statusAction).toBe(click)
      click.run()
      await vi.waitFor(() => expect(useDocumentStore.getState().doc.objects).toHaveLength(1))
      expect(run).toHaveBeenCalledWith('show.py', null)
    })

    it('点的时候已换了项目：不运行、不落图', async () => {
      await uncached()
      const click = useUiStore.getState().statusAction!
      setCurrentProjectId('p2')
      click.run()
      await Promise.resolve()
      expect(run).not.toHaveBeenCalled()
      expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
    })

    it('同项目第二次交接已经换掉提示，旧按钮即使仍在退出动画中也不能提交', async () => {
      await uncached()
      const old = useUiStore.getState().statusAction!
      await uncached()
      const next = useUiStore.getState().statusAction!
      expect(next).not.toBe(old)
      old.run()
      await new Promise((resolve) => setTimeout(resolve, 0))
      expect(run).not.toHaveBeenCalled()
      expect(useUiStore.getState().statusAction).toBe(next)
    })

    it('相同身份但旧清单中的源版本不是本次运行的版本，不能落回画布', async () => {
      await uncached()
      useUiStore.setState({ leftOpen: false, leftTab: 'outline' } as never)
      run.mockImplementation(async () => {
        const previous = runtimeAsset('show.py', 'show')
        previous.descriptor!.source_fingerprint = 'sha256:old'
        setRuntimeAssets([previous])
      })
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => {
        expect(useUiStore.getState().leftOpen || useDocumentStore.getState().doc.objects.length > 0).toBe(true)
      })
      expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
      expect(run).toHaveBeenCalledTimes(1)
    })

    it('提示出来后 A → B → A：旧的运行按钮不能执行脚本或关掉本次提示', async () => {
      await uncached()
      const click = useUiStore.getState().statusAction!
      setCurrentProjectId('p2')
      await uncached()
      const fresh = useUiStore.getState().statusAction!
      expect(fresh).not.toBe(click)
      click.run()
      await new Promise((resolve) => setTimeout(resolve, 0))
      expect(run).not.toHaveBeenCalled()
      expect(useUiStore.getState().statusAction).toBe(fresh)
      expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
    })

    it('脚本已成功，读取结果失败后只重取清单，连续按重试也不重跑脚本', async () => {
      await uncached()
      run.mockImplementation(async () => {
        useRuntimeAssetStore.setState({ assets: [], assetsError: 'offline' })
      })
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => expect(useUiStore.getState().status).toMatchObject({ key: 'assets.loadFailed' }))
      const again = useUiStore.getState().statusAction!
      const refresh = vi.fn(async () => {
        useRuntimeAssetStore.setState({ assetsError: null, assets: [runtimeAsset('show.py', 'show')] })
      })
      useRuntimeAssetStore.setState({ loadAssets: refresh })
      again.run()
      again.run()
      await vi.waitFor(() => expect(useDocumentStore.getState().doc.objects).toHaveLength(1))
      expect(run).toHaveBeenCalledTimes(1)
      expect(refresh).toHaveBeenCalledTimes(1)
      expect(useDocumentStore.getState().doc.objects[0]).toMatchObject({ fileId: 'runtime:show.py#show' })
    })

    it.each(['disk', 'runtime'])('运行后 %s 清单失败时不落同名旧图，也不自动重跑脚本', async (side) => {
      await uncached()
      useUiStore.setState({ leftOpen: false, leftTab: 'outline' } as never)
      run.mockImplementation(async () => {
        setPanels([panel('show.pdf')])
        useAssetStore.setState({ load: vi.fn(async () => {
          useAssetStore.setState({ error: side === 'disk' ? 'offline' : null })
          return null
        }) })
        useRuntimeAssetStore.setState({ assets: [], assetsError: side === 'runtime' ? 'offline' : null })
      })
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => {
        expect(useUiStore.getState().leftOpen || useDocumentStore.getState().doc.objects.length > 0).toBe(true)
      })
      expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
      expect(useUiStore.getState().leftTab).toBe('assets')
      expect(run).toHaveBeenCalledTimes(1)
    })

    it.each(['failed', 'cancelled', 'needs_preparation', 'captured_many'] as const)(
      '脚本 %s 没有产出这张图：清单里即使有同名旧文件也不能落图', async phase => {
        await uncached()
        useUiStore.setState({ leftOpen: false, leftTab: 'outline' } as never)
        run.mockImplementation(async () => {
          const launched = useScriptRunStore.getState().byScript['show.py']
          useScriptRunStore.setState({ byScript: { 'show.py': {
            ...launched,
            phase,
            descriptors: phase === 'captured_many' ? [descriptor('show.py', 'one'), descriptor('show.py', 'two')] : [],
          } } })
          setRuntimeAssets([])
          useAssetStore.setState({ load: vi.fn(async () => setPanels([panel('show.pdf')])) } as never)
        })
        useUiStore.getState().statusAction!.run()
        await vi.waitFor(() => {
          expect(useUiStore.getState().leftOpen || useDocumentStore.getState().doc.objects.length > 0).toBe(true)
        })
        expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
        expect(useUiStore.getState().leftTab).toBe('assets')
        expect(run).toHaveBeenCalledTimes(1)
      },
    )

    it('脚本只经 pyplot 捕获，本轮清单没有描述符：不能拿同名旧 PDF 冒充', async () => {
      await uncached()
      useUiStore.setState({ leftOpen: false, leftTab: 'outline' } as never)
      run.mockImplementation(async () => {
        setRuntimeAssets([])
        useAssetStore.setState({ load: vi.fn(async () => setPanels([panel('show.pdf')])) } as never)
      })
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => {
        expect(useUiStore.getState().leftOpen || useDocumentStore.getState().doc.objects.length > 0).toBe(true)
      })
      expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
      expect(run).toHaveBeenCalledTimes(1)
    })

    it('运行途中换了项目：跑完也不把图放进新项目', async () => {
      await uncached()
      run.mockImplementation(async () => { setCurrentProjectId('p2'); setRuntimeAssets([runtimeAsset('show.py', 'show')]) })
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => expect(run).toHaveBeenCalled())
      await new Promise((r) => setTimeout(r, 10))
      expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
    })

    it('跑完仍没有预览（脚本失败）：不造假面板', async () => {
      await uncached()
      run.mockImplementation(async () => {})
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => expect(run).toHaveBeenCalled())
      await new Promise((r) => setTimeout(r, 10))
      expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
    })

    it('带配置的素材：按它自己的配置跑，按完整 id 找回结果', async () => {
      useAssetStore.setState({ load: vi.fn(async () => setPanels([])) } as never)
      const cfg = { ...runtimeAsset('show.py', 'show', false), run_config: 'cfg-1' }
      const other = { ...runtimeAsset('show.py', 'show'), id: 'runtime:show.py#show@other' }
      setRuntimeAssets([cfg])
      setCurrentProjectId('p1')
      expect(await applyOpenRequest({ stem: 'show' })).toBe('runtime-uncached')
      run.mockImplementation(async () => { setRuntimeAssets([other, { ...runtimeAsset('show.py', 'show'), run_config: 'cfg-1' }]) })
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => expect(useDocumentStore.getState().doc.objects).toHaveLength(1))
      expect(run).toHaveBeenCalledWith('show.py', 'cfg-1')
      expect((useDocumentStore.getState().doc.objects[0] as { fileId: string }).fileId).toBe('runtime:show.py#show')
    })

    it('savefig 的图跑成功后原件在磁盘上、runtime 条目消失：按磁盘路径落图，不误开素材库', async () => {
      await uncached()
      useUiStore.setState({ leftOpen: false, leftTab: 'outline' } as never)
      run.mockImplementation(async () => {
        const started = useScriptRunStore.getState().byScript['show.py']
        useScriptRunStore.setState({ byScript: { 'show.py': {
          ...started, phase: 'captured_one',
          descriptors: [{ ...descriptor('show.py', 'show'), capture_source: 'savefig', original_artifact: 'show.pdf' }],
        } } })
        setRuntimeAssets([])
        useAssetStore.setState({ load: vi.fn(async () => setPanels([panel('show.pdf')])) } as never)
      })
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => expect(useDocumentStore.getState().doc.objects).toHaveLength(1))
      expect((useDocumentStore.getState().doc.objects[0] as { fileId: string }).fileId).toBe('show.pdf')
      expect(useUiStore.getState().leftOpen).toBe(false)
    })

    it('savefig 只产出 PNG 时按本次原件落图，不能优先打开同名 PDF', async () => {
      await uncached()
      run.mockImplementation(async () => {
        const started = useScriptRunStore.getState().byScript['show.py']
        useScriptRunStore.setState({ byScript: { 'show.py': {
          ...started, phase: 'captured_one',
          descriptors: [{ ...descriptor('show.py', 'show'), capture_source: 'savefig', original_artifact: 'show.png' }],
        } } })
        setRuntimeAssets([])
        useAssetStore.setState({ load: vi.fn(async () => setPanels([panel('show.pdf'), panel('show.png')])) } as never)
      })
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => expect(useDocumentStore.getState().doc.objects).toHaveLength(1))
      expect(useDocumentStore.getState().doc.objects[0]).toMatchObject({ fileId: 'show.png' })
    })

    it('运行途中 A → B → A（同 id、代际已变）：不落图、不开素材库', async () => {
      await uncached()
      useUiStore.setState({ leftOpen: false, leftTab: 'outline' } as never)
      run.mockImplementation(async () => {
        useScriptRunStore.setState({ epoch: useScriptRunStore.getState().epoch + 1 } as never)
        setRuntimeAssets([runtimeAsset('show.py', 'show')])
      })
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => expect(run).toHaveBeenCalled())
      await new Promise((r) => setTimeout(r, 10))
      expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
      expect(useUiStore.getState().leftOpen).toBe(false)
    })

    it('同脚本正忙（别的配置在跑）：等它结束再提交这一份，不被 run() 的闸吞掉', async () => {
      await uncached()
      const busy = { phase: 'running', gen: 1, error: null, descriptors: [] }
      useScriptRunStore.setState({ byScript: { 'show.py': busy } } as never)
      useUiStore.getState().statusAction!.run()
      await new Promise((r) => setTimeout(r, 10))
      expect(run).not.toHaveBeenCalled()
      useScriptRunStore.setState({ byScript: {} } as never)
      await vi.waitFor(() => expect(run).toHaveBeenCalledWith('show.py', null))
    })

    it('清单请求复用了运行前的旧快照：再取一次，仍能把跑出的图落上画布', async () => {
      await uncached()
      let calls = 0
      useRuntimeAssetStore.setState({
        loadAssets: vi.fn(async () => {
          calls += 1
          if (calls >= 2) setRuntimeAssets([runtimeAsset('show.py', 'show')])
        }),
      } as never)
      run.mockImplementation(async () => {})
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => expect(useDocumentStore.getState().doc.objects).toHaveLength(1))
    })

    it('脚本失败：打开素材库，让失败原因与重试入口看得见', async () => {
      await uncached()
      useUiStore.setState({ leftOpen: false, leftTab: 'outline' } as never)
      run.mockImplementation(async () => {})
      useUiStore.getState().statusAction!.run()
      await vi.waitFor(() => expect(useUiStore.getState().leftOpen).toBe(true))
      expect(useUiStore.getState().leftTab).toBe('assets')
    })
  })

  it('多 Figure（pick）：打开 Figure 选择器，绝不静默选第一张', async () => {
    useAssetStore.setState({ load: vi.fn(async () => setPanels([])) } as never)
    setRuntimeAssets([runtimeAsset('multi.py', 'FigA'), runtimeAsset('multi.py', 'FigB')])

    const out = await applyOpenRequest({ pick: 'multi.py' })

    expect(out).toBe('picker')
    expect(useFigurePickerStore.getState().script).toBe('multi.py')
    expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
  })

  it('找不到 stem 就说找不到，绝不退而求其次选别的面板', async () => {
    useAssetStore.setState({
      load: vi.fn(async () => setPanels([panel('Other.pdf')])),
    } as never)

    const out = await applyOpenRequest({ stem: 'Fig1' })

    expect(out).toBe('missing')
    expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
    expect(useUiStore.getState().statusTone).toBe('error')
  })

  it('只给目录（无 stem）= 只切项目', async () => {
    const open = vi.fn(async () => ({}) as never)
    useProjectStore.setState({ open } as never)

    expect(await applyOpenRequest({ project: '/other/figures' })).toBe('project-only')
    expect(open).toHaveBeenCalled()
  })

  it('没有项目也没给项目路径：报错而不是静默无事发生', async () => {
    useProjectStore.setState({ phase: 'none', project: null } as never)
    expect(await applyOpenRequest({ stem: 'Fig1' })).toBe('no-project')
    expect(useUiStore.getState().statusTone).toBe('error')
  })

  it('打开项目失败：报错并停下，不去猜面板', async () => {
    useProjectStore.setState({
      open: vi.fn(async () => {
        throw new Error('目录不存在')
      }),
    } as never)

    expect(await applyOpenRequest({ project: '/gone', stem: 'Fig1' })).toBe('failed')
    expect(formatMessage(useUiStore.getState().status)).toContain('目录不存在')
  })

  /**
   * `tavotto run` 的交接。CLI 此刻正阻塞在「Waiting for Tavotto desktop…」
   * 上，用户的 Python 一行都还没跑——所以**每条出口都要把它排进确认队列**，
   * 包括项目没打开 / 打不开的那两条。漏掉哪一条，那个终端就一直挂到
   * attach 超时，而界面上什么都没发生过。
   */
  describe('tavotto run 的交接 ID', () => {
    it('只有 native：排进确认队列，没有面板要落', async () => {
      expect(await applyOpenRequest({ native: NATIVE_ID })).toBe('native-pending')
      expect(receive).toHaveBeenCalledWith(NATIVE_ID)
    })

    it('native 与 stem 同时来：图照常落地，确认队列也照常排', async () => {
      const load = vi.fn(async () => setPanels([panel('Fig1.pdf')]))
      useAssetStore.setState({ load } as never)

      expect(await applyOpenRequest({ stem: 'Fig1', native: NATIVE_ID })).toBe('placed')
      expect(receive).toHaveBeenCalledWith(NATIVE_ID)
      expect(useDocumentStore.getState().doc.objects).toHaveLength(1)
    })

    it('项目还没打开也要排——确认屏自带项目路径，attach 不依赖界面开着谁', async () => {
      useProjectStore.setState({ phase: 'none', project: null } as never)
      expect(await applyOpenRequest({ native: NATIVE_ID })).toBe('native-pending')
      expect(receive).toHaveBeenCalledWith(NATIVE_ID)
    })

    it('项目打不开也要排', async () => {
      useProjectStore.setState({
        open: vi.fn(async () => {
          throw new Error('目录不存在')
        }),
      } as never)
      expect(await applyOpenRequest({ project: '/gone', native: NATIVE_ID })).toBe('failed')
      expect(receive).toHaveBeenCalledWith(NATIVE_ID)
    })

    it('**必须在换项目之后排**：换项目会把 native 会话状态整个换代掉', async () => {
      const order: string[] = []
      useProjectStore.setState({
        open: vi.fn(async () => {
          order.push('open')
          return {} as never
        }),
      } as never)
      receive.mockImplementation(async () => {
        order.push('receive')
      })
      await applyOpenRequest({ project: '/other/figures', native: NATIVE_ID })
      expect(order).toEqual(['open', 'receive'])
    })

    it('没有 native 时一次都不碰确认队列', async () => {
      const load = vi.fn(async () => setPanels([panel('Fig1.pdf')]))
      useAssetStore.setState({ load } as never)
      await applyOpenRequest({ stem: 'Fig1' })
      expect(receive).not.toHaveBeenCalled()
    })
  })
})


/**
 * 重复交接命中已显示的面板：前端只选中、不会渲染，必须显式回一条确认（#1154），
 * 否则 CLI 白等满预算。后端的 `parse_ack` 是这份请求体的同源。
 */
describe('applyOpenRequest：重复交接的显示确认', () => {
  const ACK_URL = '/api/handoff/display-ack'
  let fetchSpy: { mock: { calls: [unknown, unknown?][] }; mockClear(): void; mockRestore(): void; mockRejectedValue(v: unknown): void }

  const acks = () =>
    fetchSpy.mock.calls
      .filter(([url]) => String(url).includes(ACK_URL))
      .map(([, init]) => JSON.parse(String((init as RequestInit).body)))

  /** 先落一张图（首次交接），再让它的渲染态长成 `entry`，清掉首次交接发过的东西 */
  async function landWithRender(entry: Record<string, unknown> | null) {
    setPanels([panel('Fig1.pdf')])
    useAssetStore.setState({ load: vi.fn(async () => {}) } as never)
    await applyOpenRequest({ stem: 'Fig1' })
    const obj = useDocumentStore.getState().doc.objects[0] as never
    useRenderStore.setState({
      byKey: entry
        ? { [renderKeyOf(obj)]: { ...emptyRender, fileId: 'Fig1.pdf', ...entry } }
        : {},
    } as never)
    fetchSpy.mockClear()
    return obj as { overrides: unknown[] }
  }

  beforeEach(() => {
    fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response('{"ok":true}', { status: 200 })) as never
    useRenderStore.setState({ byKey: {}, latest: {} } as never)
  })
  afterEach(() => fetchSpy.mockRestore())

  it('上一次渲染成功：发一次 ok + manifest 元素数', async () => {
    const obj = await landWithRender({})
    useRenderStore.setState({
      byKey: {
        [renderKeyOf(obj as never)]: {
          ...emptyRender,
          fileId: 'Fig1.pdf',
          status: 'ready',
          manifest: { elements: [{}, {}, {}] },
          lastPatches: JSON.stringify(obj.overrides),
        },
      },
    } as never)

    expect(await applyOpenRequest({ stem: 'Fig1' })).toBe('selected')

    expect(acks()).toEqual([{ id: 'Fig1.pdf', status: 'ok', manifest_elements: 3 }])
    const [, init] = fetchSpy.mock.calls.find(([u]) => String(u).includes(ACK_URL))!
    expect((init as RequestInit).method).toBe('POST')
  })

  it('上一次渲染失败：failed + 稳定 code', async () => {
    await landWithRender({ status: 'error', code: 'engine_files_incomplete' })
    await applyOpenRequest({ stem: 'Fig1' })
    expect(acks()).toEqual([{ id: 'Fig1.pdf', status: 'failed', code: 'engine_files_incomplete' }])
  })

  it('失败但已过期（源文件改过、替换渲染未开始）：不发，等替换渲染自己写结论', async () => {
    await landWithRender({ status: 'error', code: 'engine_files_incomplete', stale: true })
    await applyOpenRequest({ stem: 'Fig1' })
    expect(acks()).toEqual([])
  })

  it('失败却没有 code：落成 render_failed，不发空串', async () => {
    await landWithRender({ status: 'error', code: '' })
    await applyOpenRequest({ stem: 'Fig1' })
    expect(acks()).toEqual([{ id: 'Fig1.pdf', status: 'failed', code: 'render_failed' }])
  })

  it('显示着但不是这一版的精确渲染（过期）：displayed，不冒充 ok', async () => {
    const obj = await landWithRender({})
    useRenderStore.setState({
      byKey: {
        [renderKeyOf(obj as never)]: {
          ...emptyRender,
          fileId: 'Fig1.pdf',
          status: 'ready',
          stale: true,
          manifest: { elements: [{}] },
          lastPatches: JSON.stringify(obj.overrides),
        },
      },
    } as never)
    await applyOpenRequest({ stem: 'Fig1' })
    expect(acks()).toEqual([{ id: 'Fig1.pdf', status: 'displayed' }])
  })

  it('正在渲染 / 还没渲染过：不发（那次渲染自己会记结论）', async () => {
    await landWithRender({ status: 'rendering' })
    await applyOpenRequest({ stem: 'Fig1' })
    expect(acks()).toEqual([])

    useRenderStore.setState({ byKey: {} } as never)
    await applyOpenRequest({ stem: 'Fig1' })
    expect(acks()).toEqual([])
  })

  it('runtime 素材的重复交接同样回确认（带 runtime id）', async () => {
    setRuntimeAssets([runtimeAsset('show.py', 'show')])
    useAssetStore.setState({ load: vi.fn(async () => {}) } as never)
    await applyOpenRequest({ stem: 'show' })
    const obj = useDocumentStore.getState().doc.objects[0] as never
    useRenderStore.setState({
      byKey: { [renderKeyOf(obj)]: { ...emptyRender, status: 'error', code: 'missing_dependency' } },
    } as never)
    fetchSpy.mockClear()

    expect(await applyOpenRequest({ stem: 'show' })).toBe('selected')

    expect(acks()).toEqual([
      { id: 'runtime:show.py#show', status: 'failed', code: 'missing_dependency' },
    ])
  })

  it('不是重复交接（这次才把图放进来）：即使这张图有渲染态也不发', async () => {
    // 同键的渲染态已在（别处画过）：若把 placed 也当重复交接，就会误发 ok/failed
    useRenderStore.setState({
      byKey: {
        [renderKey('Fig1.pdf', [])]: { ...emptyRender, fileId: 'Fig1.pdf', status: 'error', code: 'x_err' },
      },
    } as never)
    setPanels([panel('Fig1.pdf')])
    useAssetStore.setState({ load: vi.fn(async () => {}) } as never)
    expect(await applyOpenRequest({ stem: 'Fig1' })).toBe('placed')
    expect(acks()).toEqual([])
  })

  it('找不到这张图：不发', async () => {
    setPanels([])
    useAssetStore.setState({ load: vi.fn(async () => {}) } as never)
    expect(await applyOpenRequest({ stem: 'Nope' })).toBe('missing')
    expect(acks()).toEqual([])
  })

  it('确认请求失败不影响交接结果（老后端 404 / 断网）', async () => {
    await landWithRender({ status: 'error', code: 'x_err' })
    fetchSpy.mockRejectedValue(new TypeError('offline'))
    expect(await applyOpenRequest({ stem: 'Fig1' })).toBe('selected')
  })
})
