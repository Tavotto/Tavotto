/** Pro 功能列表的线上内容：先内置，再本机缓存，再新取的；取不到、换语言、旧版没有的图标都要站得住。 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import type { LicenseStatus, OnlineProItem } from '@/lib/api'
import { ProFeatures } from './ProFeatures'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const STATUS = { enabled: true, licensed: true, state: 'active', features: ['style-brush'], exp: null } as unknown as LicenseStatus
const item = (id: string, feature: string, over: Partial<OnlineProItem> = {}): OnlineProItem => ({
  id, feature, icon: 'paintbrush', demo: null,
  text: { name: `线上 ${id}`, line: '{{product}} 说明' }, fallback: { name: `EN ${id}`, line: 'EN line' }, ...over,
})
let root: Root
let bodies: { refresh: boolean; locale: string }[]
let reply: (refresh: boolean) => Promise<unknown>

beforeEach(() => {
  document.body.innerHTML = ''
  bodies = []
  vi.stubGlobal('fetch', vi.fn(async (_u: string, init: RequestInit) => {
    const b = JSON.parse(String(init.body))
    bodies.push(b)
    const body = await reply(b.refresh)
    return { ok: true, status: 200, json: async () => body, headers: new Headers() }
  }))
})
afterEach(() => { act(() => root.unmount()); vi.unstubAllGlobals() })

async function render() {
  const host = document.body.appendChild(document.createElement('div'))
  root = createRoot(host)
  await act(async () => root.render(<TooltipProvider><ProFeatures status={STATUS} owned /></TooltipProvider>))
  await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
}
const rows = () => [...document.querySelectorAll<HTMLElement>('[data-pro-feature]')]
const keys = () => rows().map((r) => r.dataset.proFeature)

it('没有线上内容：内置七项原样', async () => {
  reply = async () => ({ items: null })
  await render()
  expect(keys()).toHaveLength(7)
  expect(keys()[0]).toBe('hosted-ai')
})

it('先读本机、再联网一次；新取的替换旧的，顺序与文字以线上为准，有没有仍问授权', async () => {
  reply = async (refresh) => ({ items: refresh ? [item('brush', 'style-brush'), item('agent', 'hosted-ai')] : [item('agent', 'hosted-ai')] })
  await render()
  expect(bodies.map((b) => b.refresh)).toEqual([false, true])
  expect(keys()).toEqual(['style-brush', 'hosted-ai'])
  expect(rows()[0].textContent).toContain('线上 brush')
  expect(rows()[0].textContent).toContain('Tavotto 说明')
  expect(rows().map((r) => r.dataset.proFeatureIncluded)).toEqual(['true', 'false'])
})

it('联网那一步失败：保留本机已有的那份', async () => {
  reply = async (refresh) => {
    if (refresh) throw new Error('offline')
    return { items: [item('brush', 'style-brush')] }
  }
  await render()
  expect(keys()).toEqual(['style-brush'])
})

it('没有这种语言：内置就有的项用应用里的译文，新项用英文；不认识的图标不崩', async () => {
  reply = async () => ({ items: [item('brush', 'style-brush', { text: null, icon: 'nope' }), item('fresh', 'style-brush', { text: null, icon: 'nope' })] })
  await render()
  expect(rows()[0].textContent).not.toContain('EN brush')
  expect(rows()[1].textContent).toContain('EN fresh')
  expect(rows()[1].querySelector('svg')).not.toBeNull()
})
