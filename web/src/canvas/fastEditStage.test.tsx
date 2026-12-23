/**
 * 快速编辑工作区这一屏（Prompt 09）。
 *
 * 判据全部打在**看得见的差别**上，而不是"模式变量是不是那个值"——后者
 * 由 `store/workspace.test.ts` 看护，在这里再断言一遍等于同一条保证有两个
 * 实现，谁坏了都不会红。这里问的是三件事：
 *
 * 1. 这一屏只画那一张图（页面纸、网格、别的对象都让开）；
 * 2. 单图编辑没有「回排版」「添加到画布」（模式由图数推出：第二张图进来才是多图排版）；
 * 3. **文档一个字节没动**——快速编辑是一种看法，不是一次编辑。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { CanvasStage } from './CanvasStage'
import { NotificationRail } from '@/components/StatusBar'
import { literal } from '@/i18n'
import { DURATION } from '@/lib/motion'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useAssetStore } from '@/store/assetStore'
import { useExitNoticeStore } from '@/store/exitNoticeStore'
import { useDocumentStore } from '@/store/documentStore'
import { useHintStore } from '@/lib/onboarding/hints'
import { useInteractionStore } from '@/store/interactionStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { addFigureToLayout, openFastEdit, startWorkspaceModeSync, useWorkspaceStore } from '@/store/workspace'
import { emptyProject } from '@/types/document'
import type { PanelInfo } from '@/lib/api'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

/** jsdom 没有 ResizeObserver；CanvasStage 的视口上报靠它 */
class NoopResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = NoopResizeObserver as unknown as typeof ResizeObserver

const info = (id: string, script?: string): PanelInfo => ({
  id,
  name: id.replace(/\.[^.]+$/, ''),
  folder: '.',
  kind: 'pdf',
  native_w_mm: 80,
  native_h_mm: 60,
  mtime: 1,
  ...(script ? { script } : {}),
})

let container: HTMLDivElement
let root: Root
let stopModeSync: () => void = () => {}

const mount = () =>
  act(() => {
    root.render(
      <TooltipProvider>
        <CanvasStage />
      </TooltipProvider>,
    )
  })

beforeEach(async () => {
  localStorage.clear()
  URL.createObjectURL = vi.fn(() => 'blob:mock/1')
  useWorkspaceStore.getState().clear()
  useUiStore.getState().setElementPanel(null)
  useUiStore.setState({ status: null }) // 前一条用例的「已进入多图排版」通知不带进来
  const a = info('a.pdf', 'fig.py')
  const b = info('b.pdf', 'fig.py')
  useAssetStore.setState({ panels: [a, b], byId: { 'a.pdf': a, 'b.pdf': b } })
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_stage')
  // 模式由图数推出：挂上真订阅，加图 / 撤销就和应用里一样切模式
  stopModeSync = startWorkspaceModeSync()
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  stopModeSync()
  act(() => root.unmount())
  container.remove()
})

const objectIds = () =>
  [...container.querySelectorAll('[data-object-id]')].map((el) =>
    el.getAttribute('data-object-id'),
  )

describe('快速编辑这一屏', () => {
  it('面板选中框只认选中，单图没有缩放手柄，悬停不算选中', async () => {
    act(() => openFastEdit('a.pdf'))
    await mount()
    const id = useWorkspaceStore.getState().activePanelId!
    const outlines = () => [...container.querySelectorAll('[data-selected-panel-outline]')]
    act(() => {
      useUiStore.getState().setElementPanel(null)
      useSelectionStore.getState().clear()
      useInteractionStore.getState().setHover(id)
    })
    expect(outlines()).toHaveLength(0)
    act(() => useSelectionStore.getState().set([id]))
    expect(container.querySelector('[data-handle]')).toBeNull()
    expect(outlines()).toHaveLength(1)
    expect(outlines()[0].getAttribute('data-selected-panel-outline')).toBe(id)
    expect(outlines()[0].getAttribute('stroke')).toBe('var(--color-sel)')
    act(() => {
      useSelectionStore.getState().clear()
      useInteractionStore.getState().setHover(null)
    })
    expect(outlines()).toHaveLength(0)
  })

  it('画这张画布上的全部对象（图 + 标注），页面纸让开', async () => {
    act(() => openFastEdit('a.pdf'))
    act(() => {
      useDocumentStore.getState().commit(literal('文字'), (d) => {
        d.objects.push({
          id: 't1', type: 'text', text: '图注', sizePt: 6, bold: false, color: '#000000', align: 'left', x: 5, y: 5, w: 20, h: 6,
        })
      })
    })
    await mount()

    const active = useWorkspaceStore.getState().activePanelId
    expect(useWorkspaceStore.getState().mode).toBe('fast_edit')
    expect(objectIds().sort()).toEqual([active, 't1'].sort())
    // 页面纸（PageSheet）是排版的语言：这一屏上不该有它
    expect(container.querySelector('[data-page-sheet]')).toBeNull()
  })

  it('单图编辑里隐藏唯一的图：模式不变、不画白色背纸；取消隐藏背纸回来', async () => {
    act(() => openFastEdit('a.pdf'))
    await mount()
    const id = useWorkspaceStore.getState().activePanelId!
    const setHidden = (hidden: boolean) =>
      act(() => {
        useDocumentStore.getState().commit(literal('隐藏'), (d) => {
          d.objects.find((o) => o.id === id)!.hidden = hidden
        })
      })
    expect(container.querySelector('[data-fast-edit-paper]')).not.toBeNull()
    setHidden(true)
    expect(useWorkspaceStore.getState().mode).toBe('fast_edit')
    expect(container.querySelector('[data-fast-edit-paper]'), '图隐藏了，背纸不该还留一块白矩形').toBeNull()
    setHidden(false)
    expect(container.querySelector('[data-fast-edit-paper]')).not.toBeNull()
  })

  it('第二张图进来 = 多图排版：画整张版', async () => {
    act(() => {
      openFastEdit('a.pdf')
      addFigureToLayout('b.pdf')
    })
    await mount()
    expect(useWorkspaceStore.getState().mode).toBe('layout')
    expect(objectIds()).toHaveLength(2)
    expect(container.querySelector('[data-page-sheet]')).not.toBeNull()
    // 排版里图坐在页面纸上，不另垫一张
    expect(container.querySelector('[data-fast-edit-paper]')).toBeNull()
  })

  it('没有页面纸，但当前那张图底下垫一张与它同框的纸（图是印刷品：暗色主题里透明底的图也不落在深色画布上）', async () => {
    act(() => openFastEdit('a.pdf'))
    await mount()
    const active = useWorkspaceStore.getState().activePanelId
    const obj = container.querySelector<HTMLElement>(`[data-object-id="${active}"]`)!
    const paper = container.querySelector<HTMLElement>('[data-fast-edit-paper]')
    expect(paper, '纸').not.toBeNull()
    expect(paper!.className).toContain('bg-paper')
    for (const k of ['left', 'top', 'width', 'height'] as const) expect(paper!.style[k], k).toBe(obj.style[k])
    // 纸在图的下面：同一个世界层里排在前面
    expect(paper!.compareDocumentPosition(obj) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('单图编辑没有「回排版」：不在图内编辑时没有出口，在图内编辑时只有一颗（退出图内编辑）；也没有「添加到画布」', async () => {
    act(() => openFastEdit('a.pdf'))
    act(() => useUiStore.getState().setElementPanel(null))
    await mount()
    expect(container.querySelectorAll('[data-context-back]')).toHaveLength(0)
    act(() => useUiStore.getState().setElementPanel(useWorkspaceStore.getState().activePanelId))
    expect(container.querySelectorAll('[data-context-back]')).toHaveLength(1)
    expect(container.querySelector('[data-onboarding-anchor="add-to-layout"]')).toBeNull()
    const labels = [...container.querySelectorAll('button')].map((b) => b.textContent ?? '')
    expect(labels.some((l) => l.includes('添加到画布'))).toBe(false)
  })

  it('单图 → 多图 → 单图（撤销第二张）不动文档：对象、位置、历史长度全都一样', async () => {
    act(() => openFastEdit('a.pdf'))
    await mount()
    const before = JSON.stringify(useDocumentStore.getState().doc)
    const past = useDocumentStore.getState().past.length

    act(() => void addFigureToLayout('b.pdf'))
    expect(useWorkspaceStore.getState().mode).toBe('layout')
    act(() => useDocumentStore.getState().undo())
    expect(useWorkspaceStore.getState().mode).toBe('fast_edit')

    expect(JSON.stringify(useDocumentStore.getState().doc)).toBe(before)
    expect(useDocumentStore.getState().past.length).toBe(past)
  })

  /**
   * 2026-09-11 组件工作台批次改版了上下文栏：这一屏**不再打印任何毫米尺寸**
   * （`fastEdit.size*` 那八个键随之删除），尺寸与来源在导出对话框里说。
   * 原来那三条（假定密度 / 上次已知 / 尺寸未知）守的是「不显示一个编出来的尺寸」，
   * 现在的形态下判据变成：三种来源都不该在这一屏冒出一个 mm 数。
   */
  it('位图没写物理密度：不在这一屏冒出一个按假定密度算出来的毫米尺寸', async () => {
    const r = {
      ...info('r.png'),
      kind: 'raster' as const,
      original_spec: {
        source_kind: 'raster' as const,
        logical_w_mm: 50.8,
        logical_h_mm: 25.4,
        px_w: 1200,
        px_h: 600,
        dpi: 600,
        dpi_source: 'assumed' as const,
        viewport_pt: null,
        transparent: false,
      },
    }
    useAssetStore.setState({ panels: [r], byId: { 'r.png': r } })
    act(() => openFastEdit('r.png'))
    await mount()
    expect(container.textContent).not.toContain('50.8')
    expect(container.textContent).not.toContain('mm')
  })

  it('源文件不在了：不显示一个陈旧的尺寸', async () => {
    act(() => openFastEdit('a.pdf'))
    // 素材从清单里消失（文件被删 / 网盘掉线）——文档里那个面板一个字节没动
    useAssetStore.setState({ panels: [], byId: {} })
    await mount()
    expect(container.textContent).not.toContain('mm')
  })

  it('一个来源都没有时不显示一个编出来的尺寸', async () => {
    // 素材清单里有这张图（所以打得开），但它一个尺寸维度都没有
    const blank = { ...info('x.pdf', 'fig.py'), native_w_mm: 0, native_h_mm: 0 }
    useAssetStore.setState({ panels: [blank], byId: { 'x.pdf': blank } })
    act(() => openFastEdit('x.pdf'))
    await mount()
    expect(container.textContent).not.toContain('mm')
    expect(container.textContent).not.toContain('0 ×')
  })

  it('没有源脚本的图：说清原因并给出下一步，不画成错误', async () => {
    const c = info('c.pdf')
    useAssetStore.setState({ panels: [c], byId: { 'c.pdf': c } })
    act(() => openFastEdit('c.pdf'))
    await mount()
    expect(container.textContent).toContain('连接源脚本')
  })
})

/**
 * UI 审计 T06：「编辑原图」把还不在文档里的图加进来时，浮动条常驻一行说明
 * （撤销即移除）；图本来就在文档里 / 回排版再进来时没有这一行。
 * 用 DOM 断言而不是 store 字段：store 那一维在 workspace.test.ts 里钉。
 */
describe('「刚为编辑加入本文档」的说明', () => {
  // 可见的那条在通知轨里（二审 D1：不再常驻在上下文栏第二行），与画布一起挂上
  const mountWithRail = () =>
    act(() => {
      root.render(
        <TooltipProvider>
          <CanvasStage />
          <NotificationRail />
        </TooltipProvider>,
      )
    })
  const note = () => container.querySelector('[data-fast-edit-added-note]')
  /** 通知轨的 toast 退场要保活 90ms（usePresence）：「消失」= 已卸载，或正在播退场 */
  const noteGone = () => note() === null || note()!.getAttribute('data-state') === 'closed'

  it('加进来的那一次显示；第二张图进来切成多图排版后它收起，再打开同一张（已在文档里）不显示', async () => {
    act(() => openFastEdit('a.pdf'))
    await mountWithRail()
    expect(note()).not.toBeNull()
    // 写出新画布的名字；动作叫「撤销」（用户 2026-10-31 UI 审计 B6 拍板；行为不变：撤销放进去的图）
    expect(note()!.textContent).toMatch(/已在新画布「.+」里打开/)
    expect(note()!.querySelector('button')?.textContent).toBe('撤销')

    act(() => void addFigureToLayout('b.pdf'))
    act(() => openFastEdit('a.pdf'))
    expect(noteGone()).toBe(true)
  })

  /**
   * 活动区必须**先在、后变**，而且要在**主路径**上成立。
   *
   * 读屏播报的是活动区**内容的变化**：把一个已经填好字的 `role="status"` 整个插
   * 进 DOM，各家 AT 行为不一致、很可能一声不吭。所以这条钉的不是「有没有这段
   * 文字」（那一维上面两条钉了），而是「用户真正走的那条路上，区比内容先在」。
   *
   * **主路径 = 排版模式下点素材卡的「编辑原图」，那张图还不在文档里**：
   * `openFastEdit` 同时建面板 + 切模式。这条路径上区必须**早就在**了——所以它
   * 挂在常驻的 `CanvasStage` 上，不在上下文条（`WorkspaceContextBar`）里——后者
   * 正是这一刻才挂上的，区跟它一起插进来的话就是「带着内容整个插入」，等于没做。
   *
   * 不用「回排版再进来」那种往返来钉：上下文条往返一次必然重挂，那条路径上的
   * 节点身份本来就不可能守恒，拿它当判据是在钉一件不成立的事。
   */
  const live = () => container.querySelector('[data-fast-edit-live]')

  it('主路径：进快速编辑之前播报区就已在 DOM 里，进去之后是同一个节点被填上', async () => {
    // 排版模式，用户还没点「编辑原图」：区已经在，且是空的
    await mount()
    expect(useWorkspaceStore.getState().mode, '起点是排版模式').toBe('layout')
    const before = live()
    expect(before, '排版模式下播报区就该在 DOM 里（内容还没出现）').not.toBeNull()
    expect(before!.textContent?.trim(), '没话说时它是空的').toBe('')

    // 「编辑原图」一张还不在文档里的图 —— 这就是主路径
    act(() => openFastEdit('b.pdf'))
    expect(useWorkspaceStore.getState().addedForEdit, '这一次确实把图加进了文档').not.toBeNull()
    expect(live()!.textContent, '这一刻区被填上').toContain('撤销')
    expect(live(), '是同一个节点被填上，不是新插进来一个').toBe(before)
  })

  it('「撤销」只在撤销正好撤的是加入这一步时给：之后又改了别的，钮收起、说明留着', async () => {
    act(() => openFastEdit('a.pdf'))
    await mountWithRail()
    expect(note()!.querySelector('button')).not.toBeNull()
    act(() => {
      useDocumentStore.getState().commit(literal('改点别的'), (d) => {
        d.objects[0]!.x += 1
      })
    })
    expect(note(), '说明句还在').not.toBeNull()
    expect(note()!.querySelector('button'), '撤销栈已经不在加入那一刻，「撤销」该收起').toBeNull()
  })

  /**
   * 通知轨有条数上限（二审 D1 定的两条，UI 2.0 放宽到三条：`RAIL_MAX`）。实测踩到的是多条同屏：
   * 双击素材卡进快速编辑时「加入说明」「操作提示」「渲染完成」同时想上屏，而几块此前各自
   * usePresence、互不让位（2026-09-15 打磨 N1）。
   *
   * 让位顺序按「丢了会不会再有」定：加入说明带着一次性的「移除」出口，状态报的是
   * 刚发生的事，**操作提示第一个让**——它本来就会重来，少说一次不丢信息，而且让位
   * 只是不渲染、不调 dismiss，状态走完它自己回来。
   */
  const toasts = () =>
    [...(container.querySelector('[data-status-live]')?.parentElement?.children ?? [])].filter(
      (e) => !e.className.includes('sr-only'),
    )
  const hintToast = () => container.querySelector('[data-onboarding-hint]')
  /** 正在播退场的那条还在 DOM 里（usePresence 保活 120ms），它不算「叠着的一条」 */
  const openToasts = () => toasts().filter((e) => e.getAttribute('data-state') === 'open')
  const afterExit = () =>
    act(async () => {
      await new Promise((r) => setTimeout(r, DURATION.fast + 40))
    })

  it('四条同时想上屏时只留三条：先顶掉操作提示，修复卡走完它自己回来', async () => {
    act(() => openFastEdit('a.pdf'))
    await mountWithRail()
    // 加入说明 + 操作提示：两条，都在
    act(() => useHintStore.setState({ current: 'problem_found', token: 1 }))
    expect(toasts().length).toBe(2)
    expect(hintToast(), '还没有状态，提示有位子').not.toBeNull()

    // 状态来了 → 三条（加入说明 + 提示 + 状态），正好是上限，提示还在
    act(() => useUiStore.getState().setStatus(literal('渲染完成')))
    expect(openToasts().length, '上限三条').toBe(3)
    expect(hintToast()!.getAttribute('data-state'), '三条没超上限，提示不让').toBe('open')

    // 引擎修复卡来了 → 四条候选，提示让位
    act(() => useExitNoticeStore.getState().setEngineExit('nonzero'))
    expect(openToasts().length, '最多三条').toBe(3)
    expect(hintToast()!.getAttribute('data-state'), '让位的是提示').toBe('closed')
    expect(note(), '加入说明优先级最高，不让').not.toBeNull()
    // 退场播完之后 DOM 里也只剩三条
    await afterExit()
    expect(toasts().length).toBe(3)
    expect(hintToast()).toBeNull()

    // 修复卡走完 → 提示自己回来（让位只是不渲染，没有把它 dismiss 掉）
    act(() => useExitNoticeStore.setState({ engineExit: null, restarting: false, previous: null }))
    expect(useHintStore.getState().current, '让位期间提示仍在 store 里').toBe('problem_found')
    expect(hintToast()!.getAttribute('data-state')).toBe('open')
    await afterExit()
    expect(openToasts().length).toBe(3)
  })

  it('撤销那次加入 → 快速编辑退出，说明跟着消失', async () => {
    // 唯一一张图被撤销掉：画布上 0 张 = 空画布（排版），由模式订阅改判
    act(() => openFastEdit('a.pdf'))
    await mountWithRail()
    expect(note()).not.toBeNull()
    act(() => useDocumentStore.getState().undo())
    expect(useWorkspaceStore.getState().mode).toBe('layout')
    expect(useWorkspaceStore.getState().addedForEdit).toBeNull()
    expect(noteGone()).toBe(true)
  })
})
