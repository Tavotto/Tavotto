import { act, useRef, type ReactElement } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { DotDropField } from './DotDropField'

function Host({ dragging }: { dragging: boolean }) {
  const ref = useRef<HTMLButtonElement>(null)
  return (
    <button ref={ref} data-host>
      <DotDropField hostRef={ref} dragging={dragging} />
      <span />
    </button>
  )
}

let root: Root | null = null
let box: HTMLDivElement | null = null
function render(el: ReactElement) {
  box = document.createElement('div')
  document.body.appendChild(box)
  const r = createRoot(box)
  root = r
  act(() => r.render(el))
  return (next: ReactElement) => act(() => r.render(next))
}
const field = () => document.querySelector('[data-home-dot-field]')

function fire(type: 'dragover' | 'drop', x: number, y: number) {
  const e = new Event(type, { bubbles: true, cancelable: true }) as DragEvent
  Object.assign(e, { clientX: x, clientY: y, dataTransfer: { types: ['Files'] } })
  act(() => {
    document.body.dispatchEvent(e)
  })
  return e
}

let reduce = false
beforeEach(() => {
  reduce = false
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'requestAnimationFrame', 'cancelAnimationFrame', 'performance'] })
  window.matchMedia = ((q: string) => ({ matches: q.includes('reduce') && reduce, media: q, addEventListener() {}, removeEventListener() {} })) as never
  HTMLCanvasElement.prototype.getContext = (() => ({ clearRect() {}, fillRect() {}, globalAlpha: 1, fillStyle: '' })) as never
})
afterEach(() => {
  if (root) act(() => root!.unmount())
  root = null
  box?.remove()
  vi.useRealTimers()
})

describe('主页拖放区的点阵聚拢层', () => {
  it('静止时不挂画布（拖放区 DOM 与改版前一样）', () => {
    render(<Host dragging={false} />)
    expect(field()).toBeNull()
  })

  it('拖进来才挂；只读坐标，不 preventDefault（收不收文件仍归 HomeView）', () => {
    const rerender = render(<Host dragging={false} />)
    rerender(<Host dragging />)
    expect(field()).not.toBeNull()
    const e = fire('dragover', 100, 50)
    expect(e.defaultPrevented).toBe(false)
  })

  it('拖走：收回后卸掉画布', () => {
    const rerender = render(<Host dragging />)
    fire('dragover', 100, 50)
    rerender(<Host dragging={false} />)
    act(() => {
      vi.advanceTimersByTime(10_000)
    })
    expect(field()).toBeNull()
  })

  it('松手：波纹播完后卸掉画布', () => {
    const rerender = render(<Host dragging />)
    fire('dragover', 100, 50)
    fire('drop', 100, 50)
    rerender(<Host dragging={false} />)
    expect(field()).not.toBeNull()
    act(() => {
      vi.advanceTimersByTime(10_000)
    })
    expect(field()).toBeNull()
  })

  it('减少动态效果：整套不启动', () => {
    reduce = true
    const rerender = render(<Host dragging={false} />)
    rerender(<Host dragging />)
    fire('dragover', 100, 50)
    fire('drop', 100, 50)
    expect(field()).toBeNull()
  })

  it('松手后波纹没播完又拖进来：画布不会被卸掉、这次拖动照样看得见', () => {
    const rerender = render(<Host dragging />)
    fire('dragover', 100, 50)
    fire('drop', 100, 50)
    rerender(<Host dragging={false} />)
    act(() => {
      vi.advanceTimersByTime(150)
    })
    rerender(<Host dragging />)
    for (let i = 0; i < 40; i++) {
      fire('dragover', 300, 50)
      act(() => {
        vi.advanceTimersByTime(50)
      })
    }
    expect(field()).not.toBeNull()
  })
})
