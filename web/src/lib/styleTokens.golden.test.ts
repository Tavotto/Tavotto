/**
 * 样式变量对拍样本（ADR 0223 §五）：前端 `lib/styleTokens` 对 `tests/golden/style_token_vectors.json` 逐条核；
 * 后端 `tests/test_style_token_golden.py` 读同一份。
 */
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import type { CanvasObject, StyleTokens } from '@/types/document'
import { applyCanvasTokenChange, applyFrameTokenChange, applyTokenChange, effective, lighten } from './styleTokens'

const VEC = JSON.parse(readFileSync(path.resolve(__dirname, '../../../tests/golden/style_token_vectors.json'), 'utf-8')) as {
  effective: { layers: unknown[]; expect: Record<string, unknown> }[]
  lighten: [unknown, string][]
  applyChange: { name: string; objects: unknown[]; old: unknown; new: unknown; expect: { objects: unknown[]; kept: unknown[]; rewritten: number } }[]
  canvasChange: { name: string; objects: unknown[]; old: unknown; new: unknown; expect: { objects: unknown[] } }[]
  frameChange: { name: string; objects: unknown[]; outlineId: string; canvas: unknown; newOver: StyleTokens | null; expect: { objects: unknown[] } }[]
}
const clone = <T,>(v: T): T => structuredClone(v)

describe('样式变量对拍（与后端同一份样本）', () => {
  it('生效值：预设 + 画布值 + 框级层，坏值一律当没有', () => {
    for (const c of VEC.effective) {
      const eff = effective(...c.layers)
      for (const [k, want] of Object.entries(c.expect)) expect(eff[k], JSON.stringify(c.layers) + ' ' + k).toBe(want)
    }
  })

  it('淡化 40 %（疏水底带色）', () => {
    for (const [src, want] of VEC.lighten) expect(lighten(src), String(src)).toBe(want)
  })

  it('改变量：没手改的重写、手改的保留并断开、派生色跟着膜填充', () => {
    for (const c of VEC.applyChange) {
      const objs = clone(c.objects) as CanvasObject[]
      const rep = applyTokenChange(objs, effective(c.old), effective(c.new))
      expect(objs, c.name).toEqual(c.expect.objects)
      expect(rep.kept, c.name).toEqual(c.expect.kept)
      expect(rep.rewritten, c.name).toBe(c.expect.rewritten)
    }
  })

  it('画布级改动按分区重写：框里盖掉的变量不跟画布级走', () => {
    for (const c of VEC.canvasChange) {
      const objs = clone(c.objects) as CanvasObject[]
      applyCanvasTokenChange(objs, c.old, c.new)
      expect(objs, c.name).toEqual(c.expect.objects)
    }
  })

  it('改一个示意图框的框级覆盖：只重写这个框里的对象（编组嵌套的两个框互不牵连）；显式 color 预设压过画布灰阶', () => {
    for (const c of VEC.frameChange) {
      const objs = clone(c.objects) as CanvasObject[]
      applyFrameTokenChange(objs, c.outlineId, c.canvas, c.newOver)
      expect(objs, c.name).toEqual(c.expect.objects)
    }
  })
})
