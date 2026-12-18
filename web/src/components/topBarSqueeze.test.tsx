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
import { SQUEEZE, TopBarSqueezeContext } from './topBarSqueeze'
import { TooltipProvider } from './ui/Tooltip'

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
const save = () => host.querySelector<HTMLElement>('[data-save-state]')!
const keep = () => document.querySelector<HTMLButtonElement>('[data-keep-version]')!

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
    expect(save().querySelector('[data-save-text]')!.className).toContain('sr-only')
    expect(save().title).toContain(save().querySelector('[data-save-text]')!.textContent!)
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
