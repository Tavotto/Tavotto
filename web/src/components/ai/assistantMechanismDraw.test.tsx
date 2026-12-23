/**
 * 绘制机理图的入口（ADR 0223 修订 2026-12-24）：谁看得见、谁点得动、发出去的是什么。
 * 判据的主语：真发出去的请求体（`createVectorEditPlan` 的入参带 `draw: true`、空选区），以及没授权时一次都不发。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import '@/hooks/useServerEvents'
import { createVectorEditPlan, getVectorEditPlan } from '@/lib/api'
import { createDraftBackend } from '@/test/aiDraftBackend'
import { setCurrentProjectId } from '@/lib/session'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { agentCaps, capsOf } from '@/components/settings/testCaps'
import { useAiStore } from '@/store/aiStore'
import { useChangePlanStore } from '@/store/changePlanStore'
import { useDocumentStore } from '@/store/documentStore'
import { useLicenseStore } from '@/store/licenseStore'
import { mechanismAccess, openMechanismDraw, useMechanismDrawStore } from '@/store/mechanismDrawStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject } from '@/types/document'
import { AssistantPanel } from './AiPanel'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createVectorEditPlan: vi.fn(),
  getVectorEditPlan: vi.fn(),
}))

Element.prototype.scrollIntoView ??= function scrollIntoView() {}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root | null = null
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel)
const settle = async () => {
  for (let i = 0; i < 30; i++) await act(async () => new Promise((r) => setTimeout(r, 0)))
}
const mount = async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => root!.render(<TooltipProvider><AssistantPanel /></TooltipProvider>))
  await settle()
}
const typeText = async (text: string) => {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  const el = q<HTMLTextAreaElement>('[data-ai-input]')!
  await act(async () => {
    setter.call(el, text)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const PRO = { enabled: true, licensed: true, state: 'active', features: ['mechanism-diagram'] } as never
const FREE = { enabled: true, licensed: false, state: 'none', features: [] } as never
const caps = (over: object = {}) => capsOf([agentCaps()], { change_plan_enabled: true, mechanism_draw: 'early_access', ...over } as never)

beforeEach(async () => {
  const be = createDraftBackend()
  globalThis.fetch = (async (url: unknown, init?: RequestInit) => be.handle(String(url), init) ?? new Response('{}')) as typeof fetch
  localStorage.clear()
  setCurrentProjectId('pa')
  vi.mocked(createVectorEditPlan).mockReset().mockResolvedValue({ plan_id: 'vp1', state: 'running' })
  vi.mocked(getVectorEditPlan).mockReset().mockResolvedValue({ plan_id: 'vp1', state: 'running' } as never)
  useUiStore.setState({ elementPanelId: null, selectedGids: [], proOpen: false, rightTab: 'assistant' } as never)
  useChangePlanStore.setState({ entries: {}, order: [], dialogKey: null })
  useAiStore.setState({ sessions: [], submissions: {}, scope: 'figure', caps: caps(), agent: 'codex', models: {}, efforts: {} })
  useLicenseStore.setState({ status: PRO })
  useMechanismDrawStore.setState({ active: false })
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_draw')
  useSelectionStore.setState({ ids: [] } as never)
})
afterEach(async () => {
  if (root) await act(async () => root!.unmount())
  root = null
  document.body.innerHTML = ''
})

describe('谁看得见这个入口', () => {
  it('抢先体验期间：Pro 能用，没有 Pro 的看得见但要去 Pro 页；放开之后人人可用、不带标记', () => {
    expect(mechanismAccess(caps(), PRO)).toBe('early')
    expect(mechanismAccess(caps(), FREE)).toBe('locked')
    expect(mechanismAccess(caps({ mechanism_draw: 'open' }), FREE)).toBe('open')
  })
  it('老后端没有这一格、方案卡开关关着、授权入口整个没开：不出现', () => {
    expect(mechanismAccess(caps({ mechanism_draw: undefined }), PRO)).toBe('hidden')
    expect(mechanismAccess(caps({ change_plan_enabled: false }), PRO)).toBe('hidden')
    expect(mechanismAccess(caps(), { enabled: false } as never)).toBe('hidden')
  })
})

describe('助手面板里的绘制机理图', () => {
  it('空画布：点入口 → 输入框可用 → 发出去的是整张图请求；返回就退出', async () => {
    await mount()
    expect(q<HTMLTextAreaElement>('[data-ai-input]')!.disabled).toBe(true)
    await act(async () => q('[data-ai-draw-entry="early"]')!.click())
    await settle()
    expect(q('[data-ai-empty="draw"]')).not.toBeNull()
    await typeText('锂离子电池充放电')
    await act(async () => q('[data-ai-send]')!.click())
    await settle()
    expect(createVectorEditPlan).toHaveBeenCalledTimes(1)
    expect(vi.mocked(createVectorEditPlan).mock.calls[0][0]).toMatchObject({ instruction: '锂离子电池充放电', selection: [], draw: true })
    await act(async () => q('[data-ai-draw-entry="back"]')!.click())
    expect(q('[data-ai-draw-entry="early"]')).not.toBeNull()
  })

  it('没有 Pro：点了打开 Pro 页，不进绘制、不发请求', async () => {
    useLicenseStore.setState({ status: FREE })
    await mount()
    await act(async () => q('[data-ai-draw-entry="locked"]')!.click())
    expect(useUiStore.getState().proOpen).toBe(true)
    expect(useMechanismDrawStore.getState().active).toBe(false)
    expect(createVectorEditPlan).not.toHaveBeenCalled()
  })

  it('画布上选中了别的东西 = 转去改它，退出绘制', async () => {
    await mount()
    await act(async () => openMechanismDraw())
    await act(async () => useSelectionStore.setState({ ids: ['t1'] } as never))
    expect(useMechanismDrawStore.getState().active).toBe(false)
  })
})
