/**
 * 换图源时钉住画布上的图（`figureHold.ts`）：Lab 打包版 Windows 上精修站接引擎那一刻，图变成「双击即可编辑」的占位框
 * 停一两秒再变回图。钉住期间盖着上一帧；新图源画出来（连着两帧）才撤；没有可钉的图时什么都不做；等太久照样撤。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { figureShown, HOLD_ATTR, HOLD_MAX_MS, HOLD_QUIET_MS, holdFigure, replaceFigureHolds } from './figureHold'

const overlay = () => document.querySelector(`[${HOLD_ATTR}]`)

/** 画布上一张图：`[data-object-id] [data-display] > 内容层 > svg | 占位` */
function panel(id: string, kind: 'svg' | 'placeholder', key = 'k1') {
  let obj = document.querySelector<HTMLElement>(`[data-object-id="${id}"]`)
  if (!obj) {
    obj = document.createElement('div')
    obj.setAttribute('data-object-id', id)
    document.body.appendChild(obj)
  }
  obj.innerHTML = ''
  const display = document.createElement('div')
  display.setAttribute('data-display', kind === 'svg' ? 'exact' : 'empty')
  display.setAttribute('data-display-key', key)
  const content = document.createElement('div')
  if (kind === 'svg') {
    const svg = document.createElement('div')
    svg.setAttribute('data-element-svg', id)
    svg.innerHTML = '<svg><text>Blank</text></svg>'
    content.appendChild(svg)
  } else {
    const ph = document.createElement('div')
    ph.setAttribute('data-runtime-placeholder', '')
    ph.textContent = '由脚本生成的图'
    content.appendChild(ph)
  }
  display.appendChild(content)
  obj.appendChild(display)
}

const frames = async (n: number) => {
  for (let i = 0; i < n; i++) await vi.advanceTimersByTimeAsync(16)
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame', 'setTimeout', 'Date'] })
})
afterEach(() => {
  vi.useRealTimers()
  document.body.innerHTML = ''
})

describe('figureHold', () => {
  it('换源后先出现占位：钉住期间盖着上一帧的图；新图画出来、连着两帧后才撤', async () => {
    panel('p1', 'svg', 'snapshot')
    const release = holdFigure('p1')
    expect(overlay()).not.toBeNull()
    expect(overlay()!.textContent).toContain('Blank')
    expect(overlay()!.querySelector('[data-display]')).toBeNull() // 克隆不冒充原图
    panel('p1', 'placeholder', 'live')
    await frames(10)
    expect(overlay()).not.toBeNull()
    panel('p1', 'svg', 'live')
    await frames(1)
    expect(overlay()).not.toBeNull()
    await frames(3)
    expect(overlay()).toBeNull()
    release() // 幂等
  })

  it('图源键变了（换源不经过占位）：新图画好就撤，不等安静期', async () => {
    panel('p1', 'svg', 'snapshot')
    holdFigure('p1')
    panel('p1', 'svg', 'live')
    await frames(4)
    expect(overlay()).toBeNull()
  })

  it('没有任何换源迹象（同一个图源、一直画着）：过了安静期照常撤，不一直盖着真界面', async () => {
    panel('p1', 'svg', 'same')
    holdFigure('p1')
    await vi.advanceTimersByTimeAsync(HOLD_QUIET_MS - 100)
    expect(overlay()).not.toBeNull()
    await vi.advanceTimersByTimeAsync(200)
    await frames(3)
    expect(overlay()).toBeNull()
  })

  it('换源后文档换成了另一张图（id 变了）：按 figureId() 重取，等它画出来', async () => {
    panel('p1', 'svg', 'snapshot')
    let id = 'p1'
    holdFigure('p1', () => id)
    document.querySelector('[data-object-id="p1"]')!.setAttribute('data-object-id', 'gone')
    id = 'p2'
    await frames(5)
    expect(overlay()).not.toBeNull()
    panel('p2', 'svg', 'live')
    await frames(4)
    expect(overlay()).toBeNull()
  })

  it('一直画不出来：最多钉 HOLD_MAX_MS 就撤', async () => {
    panel('p1', 'svg', 'snapshot')
    holdFigure('p1')
    panel('p1', 'placeholder', 'live')
    await vi.advanceTimersByTimeAsync(HOLD_MAX_MS - 500)
    expect(overlay()).not.toBeNull()
    await vi.advanceTimersByTimeAsync(1000)
    expect(overlay()).toBeNull()
  })

  it('此刻没有画好的图（本来就是占位 / 找不到）：什么都不钉', () => {
    panel('p1', 'placeholder')
    holdFigure('p1')
    expect(overlay()).toBeNull()
    holdFigure('nope')
    holdFigure(null)
    expect(overlay()).toBeNull()
    expect(figureShown('p1')).toBe(false)
  })

  it('「收起旧图」那一拍（内容层 opacity 0）不算画好', () => {
    panel('p1', 'svg')
    expect(figureShown('p1')).toBe(true)
    ;(document.querySelector('[data-display]')!.firstElementChild as HTMLElement).style.opacity = '0'
    expect(figureShown('p1')).toBe(false)
  })

  it('rAF 不跑的时候（舞台窗口被遮着）也能同步重摆：外层露出舞台之前调 replaceFigureHolds，钉住那一帧就在原图此刻的外框上（issue #2614）', () => {
    panel('p1', 'svg', 'snapshot')
    const display = document.querySelector<HTMLElement>('[data-object-id="p1"] [data-display]')!
    let width = 916
    display.getBoundingClientRect = () => ({ left: 100, top: 195, width, height: width * 0.75, right: 100 + width, bottom: 195 + width * 0.75, x: 100, y: 195, toJSON: () => ({}) })
    const release = holdFigure('p1')
    expect((overlay() as HTMLElement).style.width).toBe('916px')
    width = 430 // 原图排版换了；没有任何 rAF 推进
    replaceFigureHolds()
    expect((overlay() as HTMLElement).style.width).toBe('430px')
    release()
    width = 300
    replaceFigureHolds() // 撤掉之后不再摆
    expect(overlay()).toBeNull()
  })
})
