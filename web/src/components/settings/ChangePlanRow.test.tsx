/**
 * 「改图前先给我看修改方案」开关（ADR 0206 PR 4，默认开）：
 * ① 后端没给 `change_plan_enabled`（老后端 / 还没探测到）→ 整行不存在；② 一行开关，状态取后端值（缺省开）；
 * ③ 切换调设置接口，失败退回原样；④ 这一行只有标签。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  setChangePlanEnabled: vi.fn(),
  setAnswerBlocksEnabled: vi.fn(),
}))

import { setAnswerBlocksEnabled, setChangePlanEnabled } from '@/lib/api'
import { t } from '@/i18n'
import { useAiStore } from '@/store/aiStore'
import { ChangePlanRow } from './ChangePlanRow'
import { agentCaps, capsOf } from './testCaps'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const putMock = vi.mocked(setChangePlanEnabled)
const putBlocks = vi.mocked(setAnswerBlocksEnabled)
const label = t('settings.agents.changePlan', { ns: 'dialogs' })

let host: HTMLDivElement
let root: Root

async function mount(flag: boolean | undefined, blocks?: boolean) {
  const caps = capsOf([agentCaps()])
  if (flag === undefined) delete caps.change_plan_enabled
  else caps.change_plan_enabled = flag
  if (blocks === undefined) delete caps.answer_blocks_enabled
  else caps.answer_blocks_enabled = blocks
  useAiStore.setState({ caps, loadCaps: vi.fn(async () => {}) })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(<ChangePlanRow />)
  })
}

const sw = () => document.querySelector('[data-change-plan-switch] [role="switch"]') as HTMLButtonElement | null

beforeEach(() => {
  putMock.mockReset()
  putBlocks.mockReset()
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.body.innerHTML = ''
})

describe('ChangePlanRow', () => {
  it('后端没给该键：不渲染任何东西', async () => {
    await mount(undefined)
    expect(document.querySelector('[data-change-plan-switch]')).toBeNull()
  })

  it('一行开关，标签就是那一句，没有说明 / 警告；后端值为开时是开', async () => {
    await mount(true)
    expect(document.querySelector('[data-change-plan-switch]')!.textContent).toBe(label)
    expect(sw()?.getAttribute('aria-checked')).toBe('true')
    expect(document.querySelector('[data-group-notice], [role="alert"], [data-setting-status]')).toBeNull()
  })

  it('关掉：调设置接口并显示为关', async () => {
    putMock.mockResolvedValue({ change_plan_enabled: false })
    await mount(true)
    await act(async () => sw()!.click())
    expect(putMock).toHaveBeenCalledWith(false)
    expect(sw()?.getAttribute('aria-checked')).toBe('false')
  })

  it('保存失败：退回原状态', async () => {
    putMock.mockRejectedValue(new Error('boom'))
    await mount(true)
    await act(async () => sw()!.click())
    await act(async () => {})
    expect(sw()?.getAttribute('aria-checked')).toBe('true')
  })

  it('结构块（ADR 0245）：老后端没这一键不出；有则在下面一行，默认关，切换调自己的接口', async () => {
    await mount(true)
    expect(document.querySelector('[data-answer-blocks-switch]')).toBeNull()
    act(() => root.unmount())
    host.remove()
    putBlocks.mockResolvedValue({ answer_blocks_enabled: true })
    await mount(true, false)
    const row = document.querySelector('[data-answer-blocks-switch]')!
    expect(row.textContent).toBe(t('settings.agents.answerBlocks', { ns: 'dialogs' }))
    const bs = () => row.querySelector('[role="switch"]') as HTMLButtonElement
    expect(bs().getAttribute('aria-checked')).toBe('false')
    await act(async () => bs().click())
    expect(putBlocks).toHaveBeenCalledWith(true)
    expect(putMock).not.toHaveBeenCalled()
    expect(bs().getAttribute('aria-checked')).toBe('true')
  })

  it('修改方案关着：结构块那一行不出现（结构块走的是方案这条路）', async () => {
    await mount(false, true)
    expect(document.querySelector('[data-change-plan-switch]')).not.toBeNull()
    expect(document.querySelector('[data-answer-blocks-switch]')).toBeNull()
  })
})
