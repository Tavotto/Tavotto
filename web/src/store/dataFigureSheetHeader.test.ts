import { describe, expect, it } from 'vitest'
import { headerKey, headerRowsFor } from '@/lib/dataFigure'

/** 工作表的列名行按「文件 + 工作表 + 块」各记各的：在一张表里点的行，不带到同一工作簿的另一张 */
describe('列名行记在哪张表上', () => {
  const a = { path: 'b.xlsx', sheet: 'A' }
  const b = { path: 'b.xlsx', sheet: 'B' }
  const block = { ...a, region: 'A1:F7' }
  const rows = { 'x.csv': 3, [headerKey(a)]: 2, [headerKey(block)]: 5 }

  it('键各不相同，文本表仍是路径', () => {
    expect(new Set([a, b, block].map(headerKey)).size).toBe(3)
    expect(headerKey({ path: 'x.csv', sheet: null })).toBe('x.csv')
  })

  it('只带这次要画的那张工作表的行号', () => {
    expect(headerRowsFor([a], rows)).toEqual({ 'x.csv': 3, 'b.xlsx': 2 })
    expect(headerRowsFor([block], rows)).toEqual({ 'x.csv': 3, 'b.xlsx': 5 })
    expect(headerRowsFor([b], rows)).toEqual({ 'x.csv': 3 })
    expect(headerRowsFor([b], {})).toBeUndefined()
  })
})
