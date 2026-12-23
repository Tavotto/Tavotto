/**
 * 任务历史的「删除」是永久的（后端直接 DELETE）：点垃圾桶只换出原行的就地确认，焦点落「取消」；
 * 确认才发请求，失败要说出来。撤掉修复（点垃圾桶直接删）这里第一条就红。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError, deleteAiHistory, fetchAiHistory, type AiHistoryEntry } from '@/lib/api'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useUiStore } from '@/store/uiStore'
import { TaskHistory } from './AiPanel'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchAiHistory: vi.fn(),
  deleteAiHistory: vi.fn(),
}))

Element.prototype.scrollIntoView ??= function scrollIntoView() {}
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const entry = {
  id: 'abc123',
  prompt: '把线改成红色',
  target: '整张图',
  provider: 'codex',
  model: 'm',
  status: 'done',
  changed: true,
  revert_available: true,
  pinned: false,
  started_ms: 1_756_000_000_000,
  script: 'fig1.py',
  diff: '',
} as unknown as AiHistoryEntry

let root: Root
let host: HTMLDivElement

const tick = async () => {
  await act(async () => {
    await new Promise<void>((r) => setTimeout(r, 0))
  })
}
const q = (s: string) => document.querySelector<HTMLButtonElement>(s)
const click = async (s: string) => {
  expect(q(s), s).toBeTruthy()
  await act(async () => q(s)!.click())
  await tick()
}

beforeEach(async () => {
  useUiStore.getState().setStatus(null)
  vi.mocked(fetchAiHistory).mockResolvedValue({ sessions: [entry], total: 1 } as never)
  vi.mocked(deleteAiHistory).mockResolvedValue({} as never)
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <TaskHistory onClose={() => {}} />
      </TooltipProvider>,
    )
  })
  await tick()
})

afterEach(async () => {
  await act(async () => root.unmount())
  document.body.innerHTML = ''
  vi.clearAllMocks()
  useUiStore.getState().setStatus(null)
})

describe('历史条目删除：原行就地确认', () => {
  it('点垃圾桶不发请求，换出确认行、焦点落「取消」；点「删除」才删', async () => {
    await click('[data-ai-history-delete]')
    expect(deleteAiHistory).not.toHaveBeenCalled()
    expect(document.activeElement).toBe(q('[data-ai-history-confirm-cancel]'))
    await click('[data-ai-history-confirm-delete]')
    expect(deleteAiHistory).toHaveBeenCalledTimes(1)
    expect(vi.mocked(deleteAiHistory).mock.calls[0][0]).toBe('abc123')
  })

  it('取消 / Esc / 焦点离开都收起确认行、不删', async () => {
    await click('[data-ai-history-delete]')
    await click('[data-ai-history-confirm-cancel]')
    expect(q('[data-ai-history-confirm]')).toBeNull()
    expect(document.activeElement).toBe(q('[data-ai-history-delete]'))

    await click('[data-ai-history-delete]')
    await act(async () => {
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
    })
    expect(q('[data-ai-history-confirm]')).toBeNull()

    await click('[data-ai-history-delete]')
    await act(async () => q('[data-ai-history-close]')!.focus())
    expect(q('[data-ai-history-confirm]')).toBeNull()
    expect(deleteAiHistory).not.toHaveBeenCalled()
  })

  it('删除失败：说出口（错误通知），这一行还在', async () => {
    vi.mocked(deleteAiHistory).mockRejectedValue(new ApiError('boom', 500, {}))
    await click('[data-ai-history-delete]')
    await click('[data-ai-history-confirm-delete]')
    expect(useUiStore.getState().statusTone).toBe('error')
    expect(useUiStore.getState().status).toBeTruthy()
    expect(q('[data-ai-history-delete]')).toBeTruthy()
  })
})
