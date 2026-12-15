/**
 * 切换界面语言后，画布上已经挂着的子图角标要立即换语言（1.0.0 验收 F32，#2920）。
 * 主语：`RenderStatusBadge` 的角标文字。`info` 是 useMemo 出来的，文案在回调里成文，
 * 依赖里没有语言就会一直停在上一种语言，要等下次渲染才变。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (orig) => {
  const real = await orig<typeof import('@/lib/api')>()
  return { ...real, fetchRuntimeStatus: vi.fn(), fetchRuntimeAssets: vi.fn() }
})

import type { CapturedFigureDescriptor, NativeSessionInfo, NativeSessionState } from '@/lib/api'
import { applyLocale } from '@/i18n'
import { PanelView } from '@/canvas/PanelView'
import { renderKeyOf } from '@/store/renderStore'
import { useNativeSessionStore } from '@/store/nativeSessionStore'
import { useRenderStore } from '@/store/renderStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import type { PanelObject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const FILE_ID = 'runtime:fig.py#Fig1'

const desc = (): CapturedFigureDescriptor => ({
  asset_id: FILE_ID,
  script: 'fig.py',
  entry: '__main__',
  stem: 'Fig1',
  capture_source: 'pyplot',
  execution_profile: 'native',
  original_artifact: null,
  size_mm: [80, 60],
  source_fingerprint: 'sha256:x',
  can_writeback_artifact: false,
  can_writeback_source: false,
})

const session = (state: NativeSessionState, editable: boolean): NativeSessionInfo => ({
  session_id: 'native-1',
  project_root: '/p',
  interpreter: '/p/.venv/bin/python',
  interpreter_fingerprint: 'fp',
  target_kind: 'script',
  target_display: 'fig.py',
  cwd: '/p',
  arg_count: 0,
  python_version: '3.12.1',
  state,
  barrier_reason: '',
  process_pid: 1,
  stems: ['Fig1'],
  descriptors: [desc()],
  script_error: null,
  terminal_error: null,
  exit_code: null,
  figures_captured: 1,
  started_at: 1,
  last_event_at: 1,
  sequence: 1,
  editable,
})

const panel = (): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    fileId: FILE_ID,
    fileKind: 'runtime',
    x: 0,
    y: 0,
    w: 80,
    h: 60,
    nativeW: 80,
    nativeH: 60,
    overrides: [],
    name: 'Fig1',
    source: {
      script: 'fig.py',
      entry: '__main__',
      stem: 'Fig1',
      captureSource: 'pyplot',
      fingerprint: 'sha256:x',
      sizeMm: [80, 60],
    },
  }) as unknown as PanelObject

let root: Root
let host: HTMLDivElement

// 先把挂载后排队的微任务（异步 effect 的收尾）冲干净再断言：否则之后切语言那一下 `await act`
// 会顺带把它们的重渲染带出来，角标"碰巧"换了语言，用例照样绿（第一版就是这样漏红的）
const render = async () => {
  await act(async () => root.render(<PanelView obj={panel()} />))
  await act(async () => {})
}

beforeEach(() => {
  vi.mocked(
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    (globalThis as any).fetch ?? (() => {}),
  )
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  useNativeSessionStore.setState({ sessions: {}, pendingQueue: [] })
  useRuntimeAssetStore.setState({
    byId: {
      [FILE_ID]: {
        status: 'possibly_stale',
        cached: true,
        registered: true,
        profile: 'native',
        checked: true,
      },
    },
  })
  // **`render.stale` 必须真的置上**：它和 native 是这条链上相邻的两档，
  // 而"相邻"正是排序缺陷唯一藏得住的地方。不置的话这条用例量到的是
  // native vs runtimeBadge（隔着一档），换回原排法照样绿——第一版就是
  // 这么漏掉变异 A 的。
  useRenderStore.setState({
    byKey: { [renderKeyOf(panel())]: { stale: true, status: 'idle' } },
    latest: {},
    building: {},
    tracked: {},
  } as never)
})

afterEach(async () => {
  await applyLocale('zh-CN')
  act(() => root.unmount())
  host.remove()
  useNativeSessionStore.setState({ sessions: {}, pendingQueue: [] })
  useRuntimeAssetStore.getState().clear()
})

const text = () => document.body.textContent ?? ''

describe('面板角标跟随界面语言', () => {
  it('会话结束 + 脚本已更新：zh-CN →「重新运行」，切到 en-US 后立即变「Run again」', async () => {
    useNativeSessionStore.setState({ sessions: {} })
    await render()
    expect(text()).toContain('重新运行')
    await act(async () => {
      await applyLocale('en-US')
    })
    expect(text()).toContain('Run again')
    expect(text()).not.toContain('重新运行')
  })

  it('脚本已更新（过期）角标同样换语言', async () => {
    useNativeSessionStore.setState({ sessions: { 'native-1': session('barrier', true) } })
    await render()
    expect(text()).toContain('脚本已更新')
    await act(async () => {
      await applyLocale('en-US')
    })
    expect(text()).toContain('Script changed')
    expect(text()).not.toContain('脚本已更新')
  })
})
