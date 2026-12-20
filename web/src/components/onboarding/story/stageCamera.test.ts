/**
 * 舞台镜头的取景规则（ADR 0229 §1）。判据的主语：`cameraFor` 对一个画框尺寸算出的镜头（缩放、画面左上角、舞台视口宽）——
 * 只看纯计算，不看真实布局（那要真浏览器，留在本地脚本）。
 */
import { describe, expect, it } from 'vitest'
import { BASE_W, cameraFor, FIT_MIN, INSP_W, isDialogCamera, MIN_CANVAS, MIN_S, moveDuration, MOVE_MS, quantizeBox, RAIL_W, STAGE_CAMERAS, TABS_H, TOPBAR_H, windowHeight } from './stageCamera'

/** 1024×680 最小窗口减去左栏（约 380）到 2560 宽的大屏，舞台画框会落在这些宽度上 */
const WIDTHS = [560, 640, 760, 900, 1100, 1300, 1500]
const HEIGHT = 640

describe('缩放不出 [下限, 1]（导出第一拍为装下整条顶栏会再拉远一点，另测）', () => {
  it.each(WIDTHS)('画框宽 %i', (w) => {
    for (const c of STAGE_CAMERAS.filter((x) => x !== 'topbar')) {
      const cam = cameraFor(c, w, HEIGHT)
      expect(cam.s, c).toBeLessThanOrEqual(1)
      expect(cam.s, c).toBeGreaterThanOrEqual(isDialogCamera(c) ? FIT_MIN : Math.min(MIN_S, w / (MIN_CANVAS + INSP_W)))
    }
  })
})

describe('出图站：只留工作面板（左轨、顶栏、标签行出画），右边落在右栏左边界', () => {
  it.each(WIDTHS)('画框宽 %i', (w) => {
    for (const c of ['figure', 'press'] as const) {
      const cam = cameraFor(c, w, HEIGHT)
      expect([cam.x, cam.y]).toEqual([RAIL_W, TOPBAR_H + TABS_H])
      expect(Math.abs(RAIL_W + w / cam.s - (cam.vw - INSP_W))).toBeLessThanOrEqual(1)
      // 窗口高 = 画面高 + 顶栏 + 标签行（不向下出血）
      expect(windowHeight(cam, w, HEIGHT)).toBe(Math.ceil(HEIGHT / cam.s + TOPBAR_H + TABS_H))
    }
  })
})

describe('第 1 站：画面 = 窗口左缘到右栏左边界', () => {
  it.each(WIDTHS)('画框宽 %i', (w) => {
    for (const c of ['overview', 'data'] as const) {
      const cam = cameraFor(c, w, HEIGHT)
      expect([cam.x, cam.y]).toEqual([0, 0])
      // 画面右缘（换算到真窗口坐标）正好落在右栏左边界上：视口 − 右栏宽
      expect(Math.abs(w / cam.s - (cam.vw - INSP_W))).toBeLessThanOrEqual(1)
    }
  })
})

describe('精修那一组共用同一个视口：换镜头不重排', () => {
  it.each(WIDTHS)('画框宽 %i', (w) => {
    const r = cameraFor('refine', w, HEIGHT)
    // 左边落在左轨右边界、上边落在顶栏下沿
    expect([r.x, r.y]).toEqual([RAIL_W, TOPBAR_H])
    // 画布至少留 MIN_CANVAS：画面宽（虚拟像素）− 右栏 ≥ 最小画布
    expect(w / r.s - INSP_W).toBeGreaterThanOrEqual(MIN_CANVAS - 1)
    expect(cameraFor('topbar', w, HEIGHT).vw).toBe(r.vw)
    // 导出对话框：画框够宽时沿用同一个视口；太窄时才收窄（缩放落在下限）
    const d = cameraFor('export', w, HEIGHT)
    if (d.vw !== r.vw) expect(d.s).toBe(FIT_MIN)
    // 窗口高度：同一组共用一个
    expect(windowHeight(cameraFor('topbar', w, HEIGHT), w, HEIGHT)).toBe(windowHeight(r, w, HEIGHT))
  })
})

describe('导出第一拍：整条顶栏入画，窗口左上角落在画框左上角（不在画框里再套一圈桌面）', () => {
  it.each(WIDTHS)('画框宽 %i', (w) => {
    const cam = cameraFor('topbar', w, HEIGHT)
    expect(cam.x).toBe(0)
    expect(cam.y).toBe(0)
    // 右缘把整扇窗（视口宽）都装进来
    expect(cam.x + w / cam.s).toBeGreaterThanOrEqual(cam.vw - 1)
  })
})

describe('对话框镜头：舞台报上来的对话框连四周留白完整入画、居中', () => {
  it('够宽：对话框居中，四周在屏幕上至少 24px', () => {
    const w = 1300
    const vw = cameraFor('refine', w, HEIGHT).vw
    const dialog = { x: (vw - 1000) / 2, y: 40, w: 1000, h: 560 }
    const cam = cameraFor('export', w, HEIGHT, dialog)
    // 屏幕像素 = 虚拟坐标 × 缩放
    const left = (dialog.x - cam.x) * cam.s
    const right = (cam.x + w / cam.s - (dialog.x + dialog.w)) * cam.s
    expect(left).toBeGreaterThanOrEqual(23)
    expect(right).toBeGreaterThanOrEqual(23)
    expect(Math.abs(left - right)).toBeLessThanOrEqual(2)
    const top = (dialog.y - cam.y) * cam.s
    const bottom = (cam.y + HEIGHT / cam.s - (dialog.y + dialog.h)) * cam.s
    expect(top).toBeGreaterThanOrEqual(23)
    expect(bottom).toBeGreaterThanOrEqual(23)
  })
  it('太窄：缩到下限仍放不下就收窄视口', () => {
    const cam = cameraFor('dialog', 560, HEIGHT, { x: 100, y: 40, w: 1040, h: 720 })
    expect(cam.s).toBe(FIT_MIN)
    // 收窄后的真对话框离视口左右各 16（虚拟）：屏幕上左右留白相等、都是 24px 上下
    const left = (16 - cam.x) * cam.s
    const right = 560 - (cam.vw - 16 - cam.x) * cam.s
    expect(left).toBeGreaterThanOrEqual(23)
    expect(right).toBeGreaterThanOrEqual(23)
    expect(Math.abs(left - right)).toBeLessThanOrEqual(2)
  })
})

describe('对话框镜头不在两档之间来回跳', () => {
  it.each([560, 640, 720, 760, 900])('画框宽 %i：收窄视口后按收窄后的对话框再算一次，仍是同一档同一视口', (w) => {
    const vwR = cameraFor('refine', w, HEIGHT).vw
    // 真组件：对话框宽 = min(1040, 视口 − 32)，离视口左右各 16
    const dialogIn = (vw: number) => ({ x: 16, y: 40, w: Math.min(1040, vw - 32), h: 560 })
    const first = cameraFor('export', w, HEIGHT, dialogIn(vwR))
    const second = cameraFor('export', w, HEIGHT, dialogIn(first.vw))
    expect(second.vw).toBe(first.vw)
    expect(second.s).toBe(first.s)
  })
})

describe('辅助计算', () => {
  it('对话框位置量化到 8px，空值原样为空', () => {
    expect(quantizeBox({ x: 3, y: 13, w: 1001, h: 715 })).toEqual({ x: 0, y: 16, w: 1000, h: 712 })
    expect(quantizeBox(null)).toBeNull()
    expect(quantizeBox(undefined)).toBeNull()
  })
  it('移动时长：首次整档；拖窗口快速跟随；路程短的缩短但不短于 300ms', () => {
    const a = cameraFor('data', 900, HEIGHT)
    expect(moveDuration(null, a, { w: 900, h: HEIGHT })).toBe(MOVE_MS)
    expect(moveDuration({ cam: a, w: 900, h: HEIGHT }, a, { w: 901, h: HEIGHT })).toBe(180)
    expect(moveDuration({ cam: a, w: 900, h: HEIGHT }, a, { w: 900, h: HEIGHT })).toBe(300)
    const far = moveDuration({ cam: a, w: 900, h: HEIGHT }, cameraFor('refine', 900, HEIGHT), { w: 900, h: HEIGHT })
    expect(far).toBeGreaterThan(300)
    expect(far).toBeLessThanOrEqual(MOVE_MS)
  })
  it('基准宽度没被改动（舞台快照按 1280 宽布局抓取）', () => {
    expect(BASE_W).toBe(1280)
  })
})

describe('舞台地址与语言（StageFrame）', () => {
  it('地址里带主题与语言；外层语言映射到舞台认得的两套', async () => {
    const { stageSrc, stageLocaleOf } = await import('./StageFrame')
    expect(stageSrc('dark', 'en-US')).toBe('/?stage=1&theme=dark&locale=en-US')
    expect(stageLocaleOf('zh-CN')).toBe('zh-CN')
    expect(stageLocaleOf('en-US')).toBe('en-US')
    expect(stageLocaleOf('ja-JP')).toBe('ja-JP')
    expect(stageLocaleOf('fr')).toBe('en-US')
  })
})
