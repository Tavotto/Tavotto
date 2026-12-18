/**
 * 顶栏逐级收起（`topBarSqueeze`）：放不下时各项按级别收起、名字与快捷键留在可达名 / 气泡里。
 * 量宽度那一半 jsdom 做不了（rect 全是 0，永远停在第 0 级），由截图与 e2e 管；这里钉的是
 * 「给定一级，每一项长什么样」——直接把级别塞进 `TopBarSqueezeContext`。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/store/actions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/actions')>()),
  runManualSave: vi.fn(async () => {}),
}))
import { runManualSave } from '@/store/actions'
import { emptyProject, type TextObject } from '@/types/document'
import { resumeAutosave, suspendAutosaveFor, useDocumentStore } from '@/store/documentStore'
import { useTimelineStore } from '@/store/timelineStore'
import { formatTime } from '@/i18n/format'
import { KeepVersionButton } from './KeepVersionButton'
import { SaveStateLabel } from './TopBar'
import { useRef } from 'react'
import { SQUEEZE, TopBarSqueezeContext, useTopBarSqueezeLevel } from './topBarSqueeze'
import { TooltipProvider } from './ui/Tooltip'
import { requireOne } from '@/test/requireOne'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const text: TextObject = {
  id: 't1', type: 'text', text: 'a', sizePt: 9, bold: false,
  color: '#000', align: 'left', x: 0, y: 0, w: 20, h: 8,
}

let root: Root
let host: HTMLDivElement
const save = () => requireOne(host, '[data-save-state]')
const keep = () => requireOne<HTMLButtonElement>(document, '[data-keep-version]')
const saveText = () => requireOne(save(), '[data-save-text]')

const render = (level: number) =>
  act(async () =>
    root.render(
      <TooltipProvider>
        <TopBarSqueezeContext.Provider value={level}>
          <SaveStateLabel />
          <KeepVersionButton />
        </TopBarSqueezeContext.Provider>
      </TooltipProvider>,
    ),
  )

beforeEach(async () => {
  suspendAutosaveFor('d_squeeze')
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_squeeze')
  useDocumentStore.getState().silent((d) => void d.objects.push(text))
  suspendAutosaveFor('d_squeeze')
  useDocumentStore.setState({ saveState: 'clean', lastPersisted: Date.UTC(2026, 11, 18, 6, 52) })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  document.body.innerHTML = ''
  useTimelineStore.getState().setNamingOpen(false)
  vi.mocked(runManualSave).mockClear()
  resumeAutosave()
})

describe('顶栏逐级收起', () => {
  it('第 0 级：整句、「命名排版」带字', async () => {
    await render(0)
    expect(save().dataset.saveCompact).toBeUndefined()
    expect(keep().dataset.iconOnly).toBeUndefined()
    expect(keep().textContent!.trim()).not.toBe('')
  })

  it('第 1 级：保存状态只留图标 + 时间，整句仍是可达名的一部分', async () => {
    await render(SQUEEZE.saveTime)
    const time = formatTime(Date.UTC(2026, 11, 18, 6, 52))
    expect(save().dataset.saveCompact).toBe('time')
    const shownText = [...save().querySelectorAll('[aria-hidden]')].map((n) => n.textContent).join('')
    expect(shownText).toBe(time)
    // 整句留给读屏，悬停 title 也是整句
    expect(saveText().className).toContain('sr-only')
    expect(save().title).toContain(saveText().textContent!)
    // 命名排版这一级还带字
    expect(keep().dataset.iconOnly).toBeUndefined()
  })

  it('第 2 级：「命名排版」只留书签，可达名不变，点它仍是 ⌘S', async () => {
    await render(0)
    const name = keep().textContent!.trim()
    await render(SQUEEZE.keepIcon)
    expect(keep().dataset.iconOnly).toBeDefined()
    expect(keep().getAttribute('aria-label')).toBe(name)
    expect(keep().textContent!.trim()).toBe('')
    await act(async () => keep().click())
    expect(runManualSave).toHaveBeenCalledTimes(1)
  })

  it('第 4 级：保存状态只留图标', async () => {
    await render(SQUEEZE.saveIcon)
    expect(save().dataset.saveCompact).toBe('icon')
    expect([...save().querySelectorAll('[aria-hidden]')].map((n) => n.textContent).join('')).toBe('')
  })
})

/**
 * 量宽度那一半：jsdom 没有布局，这里把「顶栏内宽」与「每一级需要多宽」直接塞给几个元素，
 * 只钉级别怎么走，不钉像素。
 */
describe('顶栏逐级收起：换内容后从第 0 级重量', () => {
  let inner = 1000
  // needAt[key][level] = 停在该级时整条顶栏需要多宽
  let needAt: Record<string, number[]> = {}
  let key = 'a'
  let shown = -1

  function Probe({ k }: { k: string }) {
    const header = useRef<HTMLDivElement>(null)
    const left = useRef<HTMLDivElement>(null)
    const right = useRef<HTMLDivElement>(null)
    const level = useTopBarSqueezeLevel(header, left, right, k)
    shown = level
    return (
      <div ref={header} data-probe-header>
        <div ref={left}>
          <span data-probe-item data-level={level} />
        </div>
        <div ref={right} />
      </div>
    )
  }

  beforeEach(() => {
    inner = 1000
    shown = -1
    vi.spyOn(HTMLElement.prototype, 'clientWidth', 'get').mockImplementation(function (this: HTMLElement) {
      return this.hasAttribute('data-probe-header') ? inner : 0
    })
    vi.spyOn(Element.prototype, 'getBoundingClientRect').mockImplementation(function (this: Element) {
      const right = this.hasAttribute('data-probe-item') ? needAt[key][Number(this.getAttribute('data-level'))] : 0
      return { left: 0, top: 0, right, bottom: 1, width: right ? 1 : 0, height: right ? 1 : 0, x: 0, y: 0, toJSON: () => ({}) } as DOMRect
    })
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('已收起时换了名字：先回第 0 级再量，窗口变宽后能一级一级放回全展开', async () => {
    needAt = { a: [1100, 900, 800, 700, 600, 500, 400], b: [1200, 1100, 950, 800, 700, 600, 500] }
    key = 'a'
    await render2('a')
    expect(shown).toBe(1)
    // 换了内容：第 1 级这回也放不下
    key = 'b'
    await render2('b')
    expect(shown).toBe(2)
    // 窗口变宽到全展开也放得下：每一级的宽度都记下了，应当一路放回第 0 级
    inner = 1300
    for (let i = 0; i < 3; i++) await render2('b')
    expect(shown).toBe(0)
  })

  const render2 = (k: string) => act(async () => root.render(<Probe k={k} />))
})
