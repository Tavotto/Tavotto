/**
 * 画布页的「样式变量」面板（ADR 0223 §五，3b）：预设切换 / 改一个角色的颜色 / 改线宽 / 恢复缺省——一次修改 = 一步历史（撤销一步，
 * 变量与被重写的对象一起回去）；手动改过的对象保持不变；每行 title 写有多少对象在用。文案按书面语、一句话，解释放 title。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { TooltipProvider } from '@/components/ui/Tooltip'
import { useDocumentStore } from '@/store/documentStore'
import { emptyProject, type CanvasObject } from '@/types/document'
import { CanvasPage } from './CanvasPage'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
Element.prototype.hasPointerCapture ??= () => false

let container: HTMLDivElement
let root: Root

const shape = (id: string, extra: Record<string, unknown>) => ({ id, type: 'shape', shape: 'rect', x: 0, y: 0, w: 5, h: 5, strokePt: 0.85, color: '#004D84', ...extra }) as unknown as CanvasObject
const refs = (v = '#DA7452') => ({ fill: { ref: 'roles.accent.fill', v } })
const objectsNow = () => useDocumentStore.getState().doc.objects
const byId = (id: string) => objectsNow().find((o) => o.id === id) as unknown as Record<string, unknown>
const fold = () => container.querySelector<HTMLButtonElement>('[data-fold="canvas-style-tokens"] button')!
const panel = () => container.querySelector<HTMLElement>('[data-style-tokens]')!

const mount = () =>
  act(() =>
    root.render(
      <TooltipProvider>
        <CanvasPage />
      </TooltipProvider>,
    ),
  )

beforeEach(async () => {
  localStorage.clear()
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_styletokens')
  act(() =>
    useDocumentStore.getState().commit({ key: 'literal', ns: 'common', values: { text: '准备' } }, (d) => {
      d.objects.push(
        shape('a', { fill: '#DA7452', styleRefs: refs() }),
        shape('weight', { fill: '#DA7452', styleRefs: { strokePt: { ref: 'roles.accent.stroke', v: 0.85 } } }),
        shape('hand', { fill: '#00FF00', styleRefs: refs() }), // 手改过（旧版本不会断开引用）
        shape('plain', { fill: '#DA7452' }), // 字面值，没有引用
      )
    }),
  )
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  mount()
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
})

describe('画布页「样式变量」面板', () => {
  it('收起时只有一行摘要：没改过 = 缺省；展开后只有在用的角色（这里只有「强调」）与五个中性色', () => {
    const row = container.querySelector('[data-fold="canvas-style-tokens"]')!
    expect(row.textContent).toContain('样式变量')
    expect(row.textContent).toContain('缺省')
    act(() => fold().click())
    // 膜 / 核酸这些角色没有对象在用就不出现（2026-12-17 维护者：不是所有人都需要知道这些）
    expect([...container.querySelectorAll<HTMLElement>('[data-style-token-role]')].map((r) => r.dataset.styleTokenRole)).toEqual(['accent'])
    expect(container.querySelectorAll('[data-style-token]')).toHaveLength(5)
    expect(panel().querySelector('[data-style-token-strokes]')).toBeNull() // 不再有单独的「线宽」行：粗细改到各行的数字框里
  })

  it('切到灰阶：变量与引用它的对象在同一步里一起变；手改的与字面值的不动；撤销一步全部回去', () => {
    act(() => fold().click())
    const gray = panel().querySelector<HTMLButtonElement>('[data-value="gray"]')!
    act(() => gray.click())
    const state = () => useDocumentStore.getState().doc
    expect(state().styleTokens).toEqual({ preset: 'gray' })
    expect(byId('a').fill).toBe('#9A9A9A')
    expect((byId('a').styleRefs as Record<string, { v: string }>).fill.v).toBe('#9A9A9A')
    expect(byId('hand').fill).toBe('#00FF00') // 手改过的不冲掉
    expect(byId('hand').styleRefs).toBeUndefined() // 并且断开了引用
    expect(byId('plain').fill).toBe('#DA7452')
    act(() => useDocumentStore.getState().undo())
    expect(state().styleTokens).toBeUndefined()
    expect(byId('a').fill).toBe('#DA7452')
    expect(byId('hand').styleRefs).toBeDefined() // 引用记录也回来
    expect(container.querySelector('[data-fold="canvas-style-tokens"]')!.textContent).toContain('缺省')
  })

  it('改一个角色的填充：只重写引用它的对象；摘要变成「已修改 1 项」；该行出现「恢复缺省」，点一下回到缺省', () => {
    act(() => fold().click())
    const role = () => container.querySelector<HTMLElement>('[data-style-token-role="accent"]')!
    const hex = role().querySelector<HTMLInputElement>('input[type="color"]')!  // 第一个色块 = 填充
    act(() => {
      const set = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(hex), 'value')!.set!
      set.call(hex, '#112233')
      hex.dispatchEvent(new Event('input', { bubbles: true }))
      hex.dispatchEvent(new Event('change', { bubbles: true }))
      hex.blur()
    })
    expect(useDocumentStore.getState().doc.styleTokens).toEqual({ values: { 'roles.accent.fill': '#112233' } })
    expect(byId('a').fill).toBe('#112233')
    act(() => fold().click()) // 收起后摘要读数
    expect(container.querySelector('[data-fold="canvas-style-tokens"]')!.textContent).toContain('已修改 1 项')
    act(() => fold().click())
    const reset = role().querySelector<HTMLButtonElement>('[data-style-token-reset]')!
    expect(reset).not.toBeNull()
    act(() => reset.click())
    expect(useDocumentStore.getState().doc.styleTokens).toBeUndefined()
    expect(byId('a').fill).toBe('#DA7452')
  })

  it('分三段（角色 / 单色 / 线宽），段间一条细分隔线；色块不低于 24px 且描边用实一档的 ink-3', () => {
    act(() => fold().click())
    expect(panel().querySelectorAll('[data-style-token-divider]')).toHaveLength(2) // 预设 | 角色 | 单色
    expect(panel().className).toContain('[&_[data-color-field]>div]:size-6')
    expect(panel().className).toContain('[&_[data-color-field]>div]:border-ink-3')
  })

  it('列头是「填充」「外框」；外框列的色块是方环（颜色在 4px 粗边上、中间镂空），填充列与单色行保持实心', () => {
    act(() => fold().click())
    const heads = [...panel().querySelectorAll('.type-caption')].map((e) => e.textContent)
    expect(heads).toEqual(['填充', '外框', '线宽']) // 三列列头：填充 | 外框 | 线宽
    const accent = container.querySelector<HTMLElement>('[data-style-token-role="accent"]')!
    const rings = accent.querySelectorAll<HTMLElement>('[data-ring]')
    expect(rings).toHaveLength(1) // 只有外框列
    expect(rings[0].style.getPropertyValue('--ring')).toBe('#752415') // accent 的线色
    // 环 = 容器自己的 4px border（内圈圆角由浏览器按「外半径 − 边宽」算，处处等宽）；不是嵌套 div / outline / 模糊阴影
    expect(rings[0].className).toContain('border-4!')
    expect(rings[0].className).toContain('border-[color:var(--ring)]!')
    expect(rings[0].className).toContain('shadow-[0_0_0_1px_var(--color-border-strong)]') // 外侧同心细线：不带模糊的 1px 扩散阴影
    expect(rings[0].className).not.toMatch(/inset_0_0_0_4px|blur|outline/)
    expect(rings[0].className).toContain('bg-transparent!') // 中间镂空：不画实心底
    expect(rings[0].className).toContain('>input]:-inset-1!') // 取色盘撑满整个 24×24（含 4px 环）
    expect(rings[0].querySelector('[aria-label*="外框"]') ?? rings[0].querySelector('input')!.getAttribute('aria-label')).toBeTruthy()
    expect(container.querySelectorAll('[data-style-token] [data-ring]')).toHaveLength(0) // 单色行不是方环
    expect(accent.querySelector('input[type="color"]')!.closest('[data-ring]')).toBeNull() // 第一个（填充）不在环里
  })

  it('「恢复缺省」各行同一个位置：没改过的行也占着位，改过的行才出现按钮（含线宽行）', () => {
    act(() => fold().click())
    const rows = [...panel().querySelectorAll('[data-style-token-role], [data-style-token]')]
    expect(rows).toHaveLength(6) // 1 个在用的角色 + 5 单色
    const sizes = new Set(rows.map((r) => r.querySelectorAll('[data-style-token-reset], span[aria-hidden].w-6').length))
    expect(sizes).toEqual(new Set([1])) // 每行恰好一个：按钮或同宽占位
    act(() => panel().querySelector<HTMLButtonElement>('[data-value="gray"]')!.click())
    // 切灰阶只改预设、不写具体变量值：没有行出现恢复钮
    expect(panel().querySelectorAll('[data-style-token-reset]')).toHaveLength(0)
  })

  it('线宽数字框：角色行（外框粗细）、箭头行（箭头与强调箭头共用）、容器线行各一个；单位 pt 与对象写在 title 里，不加文案行', () => {
    act(() => fold().click())
    // 色块只要色块（swatchOnly）：旁边不再挤一个空的 hex 框，数字框只有线宽那一个
    const inputs = (sel: string) => container.querySelectorAll<HTMLInputElement>(`${sel} input[type="text"], ${sel} input:not([type])`)
    for (const r of ['accent']) {
      expect(inputs(`[data-style-token-role="${r}"]`)).toHaveLength(1)
      expect(container.querySelector(`[data-style-token-role="${r}"] [title="该角色外框的线宽（pt）"]`)).not.toBeNull()
    }
    expect(inputs('[data-style-token="arrow.line"]')).toHaveLength(1)
    expect(container.querySelector('[data-style-token="arrow.line"] [title="箭头与强调箭头的线宽（pt）"]')).not.toBeNull()
    expect(inputs('[data-style-token="container.line"]')).toHaveLength(1)
    expect(container.querySelector('[data-style-token="container.line"] [title="容器线的线宽（pt）"]')).not.toBeNull()
    expect(container.querySelector<HTMLElement>('[data-style-token="arrow.accent"]')!.getAttribute('title')).toContain('线宽与箭头相同') // 强调箭头没有自己的线宽，第三列留空，title 说明
    for (const p of ['text.color', 'text.muted', 'arrow.accent']) expect(inputs(`[data-style-token="${p}"]`)).toHaveLength(0)
  })

  it('改一个角色的外框线宽：与改色同一套语义——引用它的对象同一步重写、手改过的保留并断开、撤销一步回去', () => {
    act(() => fold().click())
    const field = container.querySelector<HTMLInputElement>('[data-style-token-role="accent"] input[type="text"], [data-style-token-role="accent"] input:not([type])')!
    act(() => {
      const set = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), 'value')!.set!
      field.focus()
      set.call(field, '1.5')
      field.dispatchEvent(new Event('input', { bubbles: true }))
      field.blur()
    })
    expect(useDocumentStore.getState().doc.styleTokens).toEqual({ values: { 'roles.accent.stroke': 1.5 } })
    expect(byId('weight').strokePt).toBe(1.5)
    expect((byId('weight').styleRefs as Record<string, { v: number }>).strokePt.v).toBe(1.5)
    act(() => useDocumentStore.getState().undo())
    expect(useDocumentStore.getState().doc.styleTokens).toBeUndefined()
    expect(byId('weight').strokePt).toBe(0.85)
  })

  it('数字框回车后立刻切预设：两步撤销（手势登记到 gestureCoordinator，离散动作先收掉它），不并成一步', () => {
    act(() => fold().click())
    const field = container.querySelector<HTMLInputElement>('[data-style-token-role="accent"] input[type="text"], [data-style-token-role="accent"] input:not([type])')!
    act(() => {
      const set = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field), 'value')!.set!
      field.focus()
      set.call(field, '1.5')
      field.dispatchEvent(new Event('input', { bubbles: true }))
      field.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })) // 回车：NumberField 只报 onChange，不报「拖动结束」
    })
    expect(useDocumentStore.getState().doc.styleTokens).toEqual({ values: { 'roles.accent.stroke': 1.5 } })
    act(() => panel().querySelector<HTMLButtonElement>('[data-value="gray"]')!.click()) // 紧接着的离散动作
    expect(useDocumentStore.getState().doc.styleTokens).toEqual({ preset: 'gray', values: { 'roles.accent.stroke': 1.5 } })
    act(() => useDocumentStore.getState().undo()) // 第一步撤销：只退回灰阶，线宽还在
    expect(useDocumentStore.getState().doc.styleTokens).toEqual({ values: { 'roles.accent.stroke': 1.5 } })
    expect(byId('weight').strokePt).toBe(1.5)
    act(() => useDocumentStore.getState().undo()) // 第二步：线宽
    expect(useDocumentStore.getState().doc.styleTokens).toBeUndefined()
    expect(byId('weight').strokePt).toBe(0.85)
  })

  it('每个角色行的 title 写有多少对象在用（解释放 title，不堆文案）', () => {
    act(() => fold().click())
    const accent = container.querySelector<HTMLElement>('[data-style-token-role="accent"]')!
    expect(accent.getAttribute('title')).toBe('3 个对象在用') // a / hand（填充）+ weight（线宽）
    expect(container.querySelector('[data-style-token-role="organelle"]')).toBeNull() // 没人用的角色不出现
    expect(panel().getAttribute('title')).toContain('手动改过的对象保持不变')
  })

  it('改过的角色即使已没有对象在用也留着（能恢复缺省）；文档里没有任何引用、也没改过值时整组不出现', () => {
    act(() => fold().click())
    act(() =>
      useDocumentStore.getState().commit({ key: 'literal', ns: 'common', values: { text: '改' } }, (d) => {
        d.styleTokens = { values: { 'roles.organelle.fill': '#112233' } }
      }),
    )
    expect(container.querySelector('[data-style-token-role="organelle"]')).not.toBeNull()
    act(() =>
      useDocumentStore.getState().commit({ key: 'literal', ns: 'common', values: { text: '清' } }, (d) => {
        d.styleTokens = undefined
        for (const o of d.objects as unknown as Record<string, unknown>[]) delete o.styleRefs
      }),
    )
    expect(container.querySelector('[data-fold="canvas-style-tokens"]')).toBeNull()
  })
})
