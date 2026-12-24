/**
 * 工作区上下文栏（审计 T01）。验收原话：**每次都能指出当前对象和修改范围；
 * 切换模式时画布不意外移动**。
 *
 * 「我在改哪一层」此前散在三处：顶栏一个「快速编辑」标签兼返回按钮、画布上方
 * 一条「图内编辑：Fig2 / 返回画布 Esc」、快速编辑另有一条带「画布排版」出口。
 * 这里量的是**只剩一个主返回入口**、面包屑从图到对象、以及教程锚点还挂在真
 * 按钮上（`docs/adr/0040` 明说锚点是稳定的 `data-*`，改名就把教程打断）。
 *
 * 视口那一条在 `store/workspace.test.ts`——它是 store 层的事实，不是渲染。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal, t } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { WorkspaceContextBar } from './WorkspaceContextBar'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { CONTEXT_BAR_FIT_CLEARANCE, useViewportStore } from '@/store/viewportStore'
import { useWorkspaceStore } from '@/store/workspace'
import { seedExactRender } from '@/test/renderFixtures'
import { emptyProject, type CanvasObject, type PanelObject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
globalThis.fetch = vi.fn(async () => new Response('{}', { status: 200 })) as typeof fetch

const panel: PanelObject = {
  id: 'p1',
  type: 'panel',
  name: 'Fig2_correlation',
  fileId: 'Fig2_correlation.pdf',
  fileKind: 'pdf',
  nativeW: 80,
  nativeH: 60,
  overrides: [],
  x: 10,
  y: 10,
  w: 80,
  h: 60,
  script: 'fig2.py',
} as PanelObject

const manifest = {
  stem: 'Fig2_correlation',
  size_mm: [80, 60],
  elements: [
    { gid: 'figure', role: 'figure', label: '整张图', bbox: [0, 0, 1, 1], draggable: false, editable: [] },
    {
      gid: 'axes_0.yticks',
      role: 'ticks',
      label: 'Y 刻度',
      bbox: [0.05, 0.1, 0.05, 0.8],
      draggable: false,
      editable: [{ prop: 'fontsize', type: 'number', value: 7 }],
    },
  ],
}

let host: HTMLDivElement
let root: Root

async function mount() {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <WorkspaceContextBar />
      </TooltipProvider>,
    )
  })
  await act(async () => {})
}

const bar = () => host.querySelector('[data-workspace-context-bar]') as HTMLElement | null
const backBtns = () => [...host.querySelectorAll('[data-context-back]')] as HTMLElement[]
const objectCrumb = () => host.querySelector('[data-context-object]')?.textContent ?? null
const anchors = () =>
  [...host.querySelectorAll('[data-onboarding-anchor]')].map(
    (n) => (n as HTMLElement).dataset.onboardingAnchor,
  )

async function seed() {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_ctxbar')
  useDocumentStore.getState().commit(literal('准备'), (d) => {
    d.objects = [panel as CanvasObject]
  })
  useAssetStore.setState({
    byId: { 'Fig2_correlation.pdf': { id: 'Fig2_correlation.pdf', mtime: 1 } },
  } as never)
  seedExactRender(panel, manifest as never)
}

beforeEach(async () => {
  document.body.innerHTML = ''
  localStorage.clear()
  useWorkspaceStore.getState().clear()
  useUiStore.setState({ elementPanelId: null, selectedGids: [] })
  useSelectionStore.getState().clear()
  await seed()
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

describe('什么时候出现', () => {
  it('画布排版且没进图内编辑：不出现（顶栏已经说了在哪份文档）', async () => {
    await mount()
    expect(bar()).toBeNull()
  })

  it('图内编辑：出现，模式记为 layout（还在画布这一层）', async () => {
    useUiStore.getState().setElementPanel('p1')
    await mount()
    expect(bar()?.dataset.workspaceMode).toBe('layout')
    // 浮动外观三档（2026-10-07 设计审计 §10.1）：一行的浮动条是胶囊
    expect(bar()!.className).toContain('rounded-full')
  })

  it('单图编辑时取景给浮条让出顶边；不在单图编辑或卸载后归零', async () => {
    const clear = () => useViewportStore.getState().fitTopClear
    await mount()
    expect(clear()).toBe(0)
    await act(async () => useWorkspaceStore.getState().enterFastEdit('p1'))
    expect(clear()).toBe(CONTEXT_BAR_FIT_CLEARANCE)
    await act(async () => useWorkspaceStore.setState({ mode: 'layout' }))
    expect(clear()).toBe(0)
  })

  it('快速编辑：出现，模式记为 fast_edit', async () => {
    useWorkspaceStore.getState().enterFastEdit('p1')
    await mount()
    expect(bar()?.dataset.workspaceMode).toBe('fast_edit')
  })
})

describe('返回入口只有一个', () => {
  it('图内编辑态里整条栏上只有一颗返回按钮', async () => {
    useUiStore.getState().setElementPanel('p1')
    await mount()
    expect(backBtns()).toHaveLength(1)
    expect(backBtns()[0].textContent).toContain(t('stage.backToCanvas', { ns: 'workspace' }))
  })

  it('单图编辑态里没在图内编辑：没有出口按钮（没有「排版」可回，面包屑照常）', async () => {
    useWorkspaceStore.getState().enterFastEdit('p1')
    await mount()
    expect(bar()).not.toBeNull()
    expect(backBtns()).toHaveLength(0)
  })

  it('单图编辑态里在图内编辑：整条栏上只有一颗，说「退出图内编辑」', async () => {
    useWorkspaceStore.getState().enterFastEdit('p1')
    useUiStore.getState().setElementPanel('p1')
    await mount()
    expect(backBtns()).toHaveLength(1)
    expect(backBtns()[0].textContent).toContain(t('stage.exitElementEdit', { ns: 'workspace' }))
  })

  it('图内编辑的返回：退出图内编辑并选中那个面板，属性页落在面板上', async () => {
    useUiStore.getState().setElementPanel('p1')
    await mount()
    await act(async () => (backBtns()[0] as HTMLButtonElement).click())
    expect(useUiStore.getState().elementPanelId).toBeNull()
    expect(useSelectionStore.getState().ids).toEqual(['p1'])
  })

  it('单图编辑里图内编辑的出口：退出图内编辑并选中该面板，模式不变（仍是单图编辑）', async () => {
    useWorkspaceStore.getState().enterFastEdit('p1')
    useUiStore.getState().setElementPanel('p1')
    await mount()
    await act(async () => (backBtns()[0] as HTMLButtonElement).click())
    expect(useUiStore.getState().elementPanelId).toBeNull()
    expect(useSelectionStore.getState().ids).toEqual(['p1'])
    expect(useWorkspaceStore.getState().mode).toBe('fast_edit')
  })

  it('图内编辑时返回按钮把 Esc 写在脸上（键盘那条路还在）', async () => {
    useUiStore.getState().setElementPanel('p1')
    await mount()
    expect(backBtns()[0].textContent).toContain(t('keycap.esc', { ns: 'common' }))
  })
})

describe('出口按所在模式换文案，动作相同（退出图内编辑）', () => {
  const label = () => backBtns()[0].textContent ?? ''

  it('排版里的图内编辑：「返回画布」', async () => {
    useUiStore.getState().setElementPanel('p1')
    await mount()
    expect(label()).toContain(t('stage.backToCanvas', { ns: 'workspace' }))
    expect(label()).not.toContain(t('stage.exitElementEdit', { ns: 'workspace' }))
    expect(backBtns()[0].hasAttribute('data-context-back-kind'), '不再有 return / forward 两种来源').toBe(false)
  })

  it('单图编辑里的图内编辑：「退出图内编辑」', async () => {
    useWorkspaceStore.getState().enterFastEdit('p1')
    useUiStore.getState().setElementPanel('p1')
    await mount()
    expect(label()).toContain(t('stage.exitElementEdit', { ns: 'workspace' }))
  })

  it('两种模式点击都是：退出图内编辑、选中该面板', async () => {
    for (const fast of [true, false]) {
      useWorkspaceStore.getState().clear()
      useSelectionStore.getState().clear()
      if (fast) useWorkspaceStore.getState().enterFastEdit('p1')
      useUiStore.getState().setElementPanel('p1')
      await mount()
      await act(async () => (backBtns()[0] as HTMLButtonElement).click())
      expect(useUiStore.getState().elementPanelId).toBeNull()
      expect(useSelectionStore.getState().ids).toEqual(['p1'])
      await act(async () => root.unmount())
      host.remove()
    }
    await mount() // 交给 afterEach 卸载
  })
})

describe('面包屑：图 / 当前对象', () => {
  it('图名始终在；没选元素时第二级是「整张图」（与右栏头部同一个词）', async () => {
    useUiStore.getState().setElementPanel('p1')
    await mount()
    expect(bar()?.textContent).toContain('Fig2_correlation')
    expect(objectCrumb()).toBe(t('role.figure', { ns: 'inspector' }))
  })

  it('选中图内元素后第二级说的是那个对象', async () => {
    useUiStore.getState().setElementPanel('p1')
    await mount()
    await act(async () => useUiStore.getState().setSelectedGid('axes_0.yticks'))
    expect(objectCrumb()).toBe('Y 刻度')
  })

  it('多选时说数量，不挑一个冒充全部', async () => {
    useUiStore.getState().setElementPanel('p1')
    await mount()
    await act(async () => useUiStore.setState({ selectedGids: ['figure', 'axes_0.yticks'] }))
    expect(objectCrumb()).toBe(t('elementsSelected', { ns: 'inspector', count: 2 }))
  })

  it('没进图内编辑时不显示对象那一级（快速编辑但只排版）', async () => {
    useWorkspaceStore.getState().enterFastEdit('p1')
    useUiStore.setState({ elementPanelId: null, selectedGids: ['axes_0.yticks'] })
    await mount()
    expect(objectCrumb()).toBeNull()
  })

  it('界面上不出现 gid（ADR 0030：普通界面不摆内部标识）', async () => {
    useWorkspaceStore.getState().enterFastEdit('p1')
    useUiStore.getState().setElementPanel('p1')
    await mount()
    await act(async () => useUiStore.getState().setSelectedGid('axes_0.yticks'))
    expect(bar()?.textContent).not.toContain('axes_0')
  })
})

describe('教程锚点还挂在真按钮上（ADR 0040）', () => {
  it('单图编辑态不摆锚点：`to-layout` 随「回排版」出口一起删了（没有排版可回）', async () => {
    useWorkspaceStore.getState().enterFastEdit('p1')
    useUiStore.getState().setElementPanel('p1')
    await mount()
    expect(anchors()).toEqual([])
    expect(host.querySelector('[data-onboarding-anchor="to-layout"]')).toBeNull()
  })

  it('画布排版态不摆锚点（那一屏没有这个动作）', async () => {
    useUiStore.getState().setElementPanel('p1')
    await mount()
    expect(anchors()).toEqual([])
  })
})

/**
 * 2026-09-14 审计 A9：<1024 的覆盖式侧栏压在画布上，浮条得按剩下的宽度居中，
 * 别让「添加到画布」与 Esc 出口被右栏盖住。停靠布局不用让。
 */
describe('覆盖式侧栏下让位', () => {
  it('narrow + 右栏开着：容器右侧留出右栏宽度；wide 下不留', async () => {
    useUiStore.setState({ elementPanelId: 'p1', selectedGids: [], layout: 'narrow', rightOpen: true, rightWidth: 336, leftOpen: false })
    await mount()
    const wrap = bar()!.parentElement as HTMLElement
    expect(wrap.style.paddingRight).toBe('340px')
    await act(async () => root.unmount())
    useUiStore.setState({ layout: 'wide', rightOpen: true, rightWidth: 336 })
    await mount()
    expect((bar()!.parentElement as HTMLElement).style.paddingRight).toBe('')
  })
})

describe('组内编辑（ADR 0191）', () => {
  it('排版里进了组：同一条浮条说「组内编辑」，出口是「退出组内编辑」，点了回到顶层', async () => {
    const { useIsolationStore } = await import('@/store/isolationStore')
    useDocumentStore.getState().commit(literal('组'), (d) => {
      d.objects.push(
        { id: 'a', type: 'shape', shape: 'rect', x: 0, y: 0, w: 5, h: 5, strokePt: 1, color: '#000', fill: null, groupId: 'g' } as CanvasObject,
        { id: 'b', type: 'shape', shape: 'rect', x: 9, y: 0, w: 5, h: 5, strokePt: 1, color: '#000', fill: null, groupId: 'g' } as CanvasObject,
      )
    })
    useIsolationStore.getState().enter(['g'])
    await mount()
    expect(bar()).not.toBeNull()
    expect(objectCrumb()).toBe(t('isolation.label', { ns: 'workspace' }))
    const exit = host.querySelector<HTMLElement>('[data-exit-isolation]')!
    expect(exit.textContent).toContain(t('isolation.exit', { ns: 'workspace' }))
    await act(async () => exit.click())
    expect(useIsolationStore.getState().path).toEqual([])
    expect(bar()).toBeNull()
  })

  it('组有名字：面包屑写组名（内层有名字用内层的），没有名字照旧「组内编辑」', async () => {
    const { useIsolationStore } = await import('@/store/isolationStore')
    const rect = (id: string, over: Record<string, unknown>) =>
      ({ id, type: 'shape', shape: 'rect', x: 0, y: 0, w: 5, h: 5, strokePt: 1, color: '#000', fill: null, ...over }) as unknown as CanvasObject
    useDocumentStore.getState().commit(literal('组'), (d) => {
      d.objects.push(
        rect('a', { groupId: 'g2', groupPath: ['g1', 'g2'], groupNames: { g1: '机理图', g2: '细胞膜' } }),
        rect('b', { groupId: 'g1', groupNames: { g1: '机理图' } }),
      )
    })
    useIsolationStore.getState().enter(['g1', 'g2'])
    await mount()
    expect(objectCrumb()).toBe('细胞膜')
    await act(async () => useIsolationStore.getState().enter(['g1']))
    expect(objectCrumb()).toBe('机理图')
    useDocumentStore.getState().commit(literal('改名'), (d) => {
      for (const o of d.objects) delete o.groupNames
    })
    await act(async () => {})
    expect(objectCrumb()).toBe(t('isolation.label', { ns: 'workspace' }))
    useIsolationStore.getState().clear()
  })

  it('组已经不在了（被拆 / 被删）：不出现', async () => {
    const { useIsolationStore } = await import('@/store/isolationStore')
    useIsolationStore.getState().enter(['gone'])
    await mount()
    expect(bar()).toBeNull()
    useIsolationStore.getState().clear()
  })
})

describe('「单独编辑」入口（#3004）：拖边改图幅 / ⌥ 拖边改留白只在单图编辑里', () => {
  const alone = () => host.querySelector('[data-edit-alone]') as HTMLButtonElement | null

  it('多图排版里的图内编辑：右端有「单独编辑」，且它不算出口（返回钮仍只有一颗）', async () => {
    useDocumentStore.getState().commit(literal('第二张'), (d) => {
      d.objects.push({ ...panel, id: 'p2', x: 100 } as CanvasObject)
    })
    useUiStore.getState().setElementPanel('p1')
    await mount()
    expect(alone()?.textContent).toBe(t('stage.editAlone', { ns: 'workspace' }))
    expect(backBtns()).toHaveLength(1)
    // 只有一行：装不下时截断名字，不把这颗钮折到第二行
    expect(alone()!.closest('.flex-wrap')).toBeNull()
    // 一句话说清去哪、能做什么（⌥ 的写法随平台，由 ALT 给）
    expect(alone()!.title).toContain(t('stage.editAloneTip', { ns: 'workspace', alt: 'ALT' }).split('ALT')[0])
  })

  it('单图编辑里（图内编辑与否）与没进图内编辑时都没有它', async () => {
    useWorkspaceStore.getState().enterFastEdit('p1')
    useUiStore.getState().setElementPanel('p1')
    await mount()
    expect(alone()).toBeNull()
  })

  it('点它 → 面板被带到自己的单图画布（真动作：模式变 fast_edit），不是只退出图内编辑', async () => {
    const second = { ...panel, id: 'p2', x: 100 } as PanelObject
    useDocumentStore.getState().commit(literal('第二张'), (d) => {
      d.objects.push(second as CanvasObject)
    })
    useUiStore.getState().setElementPanel('p1')
    await mount()
    const canvases = useDocumentStore.getState().canvases.length
    await act(async () => alone()!.click())
    expect(useDocumentStore.getState().canvases.length).toBe(canvases + 1)
    expect(useWorkspaceStore.getState().mode).toBe('fast_edit')
    expect(alone()).toBeNull() // 到了单图编辑，入口自己消失
  })
})
