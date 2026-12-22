import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { expect, it, vi } from 'vitest'
import { Menu, MenuItem, PointMenu } from './Menu'

for (const mode of ['keyboard', 'pointer', 'point'] as const) {
  it.each([true, false])(`${mode} 菜单关闭，延迟归还时是否已经交接焦点 %s`, async handoff => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true)
    const host = document.createElement('div')
    document.body.append(host)
    const root = createRoot(host)
    const draw = (open: boolean) => act(async () => {
      const item = <MenuItem onSelect={() => {}}>Edit</MenuItem>
      root.render(<>
        <input data-before />
        <input data-after />
        {mode === 'point'
          ? open && <PointMenu open at={{ x: 10, y: 10 }} ariaLabel="Actions" onOpenChange={() => {}}>{item}</PointMenu>
          : <Menu open={open} pointerKeepsFocus trigger={<button data-open>{mode}</button>}>{item}</Menu>}
      </>)
    })
    try {
      await draw(false)
      const before = host.querySelector<HTMLElement>('[data-before]')!
      const after = host.querySelector<HTMLElement>('[data-after]')!
      const trigger = host.querySelector<HTMLElement>('[data-open]')
      const origin = mode === 'keyboard' ? trigger! : before
      origin.focus()
      if (mode === 'pointer') {
        await act(async () => {
          trigger!.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, cancelable: true }))
        })
      }
      await draw(true)
      expect(document.activeElement?.closest('[role="menu"]')).toBeTruthy()
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
      await draw(false)
      if (handoff) after.focus()
      await act(async () => vi.advanceTimersByTimeAsync(0))
      expect(document.activeElement).toBe(handoff ? after : origin)
    } finally {
      vi.useRealTimers()
      await act(async () => root.unmount())
      host.remove()
      vi.unstubAllGlobals()
    }
  })
}
