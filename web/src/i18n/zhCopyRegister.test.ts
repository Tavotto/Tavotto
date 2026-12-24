/**
 * 简体中文界面文案的语气：正式、清楚，不用口语。
 * 这里只收**一出现就是口语**的说法；「没能……」是得体的，不在内。
 */
import { describe, expect, it } from 'vitest'

const files = import.meta.glob<Record<string, unknown>>('./locales/zh-CN/*.json', { eager: true, import: 'default' })
const COLLOQUIAL = /读不了|读不出|用不了|打不开|跑不起来|装不了|对不上|认不出|没连上|没传上|点一下|多半/

function walk(node: unknown, path: string, out: string[]) {
  if (typeof node === 'string') {
    if (COLLOQUIAL.test(node)) out.push(`${path}: ${node}`)
  } else if (node && typeof node === 'object') {
    for (const [k, v] of Object.entries(node)) walk(v, `${path}.${k}`, out)
  }
}

describe('zh-CN 文案不用口语', () => {
  it('没有「读不了 / 用不了 / 对不上 / 点一下 / 多半」这类说法', () => {
    expect(Object.keys(files).length).toBeGreaterThan(5)
    const hits: string[] = []
    for (const [f, data] of Object.entries(files)) walk(data, f.split('/').pop()!, hits)
    expect(hits).toEqual([])
  })
})
