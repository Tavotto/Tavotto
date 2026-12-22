/**
 * 长菜单限高可滚、菜单与子菜单从触发器一角展开、入场位移跟着 `data-side`。
 * jsdom 没有布局：这里钉的是真菜单 DOM 上的类与 index.css 的方向表；量高度在真浏览器。
 */
import { existsSync, readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { requireOne } from '@/test/requireOne'
import { Menu, MenuItem, MenuSub, PointMenu } from './Menu'

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const CSS_PATH = ['src/index.css', 'web/src/index.css'].map((p) => resolve(process.cwd(), p)).find(existsSync)!
const CSS = readFileSync(CSS_PATH, 'utf8')

let host: HTMLDivElement
let root: Root
beforeEach(() => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

const BOUNDS = [
  'max-h-[var(--radix-dropdown-menu-content-available-height)]',
  'overflow-y-auto',
  'origin-[var(--radix-dropdown-menu-content-transform-origin)]',
]

const items = (
  <>
    <MenuItem>甲</MenuItem>
    <MenuSub label="更多" data-sub-trigger="">
      <MenuItem>乙</MenuItem>
    </MenuSub>
  </>
)

async function openSubAndCheck() {
  const trigger = requireOne(document, '[data-sub-trigger]')
  await act(async () => {
    trigger.focus()
    trigger.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }))
  })
  const menus = document.querySelectorAll('[role="menu"]')
  expect(menus).toHaveLength(2)
  for (const menu of menus) {
    for (const cls of BOUNDS) expect(menu.classList.contains(cls), cls).toBe(true)
    expect(menu.classList.contains('origin-top-left')).toBe(false)
  }
}

describe('菜单限高与展开方向', () => {
  it('下拉菜单与它的子菜单', async () => {
    await act(async () => root.render(<Menu open trigger={<button type="button">开</button>}>{items}</Menu>))
    await openSubAndCheck()
  })

  it('右键菜单与它的子菜单', async () => {
    await act(async () =>
      root.render(
        <PointMenu open onOpenChange={() => {}} at={{ x: 10, y: 10 }} ariaLabel="右键">
          {items}
        </PointMenu>,
      ),
    )
    await openSubAndCheck()
  })

  it('入场位移的方向按 data-side 取、幅度都是 2px', () => {
    const rule = (side: string) => CSS.match(new RegExp(`\\[data-side='${side}'\\] \\{([^}]*)\\}`))![1].replace(/\s/g, '')
    expect(rule('top')).toBe('--pop-y:2px;')
    expect(rule('right')).toBe('--pop-x:-2px;--pop-y:0px;')
    expect(rule('left')).toBe('--pop-x:2px;--pop-y:0px;')
    expect(CSS).toContain('translate(var(--pop-x, 0px), var(--pop-y, -2px))')
  })
})
