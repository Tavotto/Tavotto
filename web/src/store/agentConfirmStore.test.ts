import { beforeEach, describe, expect, it, vi } from 'vitest'
import { answerAiConfirm, fetchAiConfirm, type AiConfirmCard } from '@/lib/api'
import { useAgentConfirmStore } from '@/store/agentConfirmStore'

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  fetchAiConfirm: vi.fn(),
  answerAiConfirm: vi.fn(),
}))

const card = (id: string): AiConfirmCard => ({
  id,
  session: 's1',
  kind: 'reply',
  view: { title: '回复' },
  preview: false,
  needs_preview: false,
})

/** 手动决定哪次读先回来 */
function deferred() {
  let resolve!: (v: { card: AiConfirmCard | null }) => void
  vi.mocked(fetchAiConfirm).mockReturnValueOnce(
    new Promise((r) => (resolve = r)),
  )
  return (c: AiConfirmCard | null) => resolve({ card: c })
}

const shown = () => useAgentConfirmStore.getState().cards.s1?.card.id
const { refresh, answer } = useAgentConfirmStore.getState()

beforeEach(() => {
  vi.clearAllMocks()
  useAgentConfirmStore.setState({ cards: {}, notices: {} })
})

describe('确认卡读回乱序', () => {
  it('晚到的旧读（没有卡）不撤掉新读装上的卡', async () => {
    const older = deferred()
    const newer = deferred()
    const a = refresh('s1', null)
    const b = refresh('s1', null)
    newer(card('cf_new'))
    await b
    older(null)
    await a
    expect(shown()).toBe('cf_new')
  })

  it('新读失败时，早发出的那次读照样落地', async () => {
    const older = deferred()
    vi.mocked(fetchAiConfirm).mockRejectedValueOnce(new Error('offline'))
    const a = refresh('s1', null)
    await refresh('s1', null)
    older(card('cf_kept'))
    await a
    expect(shown()).toBe('cf_kept')
  })

  it('回答之前发出的读晚到，不把答过的卡放回来', async () => {
    const first = deferred()
    const p = refresh('s1', null)
    first(card('cf_answered'))
    await p
    const late = deferred()
    const q = refresh('s1', null)
    vi.mocked(answerAiConfirm).mockResolvedValue({} as never)
    await answer('s1', false)
    late(card('cf_answered'))
    await q
    expect(shown()).toBeUndefined()
  })
})
