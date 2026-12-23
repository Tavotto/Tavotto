/** 引线跟随对拍样本（ADR 0208 §六）：后端 `tests/test_anchor_follow.py` 读同一份。 */
import { readFileSync } from 'node:fs'
import path from 'node:path'
import { describe, expect, it } from 'vitest'
import type { CanvasObject } from '@/types/document'
import { anchorFollow } from './anchorFollow'

type Case = {
  name: string
  before: CanvasObject[]
  after: CanvasObject[]
  own?: string[]
  fixed?: string[]
  restore?: string[]
  expect: Record<string, Record<string, unknown>>
}
const VEC = JSON.parse(readFileSync(path.resolve(__dirname, '../../../tests/golden/anchor_follow_vectors.json'), 'utf-8')) as { cases: Case[] }

/** 样本里的 null = 去掉这个键；数字按 1e-6 比 */
const tidy = (v: unknown): unknown =>
  typeof v === 'number' ? Number(v.toFixed(5)) + 0
  : Array.isArray(v) ? v.map(tidy)
  : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).filter(([, x]) => x !== null && x !== undefined).map(([k, x]) => [k, tidy(x)]))
  : v

describe('引线跟随对拍（与后端同一份样本）', () => {
  it.each(VEC.cases.map((c) => [c.name, c] as const))('%s', (_n, c) => {
    const got = anchorFollow(c.before, c.after, { own: new Set(c.own), fixed: new Set(c.fixed), restore: new Set(c.restore) })
    expect(tidy(Object.fromEntries(got))).toEqual(tidy(c.expect))
  })
})
