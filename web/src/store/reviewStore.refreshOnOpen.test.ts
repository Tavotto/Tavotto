/** #3005：打开分享审阅对话框立刻补拉一次新意见，再重读未读；已撤销 / 过期的分享不问。 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const refreshReview = vi.fn()
const fetchReviewUnread = vi.fn()
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  refreshReview: (...a: unknown[]) => refreshReview(...a),
  fetchReviewUnread: () => fetchReviewUnread(),
}))

import { useReviewStore } from './reviewStore'

const live = { share_id: 's1', revoked: false, expired: false } as never

describe('打开分享审阅补拉新意见', () => {
  beforeEach(() => {
    refreshReview.mockResolvedValue({ ok: true, unread: 2 })
    fetchReviewUnread.mockResolvedValue({ total: 2, latest: { share_id: 's1', author: 'A', count: 2 } })
    useReviewStore.setState({ enabled: true, share: live, dialogOpen: false, unread: { total: 0, latest: null } })
  })
  afterEach(() => {
    refreshReview.mockReset()
    fetchReviewUnread.mockReset()
    useReviewStore.setState({ share: null, dialogOpen: false })
  })

  it('有效分享：刷新一次并更新未读', async () => {
    useReviewStore.getState().openDialog()
    await vi.waitFor(() => expect(useReviewStore.getState().unread.total).toBe(2))
    expect(refreshReview).toHaveBeenCalledTimes(1)
    expect(refreshReview).toHaveBeenCalledWith('s1')
  })

  it('已撤销或过期的分享不刷新', () => {
    useReviewStore.setState({ share: { share_id: 's1', revoked: true, expired: false } as never })
    useReviewStore.getState().openDialog()
    useReviewStore.setState({ share: { share_id: 's1', revoked: false, expired: true } as never })
    useReviewStore.getState().openDialog()
    expect(refreshReview).not.toHaveBeenCalled()
  })

  it('没有分享记录不刷新', () => {
    useReviewStore.setState({ share: null })
    useReviewStore.getState().openDialog()
    expect(refreshReview).not.toHaveBeenCalled()
  })
})
