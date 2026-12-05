/**
 * 「留了 N 条意见」胶囊的未读按项目算（2026-12-05 维护者反馈：别的项目的胶囊出现在新开的项目里）：
 * 换项目时清掉上一个项目的未读、丢掉迟到的旧结果、按新项目重读；× 掉时的总数按项目记。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const fetchReviewUnread = vi.fn()
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchReviewUnread: () => fetchReviewUnread(),
}))

import { setCurrentProjectId } from '@/lib/session'
import { useReviewStore } from './reviewStore'

const A = { total: 3, latest: { share_id: 'sa', author: '林老师', count: 3 } }
const B = { total: 0, latest: null }

describe('审阅未读按项目', () => {
  let stop: () => void
  beforeEach(() => {
    setCurrentProjectId('proj_a')
    useReviewStore.setState({ enabled: true, unread: { total: 0, latest: null }, capsuleDismissedAt: 0 })
    stop = useReviewStore.getState().watch()
  })
  afterEach(() => {
    stop()
    fetchReviewUnread.mockReset()
    setCurrentProjectId(null)
  })

  it('换项目立刻清掉上一个项目的未读，再按新项目重读', async () => {
    fetchReviewUnread.mockResolvedValueOnce(A)
    await useReviewStore.getState().loadUnread()
    expect(useReviewStore.getState().unread.total).toBe(3)
    fetchReviewUnread.mockResolvedValueOnce(B)
    setCurrentProjectId('proj_b')
    expect(useReviewStore.getState().unread.total).toBe(0)
    await vi.waitFor(() => expect(fetchReviewUnread).toHaveBeenCalledTimes(2))
    expect(useReviewStore.getState().unread).toEqual(B)
  })

  it('换项目前发出的请求迟到了也不写回', async () => {
    let resolve!: (v: typeof A) => void
    fetchReviewUnread.mockReturnValueOnce(new Promise((r) => (resolve = r)))
    const pending = useReviewStore.getState().loadUnread()
    fetchReviewUnread.mockResolvedValueOnce(B)
    setCurrentProjectId('proj_b')
    resolve(A)
    await pending
    expect(useReviewStore.getState().unread.total).toBe(0)
  })

  it('× 掉的总数按项目记：回到那个项目照旧不出现', async () => {
    fetchReviewUnread.mockResolvedValue(A)
    await useReviewStore.getState().loadUnread()
    useReviewStore.getState().dismissCapsule()
    expect(useReviewStore.getState().capsuleDismissedAt).toBe(3)
    setCurrentProjectId('proj_b')
    expect(useReviewStore.getState().capsuleDismissedAt).toBe(0)
    setCurrentProjectId('proj_a')
    expect(useReviewStore.getState().capsuleDismissedAt).toBe(3)
  })
})
