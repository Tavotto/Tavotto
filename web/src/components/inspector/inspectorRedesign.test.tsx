/**
 * 属性栏 / 画布栏重做（2026-10-07 设计审计 §9.2 / §9.3 / §9.4 P2）的行为契约：
 *   1. 行网格：恢复钮住在常驻的状态槽里（出现 / 消失不改控件那一格的内容）；修改点全部 = 实心、部分 = 空心环；
 *   2. ColorField 在属性栏里带可编辑 hex（回车提交、非法值退回）与取色面板（文档颜色），浮动栏不带；
 *   3. 身份头：没有问题胶囊（入口只在左栏「问题」）；锁定状态胶囊点了就解锁；路径行只在有话说时出现；
 *   4. 页签顺序 属性 | 画布 | 时间线 | 助手；没有选中时属性页是文档摘要卡，「画布设置 ›」切到画布页。
 * 选择器只认 data-*。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchPanels: vi.fn().mockResolvedValue({ figures_dir: '', panels: [] }),
  fetchReadiness: vi.fn().mockResolvedValue(null),
}))
const openProblemAt = vi.fn()
vi.mock('@/lib/issueFocus', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/issueFocus')>()),
  openProblemAt: (...args: unknown[]) => openProblemAt(...args),
}))

import { literal } from '@/i18n'
import type { ValidationIssue } from '@/lib/validation'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { useWorkspaceStore } from '@/store/workspaceStore'
import { useValidationStore } from '@/store/validationStore'
import { emptyProject, type CanvasObject } from '@/types/document'
import { Row } from '../ui/Field'
import { ColorField } from '../ui/Input'
import { ColorFieldContext, resetRecentColors } from '../ui/colorPalette'
import { Inspector } from './Inspector'
import { ResetChip, labeledWithState } from './controls/textRows'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
globalThis.fetch = vi.fn(async () => new Response('{}', { status: 200 })) as typeof fetch

let host: HTMLDivElement
let root: Root
const q = <T extends Element = HTMLElement>(sel: string) => document.querySelector<T>(sel)

async function render(node: React.ReactNode) {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider>{node}</TooltipProvider>))
  await act(async () => {})
}

const textObj = {
  id: 't1',
  type: 'text',
  text: '图注',
  x: 5,
  y: 5,
  w: 40,
  h: 8,
  sizePt: 9,
  bold: false,
  color: '#000000',
  align: 'left',
  locked: true,
} as unknown as CanvasObject

async function seed(objects: CanvasObject[], select: string[]) {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_redesign')
  useDocumentStore.getState().commit(literal('准备'), (d) => {
    d.page = { w: 100, h: 80 }
    d.objects = objects
  })
  useSelectionStore.getState().set(select)
}

const issue = (severity: ValidationIssue['severity'], objectId: string | null): ValidationIssue =>
  ({
    issueId: `${severity}-${objectId}`,
    ruleCode: 'font-size-min',
    severity,
    context: {},
    objectRef: { documentId: 'd', canvasId: 'c', objectId, gid: null },
    subject: { kind: 'object', objectType: 'text' },
    propertyPath: 'sizePt',
    message: literal('x'),
    technicalDetails: {},
    fixKind: 'none',
  }) as unknown as ValidationIssue

beforeEach(() => {
  document.body.innerHTML = ''
  localStorage.clear()
  resetRecentColors()
  openProblemAt.mockReset()
  useValidationStore.setState({ issues: [] })
  useUiStore.setState({ rightTab: 'properties', elementPanelId: null, selectedGids: [] })
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

describe('行网格：状态槽与修改点', () => {
  it('恢复钮住在状态槽里，控件那一格只有控件；没改时槽位照样在', async () => {
    function Demo({ modified }: { modified: boolean }) {
      return (
        <Row
          labelWidth="grid"
          label={labeledWithState('线宽', modified)}
          status={modified ? <ResetChip label="线宽" onReset={() => {}} /> : undefined}
        >
          <input data-ctl />
        </Row>
      )
    }
    await render(<Demo modified={false} />)
    expect(q('[data-row-status]')).not.toBeNull()
    expect(q('[data-row-status] [data-reset-prop]')).toBeNull()
    expect(q('[data-modified-dot]')).toBeNull()
    await act(async () => root.render(<TooltipProvider><Demo modified /></TooltipProvider>))
    expect(q('[data-row-status] [data-reset-prop]')).not.toBeNull()
    // 控件那一格里只有控件：恢复钮出现不挤占它
    const control = q('[data-ctl]')!.parentElement!
    expect(control.querySelector('[data-reset-prop]')).toBeNull()
    expect(q('[data-modified-dot]')!.getAttribute('data-modified-dot')).toBe('all')
  })

  it('部分修改（多选里只改了几个）是空心环，全部修改是实心点', async () => {
    await render(
      <>
        <span data-a>{labeledWithState('颜色', 'some')}</span>
        <span data-b>{labeledWithState('颜色', 'all')}</span>
      </>,
    )
    const some = q('[data-a] [data-modified-dot]')!
    const all = q('[data-b] [data-modified-dot]')!
    expect(some.getAttribute('data-modified-dot')).toBe('some')
    expect(some.className).toContain('bg-transparent')
    expect(all.getAttribute('data-modified-dot')).toBe('all')
    expect(all.className).toContain('bg-ink')
  })
})

describe('ColorField：属性栏里的 hex 与取色面板', () => {
  it('宿主没挂取色面板（浮动栏）：只有色块，没有 hex 框', async () => {
    await render(<ColorField ariaLabel="颜色" value="#ff0000" onChange={() => {}} />)
    expect(q('[data-color-hex]')).toBeNull()
    expect(q('[data-color-swatch]')).toBeNull()
  })

  it('hex 回车提交（三位简写展开、小写），非法值退回原值；提交即报一次 onGestureEnd', async () => {
    const onChange = vi.fn()
    const onGestureEnd = vi.fn()
    await render(
      <ColorFieldContext.Provider value={{ rich: true, documentColors: [] }}>
        <ColorField ariaLabel="颜色" value="#ff0000" onChange={onChange} onGestureEnd={onGestureEnd} />
      </ColorFieldContext.Provider>,
    )
    const hex = q<HTMLInputElement>('[data-color-hex]')!
    expect(hex.value).toBe('#FF0000')
    const type = async (v: string) => {
      await act(async () => {
        hex.focus()
        const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
        set.call(hex, v)
        hex.dispatchEvent(new Event('input', { bubbles: true }))
      })
      await act(async () => {
        hex.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))
      })
    }
    await type('0AF')
    expect(onChange).toHaveBeenLastCalledWith('#00aaff')
    expect(onGestureEnd).toHaveBeenCalledTimes(1)
    onChange.mockClear()
    await type('not a colour')
    expect(onChange).not.toHaveBeenCalled()
    expect(hex.value).toBe('#FF0000')
  })

  it('点色块开取色面板：文档颜色一格一格，点一格就写下去', async () => {
    const onChange = vi.fn()
    await render(
      <ColorFieldContext.Provider value={{ rich: true, documentColors: ['#123456', '#abcdef'] }}>
        <ColorField ariaLabel="颜色" value="#ff0000" onChange={onChange} />
      </ColorFieldContext.Provider>,
    )
    const swatch = q<HTMLButtonElement>('[data-color-swatch]')!
    await act(async () => {
      swatch.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0 }))
      swatch.click()
    })
    const chips = [...document.querySelectorAll('[data-color-group="document"] [data-color-chip]')]
    expect(chips.map((c) => c.getAttribute('data-color-chip'))).toEqual(['#123456', '#abcdef'])
    await act(async () => (chips[1] as HTMLElement).click())
    expect(onChange).toHaveBeenCalledWith('#abcdef')
  })

  it('disabled 是真禁用：色块、hex、系统取色盘都 disabled', async () => {
    await render(
      <ColorFieldContext.Provider value={{ rich: true, documentColors: [] }}>
        <ColorField ariaLabel="颜色" value="#ff0000" onChange={() => {}} disabled />
      </ColorFieldContext.Provider>,
    )
    expect(q<HTMLButtonElement>('[data-color-swatch]')!.disabled).toBe(true)
    expect(q<HTMLInputElement>('[data-color-hex]')!.disabled).toBe(true)
    expect(q<HTMLInputElement>('input[type="color"]')!.disabled).toBe(true)
  })
})

describe('身份头与右栏', () => {
  it('有错误 / 警告时头部也没有问题胶囊；没有状态、类型也切换不了时不占空的路径行', async () => {
    await seed([{ ...textObj, locked: false } as CanvasObject], ['t1'])
    useValidationStore.setState({ issues: [issue('error', 't1')] })
    await render(<Inspector />)
    expect(q('[data-identity-problems]')).toBeNull()
    // 2026-12-17 维护者：名字上面单写一个类型词是浪费一行；路径行只在有状态胶囊 / 类型切换 / 多选摘要时出现
    expect(q('header[data-identity] [data-identity-path]')).toBeNull()
  })

  it('「已锁定」胶囊点了就解锁', async () => {
    await seed([textObj], ['t1'])
    await render(<Inspector />)
    await act(async () => q<HTMLButtonElement>('[data-state-chip="locked"]')!.click())
    expect(useDocumentStore.getState().doc.objects[0].locked).toBeFalsy()
    expect(q('[data-state-chip="locked"]')).toBeNull()
  })

  it('页签顺序：属性 | 画布 | 时间线 | 助手', async () => {
    await seed([textObj], ['t1'])
    await render(<Inspector />)
    const tabs = [...document.querySelectorAll('[data-inspector-tab]')].map((t) => t.getAttribute('data-inspector-tab'))
    expect(tabs).toEqual(['properties', 'canvas', 'timeline', 'assistant'])
  })

  it('「时间线」页签：内容是时间线面板，不再有独立浮卡', async () => {
    await seed([textObj], [])
    useUiStore.setState({ rightTab: 'timeline' })
    await render(<Inspector />)
    expect(q('[data-inspector-panel] [data-timeline-panel]')).not.toBeNull()
    expect(document.querySelector('[data-timeline-drawer]')).toBeNull()
    expect(q('[data-inspector-tab="timeline"]')!.getAttribute('aria-selected')).toBe('true')
  })

  it('没有选中：属性页是文档摘要卡，「画布设置 ›」切到画布页', async () => {
    await seed([textObj], [])
    await render(<Inspector />)
    const card = q('[data-document-summary]')!
    expect(card).not.toBeNull()
    // 页面预览 + 标题 + 一行事实；「详情」默认不显现（悬停 / 聚焦才出），展开才有起步提示
    expect(card.querySelector('[data-document-summary-preview]')).not.toBeNull()
    expect(card.querySelector('[data-document-summary-detail]')).toBeNull()
    expect(card.textContent).toContain('0 张图')
    await act(async () => q<HTMLButtonElement>('[data-document-summary-details]')!.click())
    expect(card.querySelector('[data-document-summary-detail]')).not.toBeNull()
    await act(async () => q<HTMLButtonElement>('[data-document-summary-canvas]')!.click())
    expect(useUiStore.getState().rightTab).toBe('canvas')
  })

  it('单图编辑：摘要卡说的是这张图（名称 + 图幅），不是页面（ADR 0253）', async () => {
    const p = { id: 'A', type: 'panel', name: 'Fig3', fileId: 'Fig3.pdf', nativeW: 180, nativeH: 43.5, x: 0, y: 90, w: 160, h: 38.7, overrides: [], locked: false } as unknown as CanvasObject
    await seed([p], [])
    useWorkspaceStore.getState().enterFastEdit('A')
    await render(<Inspector />)
    const card = document.querySelector('[data-document-summary]')!
    expect(card.querySelector('h3')!.textContent).toBe('Fig3')
    expect(card.textContent!.replace(/\s/g, ' ')).toContain('180 × 43.5 mm')
    useWorkspaceStore.getState().clear()
  })

  it('页面预览只画图与纸的交集：出界的图不被整块挪进纸里，完全在纸外的不画（Codex #1471 P2）', async () => {
    const panel = (id: string, x: number, y: number, w: number, h: number) =>
      ({ id, type: 'panel', fileId: `${id}.pdf`, x, y, w, h, overrides: [], locked: false }) as unknown as CanvasObject
    // 纸 100 × 80：A 从 x = −20 起宽 40（纸上只占 0–20）；B 完全在纸外
    await seed([panel('A', -20, 10, 40, 20), panel('B', 120, 10, 10, 10)], [])
    await render(<Inspector />)
    const slots = [...document.querySelectorAll<HTMLElement>('[data-document-summary-slot]')]
    expect(slots).toHaveLength(1)
    const pc = (v: string) => parseFloat(v)
    expect(pc(slots[0]!.style.left)).toBe(0)
    expect(pc(slots[0]!.style.width)).toBe(20)
    expect(pc(slots[0]!.style.top)).toBe(12.5)
    expect(pc(slots[0]!.style.height)).toBe(25)
  })
})
