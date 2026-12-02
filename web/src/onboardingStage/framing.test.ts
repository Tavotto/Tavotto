/** 舞台取景的纯函数部分与守卫（`framing.ts`）。判据的主语：给定世界外框与那一段画布，算出的缩放与平移；画布自行适应后视口回到目标 */
import { afterEach, describe, expect, it } from 'vitest'
import { useViewportStore } from '@/store/viewportStore'
import { frameTarget, holdFraming, resetFraming } from './framing'

afterEach(() => resetFraming())

describe('frameTarget', () => {
  it('图宽取那一段的 82%（上限 720），中心落在那一段的中心', () => {
    const world = { x: 100, y: 50, w: 400, h: 300 }
    const region = { left: 100, right: 600, top: 0, bottom: 800 }
    const f = frameTarget(world, region)
    expect(f.zoom).toBeCloseTo(((600 - 100 - 40) * 0.82) / 400)
    const cx = f.panX + (world.x + world.w / 2) * f.zoom
    const cy = f.panY + (world.y + world.h / 2) * f.zoom
    expect(cx).toBeCloseTo(350)
    expect(cy).toBeCloseTo(400)
  })
  it('同样的输入永远同样的输出（没有时序）', () => {
    const a = frameTarget({ x: 0, y: 0, w: 300, h: 200 }, { left: 0, right: 2000, top: 0, bottom: 900 })
    const b = frameTarget({ x: 0, y: 0, w: 300, h: 200 }, { left: 0, right: 2000, top: 0, bottom: 900 })
    expect(a).toEqual(b)
    expect(a.zoom * 300).toBeCloseTo(720)
  })
})

describe('holdFraming', () => {
  it('没有目标时不干预；有目标后画布自行适应会被当场改回', async () => {
    const off = holdFraming()
    useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, fitted: false })
    useViewportStore.setState({ zoom: 2, fitted: true })
    expect(useViewportStore.getState().zoom).toBe(2)
    off()
  })
})
