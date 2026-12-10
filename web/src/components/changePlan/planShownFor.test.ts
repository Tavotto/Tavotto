import { describe, expect, it } from 'vitest'
import type { PlanEntry } from '@/store/changePlanStore'
import { planShownFor } from './usePlanFigure'

const at = { documentId: 'd1', loadSeq: 1, canvasId: 'c1' }
const e = (over: Partial<PlanEntry> = {}): PlanEntry =>
  ({ key: 'k', panelId: 'p1', documentId: 'd1', loadSeq: 1, canvasId: 'c1', status: 'ready', request: {}, ...over }) as PlanEntry

describe('助手里列哪些方案卡', () => {
  it('选了图：只列这张图的', () => {
    expect(planShownFor(e(), 'p1', at)).toBe(true)
    expect(planShownFor(e({ panelId: 'p2', request: { batch: 'b' } }), 'p1', at)).toBe(false)
  })
  it('没选图：只列当前文档 / 画布上排版审阅那一批；单图的卡不列', () => {
    expect(planShownFor(e({ request: { batch: 'b' } }), undefined, at)).toBe(true)
    expect(planShownFor(e(), undefined, at)).toBe(false)
    expect(planShownFor(e({ request: { batch: 'b' }, canvasId: 'c2' }), undefined, at)).toBe(false)
    // 载入代不同（同一份文档从磁盘重新载入）不影响列不列：回合是这份文档里已经发生的事
    expect(planShownFor(e({ request: { batch: 'b' }, loadSeq: 2 }), undefined, at)).toBe(true)
    expect(planShownFor(e({ request: { batch: 'b' }, documentId: 'd2' }), undefined, at)).toBe(false)
  })
})
