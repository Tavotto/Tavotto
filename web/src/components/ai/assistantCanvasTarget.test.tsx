/**
 * 改图助手的目标是整张画布时（ADR 0235 第 1 期）：选中 ≥ 2 张可编辑的图、或没选而画布上有 ≥ 2 张时，输入框可用、发送走画布级请求；
 * 选中恰好 1 张仍是那张图的助手；不接附件。后端桩在 api 一层。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { t } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { agentCaps, capsOf, connectCapsOf, connection } from '@/components/settings/testCaps'
import { useAiStore } from '@/store/aiStore'
import { useDocumentStore } from '@/store/documentStore'
import { useChangePlanStore } from '@/store/changePlanStore'
import { useLayoutArrangeStore } from '@/store/layoutArrangeStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject, type PanelObject } from '@/types/document'

const createLayoutArrangePlan = vi.fn()
const getLayoutArrangePlan = vi.fn()
const createChangePlan = vi.fn()
const getChangePlan = vi.fn()
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createChangePlan: (...a: unknown[]) => createChangePlan(...a),
  getChangePlan: (...a: unknown[]) => getChangePlan(...a),
  createLayoutArrangePlan: (...a: unknown[]) => createLayoutArrangePlan(...a),
  getLayoutArrangePlan: (...a: unknown[]) => getLayoutArrangePlan(...a),
}))

import { AssistantPanel } from './AiPanel'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const ai = (k: string, v?: Record<string, unknown>) => t(k, { ns: 'ai', ...(v ?? {}) })
const fig = (id: string): PanelObject =>
  ({ id, type: 'panel', x: 0, y: 0, w: 100, h: 75, fileId: `${id}.pdf`, fileKind: 'pdf', nativeW: 100, nativeH: 75, name: id, script: `/tmp/${id}.py`, overrides: [] }) as unknown as PanelObject

let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel)

async function mount(objects: PanelObject[], selected: string[]) {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_canvas_target')
  useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects } }) as never)
  useSelectionStore.setState({ ids: selected } as never)
  useUiStore.setState({ elementPanelId: null, selectedGids: [] } as never)
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root.render(
      <TooltipProvider>
        <AssistantPanel />
      </TooltipProvider>,
    )
  })
}
const type = async (text: string) => {
  const box = q<HTMLTextAreaElement>('[data-ai-input]')!
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  await act(async () => {
    setter.call(box, text)
    box.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

beforeEach(() => {
  localStorage.clear()
  document.body.innerHTML = ''
  createLayoutArrangePlan.mockReset().mockResolvedValue({ plan_id: 'L1', state: 'running' })
  getLayoutArrangePlan.mockReset().mockResolvedValue({ plan_id: 'L1', state: 'running' })
  createChangePlan.mockReset().mockResolvedValue({ plan_id: 'p1', state: 'running' })
  getChangePlan.mockReset().mockResolvedValue({ plan_id: 'p1', state: 'running' })
  useChangePlanStore.getState().clear()
  useLayoutArrangeStore.getState().clear()
  useAiStore.setState({ sessions: [], scope: 'figure', caps: capsOf([agentCaps()], { change_plan_enabled: true }), agent: 'codex', models: {}, efforts: {} })
})
afterEach(async () => {
  await act(async () => root?.unmount())
})

describe('目标是整张画布', () => {
  it('没选任何图、画布上有 3 张：输入框可用，占位说明张数，空态仍列出名字可点选单张', async () => {
    await mount([fig('a'), fig('b'), fig('c')], [])
    const box = q<HTMLTextAreaElement>('[data-ai-input]')!
    expect(box.disabled).toBe(false)
    expect(box.placeholder).toBe(ai('panel.canvasPlaceholder', { count: 3 }))
    expect(q('[data-ai-scroller]')!.textContent).toContain(ai('panel.canvasTitle'))
    expect(host.querySelectorAll('[data-ai-pick-panel]')).toHaveLength(3)
    expect(q('[data-ai-target]')).toBeNull()
  })

  it('选中 2 张：发送 = 画布级请求，范围是所选的两张；输入框清空，回合出现在对话里', async () => {
    await mount([fig('a'), fig('b'), fig('c')], ['a', 'c'])
    expect(q<HTMLTextAreaElement>('[data-ai-input]')!.placeholder).toBe(ai('panel.canvasPlaceholder', { count: 2 }))
    await type('把这两张图排成一个故事')
    await act(async () => q<HTMLButtonElement>('[data-ai-send]')!.click())
    await vi.waitFor(() => expect(createLayoutArrangePlan).toHaveBeenCalledOnce())
    expect(createLayoutArrangePlan.mock.calls[0][0]).toMatchObject({ instruction: '把这两张图排成一个故事', scope: ['a', 'c'] })
    expect(q<HTMLTextAreaElement>('[data-ai-input]')!.value).toBe('')
    expect(q('[data-layout-arrange-turn]')).toBeTruthy()
    expect(q('[data-layout-arrange-turn]')!.textContent).toContain('把这两张图排成一个故事')
  })

  it('选中恰好 1 张：仍是那张图的助手，不是画布请求', async () => {
    await mount([fig('a'), fig('b')], ['a'])
    expect(q('[data-ai-target]')!.textContent).toContain('a')
    expect(q<HTMLTextAreaElement>('[data-ai-input]')!.placeholder).toBe(ai('panel.placeholder'))
  })

  it('整张画布的输入框不收附件：回形针禁用', async () => {
    await mount([fig('a'), fig('b')], [])
    expect(q<HTMLButtonElement>('[data-ai-attach-btn]')!.disabled).toBe(true)
  })

  it('对照：画布上只有 1 张图（不是画布目标）时附件入口不是因画布而禁用的——它是那张图的助手', async () => {
    await mount([fig('a')], [])
    expect(q<HTMLButtonElement>('[data-ai-attach-btn]')!.disabled).toBe(false)
  })

  it('逐图修改扇出的批卡：同组画（一摞），用户的话只画一次气泡，没选图也看得到', async () => {
    getLayoutArrangePlan.mockResolvedValue({
      plan_id: 'L1',
      state: 'ready',
      plan: { intent: 'edit', reply: '', todos: [], over_limit: 0, unhandled: [], refs: {}, edits: [{ ref: 'P1', panel_id: 'a', instruction: '字号改 8' }, { ref: 'P2', panel_id: 'b', instruction: '线宽改 1' }] },
    })
    await mount([fig('a'), fig('b')], [])
    await type('统一字号和线宽')
    await act(async () => q<HTMLButtonElement>('[data-ai-send]')!.click())
    await act(async () => {
      await new Promise((r) => setTimeout(r, 1500))
    })
    await vi.waitFor(() => expect(createChangePlan).toHaveBeenCalledTimes(2), { timeout: 4000 })
    expect(host.querySelectorAll('[data-change-plan-batch-group]')).toHaveLength(1)
    const bubbles = Array.from(host.querySelectorAll('[data-change-plan-user]')).map((b) => b.textContent)
    expect(bubbles).toEqual(['统一字号和线宽'])
  })
})

describe('整张画布也能选 AI 与模型', () => {
  const twoConnections = () =>
    connectCapsOf([
      connection('deepseek', { label: 'DeepSeek', models: ['ds-a', 'ds-b'], default_model: 'ds-a' }),
      connection('kimi', { label: 'Kimi', models: ['km-a', 'km-b'], default_model: 'km-a' }),
    ], { change_plan_enabled: true })

  it('画布回合的输入框里有模型胶囊；弹层里只有「AI 与模型」，没有作用范围', async () => {
    useAiStore.setState({ caps: twoConnections(), connection: 'deepseek' } as never)
    await mount([fig('a'), fig('b')], [])
    const pill = q<HTMLButtonElement>('[data-ai-pill="model"]')!
    expect(pill).toBeTruthy()
    await act(async () => pill.click())
    expect(document.querySelector('[data-ai-agent-model="select"]')).toBeTruthy()
    expect(document.body.textContent).not.toContain(ai('panel.scopeTitle'))
  })

  it('选了别的连接与型号，发出去的画布级请求带的就是它', async () => {
    useAiStore.setState({ caps: twoConnections(), connection: 'deepseek' } as never)
    await mount([fig('a'), fig('b')], [])
    await act(async () => q<HTMLButtonElement>('[data-ai-pill="model"]')!.click())
    await act(async () => document.querySelector<HTMLButtonElement>('[data-ai-connection="kimi"]')!.click())
    await act(async () => document.querySelector<HTMLInputElement>('[data-ai-model-item="km-b"] input')!.click())
    await type('排成一个故事')
    await act(async () => q<HTMLButtonElement>('[data-ai-send]')!.click())
    await vi.waitFor(() => expect(createLayoutArrangePlan).toHaveBeenCalledOnce())
    expect(createLayoutArrangePlan.mock.calls[0][0]).toMatchObject({ connection: 'kimi', model: 'km-b' })
  })
})
