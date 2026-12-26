// @vitest-environment jsdom
/** 从零画的整张图：卡片上「查看关系」的清单、疑点与缩略图上的框。清单与疑点由后端给，看护在 `tests/test_drawlinks.py` */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { requireOne } from '@/test/requireOne'
import type { DrawingLink } from '@/lib/api'
import { DrawingLinkMarks, DrawingLinks, drawingLinks } from './DrawingLinks'

const LINKS: DrawingLink[] = [
  { n: 1, from: '', to: '阳极', what: '通入氢气', issue: null, boxes: [[10, 20, 30, 0]] },
  { n: 2, from: '阳极', to: '负载', what: '', issue: 'reversed', boxes: [] },
]
let host: HTMLElement
let root: Root
const show = (el: React.ReactElement) => act(() => root.render(el))
const q = (s: string) => document.querySelector<HTMLElement>(s)

beforeEach(() => {
  ;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true
  host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
})

it('点开逐条列出；图外写明；有疑点的那条说一句，链接旁也有提醒', () => {
  const onActive = vi.fn()
  show(<DrawingLinks links={LINKS} active={null} onActive={onActive} />)
  expect(q('[data-drawing-links-issue]')).not.toBeNull()
  act(() => q('[data-drawing-links-open]')!.click())
  expect(document.querySelectorAll('[data-drawing-link]')).toHaveLength(2)
  expect(q('[data-drawing-link="1"]')!.textContent).toContain('图外 → 阳极')
  expect(q('[data-drawing-link="1"]')!.dataset.issue).toBeUndefined()
  expect(q('[data-drawing-link="2"]')!.textContent).toContain('连线方向可能相反')
  act(() => q('[data-drawing-link="2"]')!.focus())
  expect(onActive).toHaveBeenLastCalledWith(2)
})

it('框按取景换算；没有疑点时链接旁不提醒；后端没给清单的卡就没有', () => {
  show(<DrawingLinkMarks link={LINKS[0]} view={{ x: 10, y: 0, w: 100, h: 50 }} />)
  const mark = q('[data-drawing-link-mark]')!
  expect([mark.style.left, mark.style.top, mark.style.width]).toEqual(['0%', '40%', '30%'])
  show(<DrawingLinks links={LINKS.slice(0, 1)} active={null} onActive={() => {}} />)
  expect(q('[data-drawing-links-issue]')).toBeNull()
  const vector = { result: { links: LINKS } } as never
  expect(drawingLinks({ vector })).toHaveLength(2)
  expect(drawingLinks({ vector: { result: {} } as never })).toEqual([])
})

it('关系按作者的符号显示，符号有可读名称，键盘移到对应连线才切换高亮', () => {
  const onActive = vi.fn()
  const entries = [
    ['→', '单向'],
    ['↔', '双向'],
    ['⇌', '可逆'],
    ['⊣', '抑制'],
    ['—', '无向关联'],
  ] as const
  const links: DrawingLink[] = entries.map(([symbol], i) => ({
    n: 30 + i,
    from: 'A',
    to: 'B',
    symbol: symbol === '→' ? undefined : symbol,
    issue: symbol === '⇌' ? 'terminal' : null,
    what: '作者推测 · 待验证',
    boxes: [],
  }))
  show(<DrawingLinks links={links} active={null} onActive={onActive} />)
  act(() => requireOne(host, '[data-drawing-links-open]').click())
  entries.forEach(([symbol, label], i) => {
    const row = requireOne(document, `[data-drawing-link="${30 + i}"]`)
    expect(row.textContent).toContain(`A ${symbol} B`)
    expect(row.textContent).toContain('作者推测 · 待验证')
    expect(requireOne(row, '[data-drawing-link-symbol]').getAttribute('aria-label')).toBe(label)
    act(() => row.focus())
    expect(onActive).toHaveBeenLastCalledWith(30 + i)
  })
  const suspect = requireOne(document, '[data-drawing-link][data-issue]')
  expect(suspect.dataset.drawingLink).toBe('32')
  expect(suspect.textContent).toContain('连线端点与所列关系可能不符')
})

it('两端落在同一外框时提示检查重叠处，保留原说明和定位', () => {
  const onActive = vi.fn()
  const link: DrawingLink = {
    n: 3,
    from: '溶液',
    to: '孔隙',
    what: '沿孔道传质',
    issue: 'overlap',
    boxes: [[32, 50, 4, 8]],
  }
  show(<DrawingLinks links={[link]} active={null} onActive={onActive} />)
  act(() => requireOne(host, '[data-drawing-links-open]').click())
  const row = requireOne(document, '[data-issue="overlap"]')
  expect(row.textContent).toContain('请核对重叠处的方向')
  expect(row.textContent).not.toContain('连线方向可能相反')
  expect(row.textContent).toContain('沿孔道传质')
  act(() => row.focus())
  expect(onActive).toHaveBeenLastCalledWith(3)
})
