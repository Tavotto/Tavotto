/**
 * 停在确认卡上的任务，没选中图 / 换了画布也看得见、答得了（否则卡等满时限就作废）；没有卡在等时助手页维持原样。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { answerAiConfirm, fetchAiConfirm, type AiConfirmCard } from '@/lib/api'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { agentCaps, capsOf } from '@/components/settings/testCaps'
import { useAgentConfirmStore } from '@/store/agentConfirmStore'
import { useAiStore, type AiSession } from '@/store/aiStore'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { AssistantPanel } from './AiPanel'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  fetchAiConfirm: vi.fn(),
  answerAiConfirm: vi.fn(async () => ({ ok: true })),
}))
vi.mock('@/lib/reviewRender', () => ({ buildReviewRender: vi.fn(() => ({ original: { figure_id: 'Fig1.pdf' } })) }))

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const panel = (id: string): PanelObject =>
  ({
    id, type: 'panel', x: 0, y: 0, w: 100, h: 75, fileId: `${id}.pdf`, fileKind: 'pdf', nativeW: 100, nativeH: 75,
    name: id, script: `/tmp/figs/${id}.py`, overrides: [],
  }) as unknown as PanelObject

const session: AiSession = {
  id: 's1', project: null, agent: 'claude', agentLabel: 'Custom', prompt: '把这张图发给王老师', script: '/tmp/figs/p1.py',
  panelId: 'p1', fileId: 'p1.pdf', gid: null, scope: 'figure', target: '整张图', entries: [], status: 'running',
  changed: false, diff: '', startedAt: 1_756_000_000_000,
}
const card: AiConfirmCard = {
  id: 'cf_1', session: 's1', kind: 'share', view: { title: '组图' },
  figure: { object_id: 'p1', panel_id: 'p1.pdf' }, preview: true, needs_preview: false,
}

let root: Root
let host: HTMLDivElement
const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel)
const setObjects = (objects: PanelObject[]) => useDocumentStore.setState((s) => ({ doc: { ...s.doc, objects } }) as never)
const select = (ids: string[]) => useSelectionStore.setState({ ids } as never)

async function mount() {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_confirm')
  setObjects([panel('p1'), panel('p2')])
  select(['p1'])
  useUiStore.setState({ elementPanelId: null, selectedGids: [] } as never)
  useAiStore.setState({ sessions: [session] })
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

beforeEach(() => {
  localStorage.clear()
  document.body.innerHTML = ''
  vi.clearAllMocks()
  useAgentConfirmStore.setState({ cards: {}, notices: {} })
  useAiStore.setState({ sessions: [], scope: 'figure', caps: capsOf([agentCaps()]), agent: 'codex', models: {}, efforts: {} })
  vi.mocked(fetchAiConfirm).mockResolvedValue({ card })
})
afterEach(async () => {
  await act(async () => root?.unmount())
})

describe('确认卡在助手页里不因选区丢失', () => {
  it('取消选中后卡还在、仍能回答', async () => {
    await mount()
    await act(async () => select([]))
    expect(q('[data-ai-confirm="share"]')).not.toBeNull()
    await act(async () => q<HTMLButtonElement>('[data-ai-confirm-yes]')!.click())
    expect(answerAiConfirm).toHaveBeenCalledWith('s1', null, expect.objectContaining({ card_id: 'cf_1', answer: 'yes' }))
  })

  it('换到没有这张图的画布：卡还在，说明要回那张画布', async () => {
    await mount()
    await act(async () => {
      setObjects([])
      select([])
    })
    expect(q('[data-ai-confirm-why]')!.textContent).toBe('这张图不在当前画布上。请先打开它所在的画布，再确认。')
  })

  it('选中别的图时卡也在；没有卡在等就维持原样', async () => {
    await mount()
    await act(async () => select(['p2']))
    expect(q('[data-ai-confirm="share"]')).not.toBeNull()
    vi.mocked(fetchAiConfirm).mockResolvedValue({ card: null })
    await act(async () => useAgentConfirmStore.getState().onHint('s1', null, undefined, 'share'))
    expect(q('[data-ai-confirm]')).toBeNull()
    expect(host.textContent).not.toContain('把这张图发给王老师')
  })
})
