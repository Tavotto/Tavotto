// @vitest-environment jsdom
import { describe, expect, it } from 'vitest'
import { queryAllOf, queryAtMostOne, requireOne } from './requireOne'

function dom(html: string): HTMLElement {
  const host = document.createElement('div')
  host.innerHTML = html
  return host
}

describe('requireOne / queryAtMostOne：零个与多个都明确失败', () => {
  it('恰好一个：返回它', () => {
    const host = dom('<button data-x="a"></button>')
    expect(requireOne(host, '[data-x]').getAttribute('data-x')).toBe('a')
  })

  it('零个：抛，且报出选择器与个数', () => {
    expect(() => requireOne(dom(''), '[data-x]')).toThrow(/恰好一个 \[data-x\]，实际 0 个/)
  })

  it('多于一个：抛（不悄悄取第一个）', () => {
    const host = dom('<i data-x></i><i data-x></i>')
    expect(() => requireOne(host, '[data-x]')).toThrow(/实际 2 个/)
  })

  it('queryAtMostOne：零个返回 null，一个返回它，多个抛', () => {
    expect(queryAtMostOne(dom(''), '[data-x]')).toBeNull()
    expect(queryAtMostOne(dom('<i data-x></i>'), '[data-x]')).not.toBeNull()
    expect(() => queryAtMostOne(dom('<i data-x></i><i data-x></i>'), '[data-x]')).toThrow(/最多一个/)
  })

  it('queryAllOf：明确要一批', () => {
    expect(queryAllOf(dom('<i data-x></i><i data-x></i>'), '[data-x]')).toHaveLength(2)
  })
})
