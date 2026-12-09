// golden vectors 腿：与 pytest（tests/test_layout_arrange_apply.py）共跑同一份
// tests/golden/layout_arrange_apply_vectors.json——插件侧 `layoutarrangeapply.apply_plan_to_canvas` ↔ 本侧 `applyPlanToDoc`
// （ADR 0235 第 4 期的严格同源对）。新标签的 id 随机，只比「有几个新标签、其余字段」，不比 id。
import { describe, expect, it } from 'vitest'
import vectors from '../../../tests/golden/layout_arrange_apply_vectors.json'
import type { FigureDocument } from '@/types/document'
import { applyPlanToDoc } from './quickLayoutActions'

type Case = { name: string; canvas: Record<string, unknown>; res: never; expected: { objects: Record<string, unknown>[]; page: unknown; layoutGroups?: unknown } }

/** 新标签（不在入参里的文字对象）去掉 id，其余原样 */
const norm = (objs: Record<string, unknown>[], oldIds: Set<string>) =>
  objs.map((o) => (o.type === 'text' && !oldIds.has(String(o.id)) ? { ...o, id: '<new>' } : o))

describe('applyPlanToDoc ↔ layoutarrangeapply.apply_plan_to_canvas（黄金向量）', () => {
  for (const c of vectors.cases as unknown as Case[]) {
    it(c.name, () => {
      const d = structuredClone(c.canvas) as unknown as FigureDocument
      const oldIds = new Set((c.canvas.objects as { id: string }[]).map((o) => o.id))
      applyPlanToDoc(d, c.res, undefined)
      expect(norm(d.objects as unknown as Record<string, unknown>[], oldIds)).toEqual(norm(c.expected.objects, oldIds))
      expect(d.page).toEqual(c.expected.page)
      expect((d as { layoutGroups?: unknown }).layoutGroups).toEqual(c.expected.layoutGroups)
    })
  }
})
