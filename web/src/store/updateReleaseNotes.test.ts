/**
 * 结构化更新日志的取用（ADR 0232 §四）：查到带 `hasNotes` 的新版才去取；取回来时候选已经换了就丢掉；
 * 取不到一直是 null（界面退回摘要）。主语是 store 的 `releaseNotes` 与 desktop 模块被调的次数。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/desktop', () => ({
  isDesktop: () => true,
  checkDesktopUpdate: vi.fn(),
  downloadDesktopUpdate: vi.fn(),
  installDesktopUpdate: vi.fn(),
  relaunchDesktop: vi.fn(),
  fetchDesktopUpdateNotes: vi.fn(),
}))

import { checkDesktopUpdate, fetchDesktopUpdateNotes } from '@/lib/desktop'
import { useUpdateStore } from './updateStore'

const settle = async () => {
  for (let i = 0; i < 20; i++) await Promise.resolve()
  await new Promise((r) => setTimeout(r, 0))
}

const DOCS = { docs: [{ schema: 1, version: '9.9.9', items: [] }], truncated: false }

beforeEach(() => {
  useUpdateStore.setState(useUpdateStore.getInitialState(), true)
  vi.mocked(checkDesktopUpdate).mockReset()
  vi.mocked(fetchDesktopUpdateNotes).mockReset()
})

describe('releaseNotes', () => {
  it('查到带结构化日志的新版：取一次，按版本存下', async () => {
    vi.mocked(checkDesktopUpdate).mockResolvedValue({ version: '9.9.9', hasNotes: true })
    vi.mocked(fetchDesktopUpdateNotes).mockResolvedValue(DOCS)
    await useUpdateStore.getState().checkDesktop()
    await settle()
    expect(fetchDesktopUpdateNotes).toHaveBeenCalledWith('9.9.9')
    expect(useUpdateStore.getState().releaseNotes).toEqual({ version: '9.9.9', ...DOCS })

    // 再查一次同一版本：已经有了，不重复取
    await useUpdateStore.getState().checkDesktop()
    await settle()
    expect(fetchDesktopUpdateNotes).toHaveBeenCalledTimes(1)
    expect(useUpdateStore.getState().releaseNotes?.version).toBe('9.9.9')
  })

  it('清单不带 notes_url：不去取', async () => {
    vi.mocked(checkDesktopUpdate).mockResolvedValue({ version: '9.9.9' })
    await useUpdateStore.getState().checkDesktop()
    await settle()
    expect(fetchDesktopUpdateNotes).not.toHaveBeenCalled()
    expect(useUpdateStore.getState().releaseNotes).toBeNull()
  })

  it('取不到：保持 null（界面退回摘要），不报错', async () => {
    vi.mocked(checkDesktopUpdate).mockResolvedValue({ version: '9.9.9', hasNotes: true })
    vi.mocked(fetchDesktopUpdateNotes).mockResolvedValue(null)
    await useUpdateStore.getState().checkDesktop()
    await settle()
    expect(useUpdateStore.getState().releaseNotes).toBeNull()
    expect(useUpdateStore.getState().desktopError).toBeNull()
  })

  it('日志回来之前候选换了版本：旧版本的日志不放进来', async () => {
    let resolve!: (v: typeof DOCS) => void
    vi.mocked(fetchDesktopUpdateNotes).mockReturnValueOnce(new Promise((r) => (resolve = r)))
    vi.mocked(checkDesktopUpdate).mockResolvedValueOnce({ version: '9.9.9', hasNotes: true })
    await useUpdateStore.getState().checkDesktop()
    vi.mocked(checkDesktopUpdate).mockResolvedValueOnce({ version: '10.0.0' })
    await useUpdateStore.getState().checkDesktop()
    resolve(DOCS)
    await settle()
    expect(useUpdateStore.getState().desktopUpdate?.version).toBe('10.0.0')
    expect(useUpdateStore.getState().releaseNotes).toBeNull()
  })

  it('换成别的版本（或没有新版）时丢掉旧日志', async () => {
    useUpdateStore.setState({ releaseNotes: { version: '9.9.9', ...DOCS } })
    vi.mocked(checkDesktopUpdate).mockResolvedValue(null)
    await useUpdateStore.getState().checkDesktop()
    expect(useUpdateStore.getState().releaseNotes).toBeNull()
  })
})
