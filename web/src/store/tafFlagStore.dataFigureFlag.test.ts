/**
 * 首页 / 工作台的「从数据到图」入口只认能力接口的 `data_figure_enabled`（`ai.data_figure.enabled`）：
 * 字段缺失（老后端、浏览器试用版）= 关；只有旧开关 `taf_enabled` 为真时数据入口不出现——旧的「从数据出图」表单
 * 仍由 `taf_enabled` 管（`assistantDataFigure.test.tsx` 看护）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fetchAiCapabilities } from '@/lib/api'
import { useAiStore } from '@/store/aiStore'
import { useTafFlagStore } from '@/store/tafFlagStore'

vi.mock('@/lib/api', async (orig) => ({
  ...(await orig<typeof import('@/lib/api')>()),
  fetchAiCapabilities: vi.fn(),
}))

type Caps = Awaited<ReturnType<typeof fetchAiCapabilities>>

beforeEach(() => {
  vi.mocked(fetchAiCapabilities).mockReset()
  useAiStore.setState({ caps: null })
  useTafFlagStore.setState({ enabled: true, settled: false })
  try {
    window.localStorage.removeItem('tavotto.data-figure-enabled')
  } catch {
    /* 没有存储也行 */
  }
})

describe('tafFlagStore 读 data_figure_enabled', () => {
  it.each([
    ['字段缺失（老后端）', {}, false],
    ['只有 taf_enabled 为真', { taf_enabled: true }, false],
    ['data_figure_enabled 为真，taf_enabled 为假', { taf_enabled: false, data_figure_enabled: true }, true],
    ['两个都为真', { taf_enabled: true, data_figure_enabled: true }, true],
    ['data_figure_enabled 为假，taf_enabled 为真', { taf_enabled: true, data_figure_enabled: false }, false],
  ])('后端回复：%s', async (_name, caps, want) => {
    vi.mocked(fetchAiCapabilities).mockResolvedValue(caps as unknown as Caps)
    await useTafFlagStore.getState().refresh()
    expect(useTafFlagStore.getState()).toMatchObject({ enabled: want, settled: true })
    expect(window.localStorage.getItem('tavotto.data-figure-enabled')).toBe(want ? '1' : '0')
  })

  it('助手面板已探测过：直接用它的 data_figure_enabled，不再多问', async () => {
    useAiStore.setState({ caps: { agents: [], endpoints: [], presets: [], checked_at_ms: 0, taf_enabled: true } as never })
    await useTafFlagStore.getState().refresh()
    expect(fetchAiCapabilities).not.toHaveBeenCalled()
    expect(useTafFlagStore.getState().enabled).toBe(false)
  })

  it('助手面板已探测过且 data_figure_enabled 为真：开', async () => {
    useAiStore.setState({ caps: { agents: [], endpoints: [], presets: [], checked_at_ms: 0, data_figure_enabled: true } as never })
    await useTafFlagStore.getState().refresh()
    expect(useTafFlagStore.getState().enabled).toBe(true)
  })
})
