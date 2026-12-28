/**
 * 新手夜跑里反复卡住的两处欢迎状态（2026-12-28）：待生成的脚本卡点了没反应；「以及另外 N 张」把目标脚本藏住。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { BatchProgressCards, EmptyPickCards } from '@/canvas/EmptyPickCards'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { WelcomeItem } from '@/lib/welcomeItems'
import { useBatchPrepareStore } from '@/store/batchPrepareStore'

vi.mock('@/store/welcomeActions', () => ({ addWelcomeItems: vi.fn(), openWelcomeSingle: vi.fn() }))
const { addWelcomeItems } = await import('@/store/welcomeActions')

globalThis.IS_REACT_ACT_ENVIRONMENT = true

const items: WelcomeItem[] = ['a.py', 'b.py', 'c.py', 'd.py', 'e.py'].map((script) => ({ kind: 'script', script }))
let root: Root

async function mount(paperW: number, paperH: number) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  root = createRoot(el)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <EmptyPickCards items={items} paperW={paperW} paperH={paperH} />
      </TooltipProvider>,
    )
  })
}

beforeEach(() => {
  document.body.innerHTML = ''
  vi.clearAllMocks()
})
afterEach(async () => {
  await act(async () => root?.unmount())
})

describe('欢迎状态上的待生成脚本', () => {
  it('点一张脚本卡只添加这一张', async () => {
    await mount(1000, 800)
    await act(async () => document.querySelector<HTMLButtonElement>('[data-pick-script="b.py"]')!.click())
    expect(addWelcomeItems).toHaveBeenCalledExactlyOnceWith([items[1]])
  })

  it('连点两下只发起一次', async () => {
    vi.mocked(addWelcomeItems).mockImplementation(() => useBatchPrepareStore.setState({ active: true }))
    await mount(1000, 800)
    const card = document.querySelector<HTMLButtonElement>('[data-pick-script="b.py"]')!
    await act(async () => {
      card.click()
      card.click()
    })
    expect(addWelcomeItems).toHaveBeenCalledTimes(1)
    useBatchPrepareStore.setState({ active: false })
  })

  it('「另外 N 张」本身能打开完整清单', async () => {
    await mount(340, 400)
    const more = document.querySelector<HTMLButtonElement>('button[data-welcome-more]')!
    expect(more).not.toBeNull()
    await act(async () => more.click())
    expect(document.querySelectorAll('[data-welcome-pick-row]')).toHaveLength(items.length)
  })
})

describe('生成中的脚本卡', () => {
  it('正在跑的那张有转圈，排队中的没有', async () => {
    const el = document.createElement('div')
    document.body.appendChild(el)
    root = createRoot(el)
    const item = (script: string, state: 'running' | 'queued') => ({ key: script, script, state }) as never
    await act(async () => root.render(<BatchProgressCards items={[item('a.py', 'running'), item('b.py', 'queued')]} paperW={1000} />))
    const card = (script: string) => document.querySelector(`[data-batch-progress-item="${script}"]`)!
    expect(card('a.py').querySelector('.animate-spin')).not.toBeNull()
    expect(card('b.py').querySelector('.animate-spin')).toBeNull()
  })
})
