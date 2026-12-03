/**
 * 内置改图助手的参考图（ADR 0223 §四，复刻前端）：空选区时拖入 / 选一张图就进矢量助手；只认一张，再加一张换掉并说一句；图只在页面内存里，
 * 随这一次请求（`reference.data_base64`）带过去，**不走** ADR 0175 的暂存端点（那条会落盘）；发完即丢。
 * 判据的主语：真发出去的请求体（`createVectorEditPlan` 的入参）与 `uploadAiAttachment` 一次都没被调用。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import '@/hooks/useServerEvents'
import { ApiError, createVectorEditPlan, fetchAiRequest, fetchAiSession, getVectorEditPlan, uploadAiAttachment } from '@/lib/api'
import { __resetWriteStampForTests } from '@/lib/aiDraft'
import { createDraftBackend } from '@/test/aiDraftBackend'
import { setCurrentProjectId } from '@/lib/session'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { agentCaps, capsOf } from '@/components/settings/testCaps'
import { useAiStore } from '@/store/aiStore'
import { useAiAttachStore } from '@/store/aiAttachStore'
import { useChangePlanStore } from '@/store/changePlanStore'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject } from '@/types/document'
import { AssistantPanel } from './AiPanel'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  createVectorEditPlan: vi.fn(),
  getVectorEditPlan: vi.fn(),
  fetchAiRequest: vi.fn(),
  fetchAiSession: vi.fn(),
  uploadAiAttachment: vi.fn(),
}))
const prepared = vi.hoisted(() => ({ fail: false }))
vi.mock('@/lib/aiAttachments', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/lib/aiAttachments')>()
  return {
    ...real,
    prepareAttachment: async (file: File) => (prepared.fail ? { ok: false, reason: 'tooLarge' } : real.prepareAttachment(file)),
  }
})

Element.prototype.scrollIntoView ??= function scrollIntoView() {}
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const PNG_B64 = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
const PNG = Uint8Array.from(atob(PNG_B64), (c) => c.charCodeAt(0))
const png = (name = 'ref.png') => new File([PNG], name, { type: 'image/png' })
const csv = () => new File(['a,b\n1,2\n'], 'data.csv', { type: 'text/csv' })

let root: Root | null = null
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel)
const qa = (sel: string) => Array.from(host.querySelectorAll<HTMLElement>(sel))
const settle = async () => {
  for (let i = 0; i < 30; i++) await act(async () => new Promise((r) => setTimeout(r, 0)))
}
const mount = async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  await act(async () => {
    root!.render(
      <TooltipProvider>
        <AssistantPanel />
      </TooltipProvider>,
    )
  })
  await settle()
}
const drop = async (files: File[]) => {
  const ev = new Event('drop', { bubbles: true, cancelable: true })
  Object.defineProperty(ev, 'dataTransfer', { value: { files, types: ['Files'] } })
  await act(async () => {
    q('[data-ai-composer]')!.dispatchEvent(ev)
  })
  await settle()
  return ev
}
const typeText = async (text: string) => {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  const el = q<HTMLTextAreaElement>('[data-ai-input]')!
  await act(async () => {
    setter.call(el, text)
    el.dispatchEvent(new Event('input', { bubbles: true }))
  })
}

let be: ReturnType<typeof createDraftBackend>

beforeEach(async () => {
  __resetWriteStampForTests()
  be = createDraftBackend()
  globalThis.fetch = (async (url: unknown, init?: RequestInit) => be.handle(String(url), init) ?? new Response('{}')) as typeof fetch
  localStorage.clear()
  setCurrentProjectId('pa')
  prepared.fail = false
  vi.mocked(createVectorEditPlan).mockReset().mockResolvedValue({ plan_id: 'vp1', state: 'running' })
  vi.mocked(getVectorEditPlan).mockReset().mockResolvedValue({ plan_id: 'vp1', state: 'running' } as never)
  vi.mocked(uploadAiAttachment).mockReset()
  vi.mocked(fetchAiRequest).mockReset().mockRejectedValue(new TypeError('down'))
  vi.mocked(fetchAiSession).mockReset().mockRejectedValue(new ApiError('nf', 404, {}))
  useUiStore.setState({ status: null, confirm: null, elementPanelId: null, selectedGids: [] } as never)
  useAiAttachStore.setState({ byTarget: {} })
  useChangePlanStore.setState({ entries: {}, order: [], dialogKey: null })
  useAiStore.setState({
    sessions: [], submissions: {}, scope: 'figure',
    caps: capsOf([agentCaps()], { change_plan_enabled: true }), agent: 'codex', models: {}, efforts: {},
  })
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_vector_ref')
  useSelectionStore.setState({ ids: [] } as never) // 空选区、没有目标图
})
afterEach(async () => {
  if (root) await act(async () => root!.unmount())
  root = null
  document.body.innerHTML = ''
})

describe('矢量助手的参考图', () => {
  it('MIME 为空的 PNG / JPEG 照样收（按文件头认）；GIF / SVG / 文本不收', async () => {
    await mount()
    await drop([new File([PNG], 'blank-type.png', { type: '' })])
    expect(qa('[data-ai-vector-ref] [data-ai-attach-chip]')).toHaveLength(1)
    await act(async () => q<HTMLElement>('[data-ai-attach-remove]')!.click())
    await drop([new File(['GIF89a....'], 'a.gif', { type: 'image/gif' }), new File(['<svg xmlns="http://www.w3.org/2000/svg"/>'], 'a.svg', { type: 'image/svg+xml' }), csv()])
    expect(q('[data-ai-vector-ref]')).toBeNull()
  })

  it('选中矢量对象时附图、再取消选择而画布上只有一个脚本子图（目标回落到它）：不再停在参考图模式，输入框与发送走同一个分支', async () => {
    useDocumentStore.setState((s) => ({
      doc: {
        ...s.doc,
        objects: [
          { id: 'p1', type: 'panel', x: 0, y: 0, w: 100, h: 75, fileId: 'Fig1.pdf', fileKind: 'pdf', nativeW: 100, nativeH: 75, name: 'Fig1.pdf', script: 'p1.py', overrides: [] },
          { id: 't1', type: 'text', x: 5, y: 5, w: 20, h: 5, text: 'A', sizePt: 8, bold: false, align: 'left', color: '#000000' },
        ],
      },
    }) as never)
    useSelectionStore.setState({ ids: ['t1'] } as never)
    await mount()
    await drop([png()])
    await typeText('这是矢量助手的话')
    expect(qa('[data-ai-vector-ref]')).toHaveLength(1)
    await act(async () => useSelectionStore.setState({ ids: [] } as never))
    await settle()
    // 目标回落到脚本子图：输入框显示的是脚本改图的草稿（不是矢量助手那句），参考图卡不画，也不在矢量请求里带图
    expect(q<HTMLTextAreaElement>('[data-ai-input]')!.value).not.toBe('这是矢量助手的话')
    expect(q('[data-ai-vector-ref]')).toBeNull()
    expect(createVectorEditPlan).not.toHaveBeenCalled()
  })

  it('已附参考图：上方空状态整块隐藏、焦点进输入框；去掉附件后（没选对象）空状态回来', async () => {
    await mount()
    expect(host.textContent).toContain('选中一张可编辑的图')
    await drop([png()])
    expect(host.textContent).not.toContain('选中一张可编辑的图')
    expect(document.activeElement).toBe(q('[data-ai-input]'))
    await act(async () => q<HTMLElement>('[data-ai-attach-remove]')!.click())
    expect(host.textContent).toContain('选中一张可编辑的图')
  })

  it('参考图卡的去掉钮常驻（低对比）、带一圈描边；别处的附件卡默认仍是悬停才出现', async () => {
    await mount()
    await drop([png()])
    const chip = q('[data-ai-vector-ref] [data-ai-attach-chip]')!
    expect(chip.className).toContain('ring-border')
    expect(q('[data-ai-attach-remove]')!.className).toContain('opacity-70')
    expect(q('[data-ai-attach-remove]')!.className).not.toContain('opacity-0')
  })

  it('空选区：拖入一张图 → 附件卡出现、输入框可用；没附图时什么都不多', async () => {
    await mount()
    expect(q('[data-ai-vector-ref]')).toBeNull()
    expect(q<HTMLTextAreaElement>('[data-ai-input]')!.disabled).toBe(true)
    await drop([png()])
    expect(qa('[data-ai-vector-ref] [data-ai-attach-chip]')).toHaveLength(1)
    expect(q<HTMLTextAreaElement>('[data-ai-input]')!.disabled).toBe(false)
    expect(q('[data-ai-vector-ref-note]')).toBeNull()
    expect(uploadAiAttachment).not.toHaveBeenCalled() // 不走会落盘的暂存端点
  })

  it('只认一张：再拖一张换掉它并说一句（用户批准的原文）；非图片不收', async () => {
    await mount()
    await drop([csv()])
    expect(q('[data-ai-vector-ref]')).toBeNull() // 只有非图片：不收、不进矢量助手
    await drop([png('a.png')])
    await drop([png('b.png')])
    expect(qa('[data-ai-vector-ref] [data-ai-attach-chip]')).toHaveLength(1)
    expect(q('[data-ai-attach-chip]')!.getAttribute('title')).toBe('b.png')
    expect(q('[data-ai-vector-ref-note]')!.textContent).toBe('每次只参照一张图，已换成刚加入的这张。')
  })

  it('一次拖进两张图：只收第一张，同样说一句', async () => {
    await mount()
    await drop([png('a.png'), png('b.png')])
    expect(qa('[data-ai-attach-chip]')).toHaveLength(1)
    expect(q('[data-ai-attach-chip]')!.getAttribute('title')).toBe('a.png')
    expect(q('[data-ai-vector-ref-note]')!.textContent).toContain('每次只参照一张图')
  })

  it('图读不了：说一句（用户批准的原文），不进矢量助手、不卡住', async () => {
    prepared.fail = true
    await mount()
    await drop([png()])
    expect(q('[data-ai-vector-ref]')).toBeNull()
    expect(q('[data-ai-vector-ref-note]')!.textContent).toBe('无法读取所附图片，本次未参照该图绘制。')
  })

  it('点 × 去掉：附件卡与提示都没了', async () => {
    await mount()
    await drop([png()])
    await act(async () => q<HTMLElement>('[data-ai-attach-remove]')!.click())
    expect(q('[data-ai-vector-ref]')).toBeNull()
  })

  it('发送：请求体里带 reference.data_base64（就是这张图）、选区为空；发完附件卡就丢', async () => {
    await mount()
    await drop([png()])
    await typeText('照这个画一个细胞膜')
    await act(async () => q<HTMLElement>('[data-ai-send]')!.click())
    await settle()
    expect(createVectorEditPlan).toHaveBeenCalledTimes(1)
    const body = vi.mocked(createVectorEditPlan).mock.calls[0][0]
    expect(body.selection).toEqual([])
    expect(body.reference).toEqual({ data_base64: expect.any(String) })
    expect(atob(body.reference!.data_base64).startsWith('\x89PNG')).toBe(true)
    expect(q('[data-ai-vector-ref]')).toBeNull()
    expect(uploadAiAttachment).not.toHaveBeenCalled()
  })

  it('选了子图（脚本改图）时：不进矢量助手，也不出矢量附件卡', async () => {
    await useDocumentStore.setState((s) => ({
      doc: { ...s.doc, objects: [{ id: 'p1', type: 'panel', x: 0, y: 0, w: 100, h: 75, fileId: 'Fig1.pdf', fileKind: 'pdf', nativeW: 100, nativeH: 75, name: 'Fig1.pdf', script: 'p1.py', overrides: [] }] },
    }) as never)
    useSelectionStore.setState({ ids: ['p1'] } as never)
    vi.mocked(uploadAiAttachment).mockResolvedValue({ id: 'a'.repeat(32), kind: 'image', mime: 'image/png', bytes: 1, width: null, height: null, name: 'ref.png' })
    await mount()
    await drop([png()])
    expect(q('[data-ai-vector-ref]')).toBeNull()
    expect(uploadAiAttachment).toHaveBeenCalledTimes(1) // 脚本改图的附件照旧走暂存
  })
})
