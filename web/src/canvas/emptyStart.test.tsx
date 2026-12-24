/**
 * 起步那一屏（审计 T03）。
 *
 * 改造前四段提示各配一颗按钮——空画布、空素材、未选中对象、未选中可编辑图，
 * 每一段都在教用户一件事，而新用户此刻只需要知道**先做哪一件**。
 *
 * 这里守三件事：
 *   1. 画布中央只有**一个**主行动（「添加图」），次级入口画成文字链接而不是
 *      第二颗填色按钮（UI 视觉纪律：每个上下文最多一个填色主动作）；
 *   2. 「试用示例」走 `runTutorialEntry` 的统一入口——教程项目里自己不再出现；
 *   3. 项目里一张图都没有时，说明改成告诉用户**把什么文件放进项目目录**，
 *      因为「添加图」在那个状态下没有东西可添。素材清单还没回来时按「有」说。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { CanvasStage } from '@/canvas/CanvasStage'
import { CARD_W, EmptyPickCards, pickColumns, pickRows } from '@/canvas/EmptyPickCards'
import { WELCOME_SCAN_GRACE_MS } from '@/hooks/useWelcome'
import { LayerTree } from '@/components/left/LayerTree'
import { RestoreIssueBody } from '@/components/RestoreIssueBody'
import type { RestoreIssue } from '@/store/documentRestore'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { t } from '@/i18n'
import type { PanelInfo } from '@/lib/api'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { useProjectScanStore } from '@/store/projectScanStore'
import { useProjectStore } from '@/store/projectStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { setCurrentProjectId } from '@/lib/session'
import { emptyProject } from '@/types/document'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

/** jsdom 没有 ResizeObserver；CanvasStage 的视口上报靠它 */
class NoopResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = NoopResizeObserver as unknown as typeof ResizeObserver

vi.mock('@/lib/onboarding/tutorial', async (orig) => ({
  ...(await orig<Record<string, unknown>>()),
  runTutorialEntry: vi.fn(async () => ({ ok: true }) as const),
}))
const { runTutorialEntry } = await import('@/lib/onboarding/tutorial')

const sg = (key: string) => t(`stage.${key}`, { ns: 'workspace' })

const asset = (id: string): PanelInfo => ({
  id,
  name: id,
  folder: '.',
  kind: 'pdf',
  native_w_mm: 80,
  native_h_mm: 60,
  mtime: 1,
})

let root: Root

async function mount(node: React.ReactNode) {
  const el = document.createElement('div')
  document.body.appendChild(el)
  root = createRoot(el)
  await act(async () => {
    root.render(<TooltipProvider>{node}</TooltipProvider>)
  })
}

const byText = (text: string) =>
  [...document.querySelectorAll('button')].filter((b) => b.textContent?.trim() === text)

/** 画成按钮的那些（`Button` 的次按钮是纸面胶囊、主按钮黑底——静态就有底色；次级入口是裸文字链接，
 *  只有 hover 时才有底，所以按「不带前缀的底色类」判，`hover:bg-key-hover` 不算） */
const chromedButtons = () =>
  [...document.querySelectorAll('button')].filter((b) => /(^|\s)(bg-key|bg-ink)(\s|$)/.test(b.className))

beforeEach(async () => {
  document.body.innerHTML = ''
  vi.clearAllMocks()
  useAssetStore.setState({ panels: [], byId: {}, loaded: false })
  // 扫描已有结论（没有待生成的脚本）：欢迎状态不为等扫描而让位；等扫描的那条用例自己改回去
  useProjectScanStore.setState({ scan: { scan_id: 's', state: 'complete', targets: [] } as never, error: null })
  useProjectStore.setState({ project: { open: true, id: 'p1', figures_dir: '/figs' } })
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_empty_start')
  useSelectionStore.getState().clear()
  useUiStore.setState({ leftTab: 'assets', tool: 'select', cropTargetId: null })
})

afterEach(async () => {
  await act(async () => root?.unmount())
})

describe('空画布的起步提示', () => {
  it('只有一个主行动「添加图」，「试用示例」是次级链接不是第二颗按钮', async () => {
    await mount(<CanvasStage />)
    expect(byText(sg('addFigure'))).toHaveLength(1)
    expect(byText(sg('tryTutorial'))).toHaveLength(1)
    // 一屏最多一个填色主动作：次级入口不许也是填色按钮
    // 一屏只有一个「行动」的样子：主行动是按钮，次级只是一条文字链接
    expect(chromedButtons().map((b) => b.textContent?.trim())).toEqual([sg('addFigure')])
  })

  it('「添加图」打开素材库；「试用示例」走教程的统一入口', async () => {
    useUiStore.setState({ leftTab: 'outline' })
    await mount(<CanvasStage />)
    await act(async () => byText(sg('addFigure'))[0].click())
    expect(useUiStore.getState().leftTab).toBe('assets')

    await act(async () => byText(sg('tryTutorial'))[0].click())
    expect(runTutorialEntry).toHaveBeenCalledWith('canvas')
  })

  it('教程项目里不再出现「试用示例」', async () => {
    useProjectStore.setState({
      project: { open: true, id: 'p1', figures_dir: '/figs', tutorial: true },
    })
    await mount(<CanvasStage />)
    expect(byText(sg('addFigure'))).toHaveLength(1)
    expect(byText(sg('tryTutorial'))).toHaveLength(0)
  })

  it('项目里一张图都没有：说明改成「把文件放进项目目录」', async () => {
    useAssetStore.setState({ panels: [], byId: {}, loaded: true })
    await mount(<CanvasStage />)
    expect(document.body.textContent).toContain(sg('emptyHintNoAssets'))
    expect(document.body.textContent).not.toContain(sg('emptyHint'))
  })

  it('确认一张图都没有：同一颗按钮改为选文件，选中的图走导入链路；没确认之前还是「添加图」', async () => {
    setCurrentProjectId('p1')
    const posted: string[] = []
    const realFetch = globalThis.fetch
    globalThis.fetch = (async (url: unknown) => {
      posted.push(String(url))
      return new Response('{}', { status: 500 })
    }) as typeof fetch
    try {
      await mount(<CanvasStage />)
      expect(byText(sg('addFigure'))).toHaveLength(1)
      expect(document.querySelector('[data-empty-file-input]')).toBeNull()

      await act(async () => useAssetStore.setState({ panels: [], byId: {}, loaded: true }))
      const label = t('prep.inputs.chooseFile', { ns: 'workspace' })
      expect(byText(sg('addFigure'))).toHaveLength(0)
      expect(chromedButtons().map((b) => b.textContent?.trim())).toEqual([label])

      const input = document.querySelector<HTMLInputElement>('[data-empty-file-input]')!
      const opened = vi.spyOn(input, 'click').mockImplementation(() => {})
      await act(async () => byText(label)[0].click())
      expect(opened).toHaveBeenCalledTimes(1)
      Object.defineProperty(input, 'files', { value: [new File(['x'], 'fig.png', { type: 'image/png' })] })
      await act(async () => {
        input.dispatchEvent(new Event('change', { bubbles: true }))
      })
      expect(posted.some((u) => u.includes('/api/assets/import?name=fig.png'))).toBe(true)
    } finally {
      globalThis.fetch = realFetch
      setCurrentProjectId(null)
    }
  })

  it('素材清单还没回来时先按「有图」说，不许先吓唬用户', async () => {
    useAssetStore.setState({ panels: [], byId: {}, loaded: false })
    await mount(<CanvasStage />)
    expect(document.body.textContent).toContain(sg('emptyHint'))
    expect(document.body.textContent).not.toContain(sg('emptyHintNoAssets'))
  })

  it('有图时直接摆欢迎状态的图卡，点一下放上画布；没有「添加图」按钮；摆出的数 + 「以及另外 N 张」恒等于标题里的张数', async () => {
    const mk = (id: string, status?: 'editable' | 'layout_only'): PanelInfo => ({
      ...asset(id),
      ...(status
        ? {
            capability: {
              status,
              reason_code: status === 'editable' ? 'registered_source' : 'no_source_candidate',
              script: null,
              candidates: [],
              can_probe: false,
              can_manual_link: false,
            },
          }
        : {}),
    })
    const list = ['a.pdf', 'b.pdf', 'c.pdf', 'd.pdf', 'e.pdf'].map((id, i) => mk(id, i === 1 ? 'layout_only' : 'editable'))
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    await mount(<CanvasStage />)
    // 面板整块落在纸面内：摆几张按纸面大小定（jsdom 里纸面小），放不下的以「以及另外 N 张」说明；不再有最多 4 张的硬上限
    const shownCount = document.querySelectorAll('[data-pick-card]').length
    expect(shownCount).toBeGreaterThanOrEqual(1)
    const more = Number(document.querySelector('[data-welcome-more]')?.getAttribute('data-welcome-more') ?? 0)
    expect(shownCount + more).toBe(5)
    expect(document.querySelector('[data-welcome-title]')!.textContent).toBe(t('stage.welcomeTitle', { ns: 'workspace', count: 5 }))
    expect(byText(sg('addFigure'))).toHaveLength(0)
    // 只有不可改图内的卡打状态标签；悬停在它上面时，下方说明那一行换成「只能整体移动、缩放、裁剪」（卡不加行）
    expect(document.querySelectorAll('[data-card-status]')).toHaveLength(1)
    expect(document.body.textContent).not.toContain(sg('pickLayoutOnly'))
    await act(async () => {
      document.querySelector('[data-pick-card="b.pdf"]')!.dispatchEvent(new MouseEvent('mouseover', { bubbles: true }))
    })
    expect(document.querySelector('[data-empty-pick-note]')!.textContent).toBe(sg('pickLayoutOnly'))
    expect(document.querySelectorAll('[data-pick-el]')).toHaveLength(0)
  })
})

describe('欢迎状态（体验报告 v3.1 第 1 条）', () => {
  const fig = (id: string) => ({ kind: 'figure' as const, panel: { ...asset(id), source_script: id.replace('.pdf', '.py') } })
  const scr = (script: string) => ({ kind: 'script' as const, script })
  const nine = () => [
    ...['a', 'b', 'c'].map((n) => fig(`${n}.pdf`)),
    ...['d', 'e', 'f', 'g', 'h', 'i'].map((n) => scr(`${n}.py`)),
  ]
  const wsw = (key: string, values?: Record<string, unknown>) => t(`stage.${key}`, { ns: 'workspace', ...values })

  let realOpen: unknown
  beforeEach(async () => {
    const { useBatchPrepareStore } = await import('@/store/batchPrepareStore')
    const { useProjectPreparationStore } = await import('@/store/projectPreparationStore')
    useBatchPrepareStore.getState().clear()
    realOpen = useProjectPreparationStore.getState().open
    // 批量队列发起的 open 不真的去建会话（这里只看交给队列的是哪些脚本）
    useProjectPreparationStore.setState({ open: (async () => {}) as never })
  })

  afterEach(async () => {
    const { useBatchPrepareStore } = await import('@/store/batchPrepareStore')
    const { useProjectPreparationStore } = await import('@/store/projectPreparationStore')
    useBatchPrepareStore.getState().clear()
    useProjectPreparationStore.setState({ open: realOpen as never })
    // 「打开」会让工作区进单图编辑：别把这个模式带给后面的用例
    const { useWorkspaceStore } = await import('@/store/workspaceStore')
    useWorkspaceStore.getState().clear()
  })

  it('扫描还没回来 / 还在跑：画布中央先不摆（不先闪「3 张图」再跳成「9 张图」）；回来了才按完整清单摆', async () => {
    const list = ['a', 'b', 'c'].map((n) => ({ ...asset(`${n}.pdf`), source_script: `${n}.py` }))
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    useProjectScanStore.setState({ scan: null, error: null })
    await mount(<CanvasStage />)
    expect(document.querySelector('[data-canvas-empty-hint]')).toBeNull()
    const target = (script: string) => ({ script, role: 'plot', registered: true, session_target: { script } })
    const scanOf = (state: string, n: number) =>
      ({ scan_id: 's', state, targets: ['a', 'b', 'c', 'd', 'e', 'f'].slice(0, n).map((x) => target(`${x}.py`)) }) as never
    await act(async () => useProjectScanStore.setState({ scan: scanOf('running', 3) }))
    expect(document.querySelector('[data-canvas-empty-hint]')).toBeNull()
    await act(async () => useProjectScanStore.setState({ scan: scanOf('complete', 6) }))
    expect(document.querySelector('[data-welcome-title]')!.textContent).toBe(t('stage.welcomeTitle', { ns: 'workspace', count: 6 }))
  })

  it('扫描读不到（失败）：不等，按手头的清单摆；一直没有结论：等够宽限也按手头的摆', async () => {
    vi.useFakeTimers()
    try {
      const list = [asset('a.pdf')]
      useAssetStore.setState({ panels: list, byId: { 'a.pdf': list[0] }, loaded: true })
      useProjectScanStore.setState({ scan: null, error: null })
      await mount(<CanvasStage />)
      expect(document.querySelector('[data-welcome-title]')).toBeNull()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(WELCOME_SCAN_GRACE_MS + 10)
      })
      expect(document.querySelector('[data-welcome-title]')).not.toBeNull()
      await act(async () => root.unmount())
      useProjectScanStore.setState({ scan: null, error: '读不到' })
      await mount(<CanvasStage />)
      expect(document.querySelector('[data-welcome-title]')).not.toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('9 项、纸面只容 6 项：标题 9 张，摆出 6 张 +「以及另外 3 张」，恒等于 9', async () => {
    // 700 宽：3 列；520 高：2 行 = 6 项
    await mount(<EmptyPickCards items={nine()} paperW={700} paperH={520} />)
    const shown = document.querySelectorAll('[data-pick-slot]').length
    expect(shown).toBe(6)
    expect(document.querySelector('[data-welcome-more]')!.textContent).toBe(wsw('welcomeMore', { count: 3 }))
    expect(document.querySelector('[data-welcome-title]')!.textContent).toBe(wsw('welcomeTitle', { count: 9 }))
    expect(shown + Number(document.querySelector('[data-welcome-more]')!.getAttribute('data-welcome-more'))).toBe(9)
  })

  it('纸面放得下时全部列出、没有「以及另外」；待生成的卡写「待生成」，说明带张数', async () => {
    await mount(<EmptyPickCards items={nine()} paperW={700} paperH={900} />)
    expect(document.querySelectorAll('[data-pick-slot]')).toHaveLength(9)
    expect(document.querySelector('[data-welcome-more]')).toBeNull()
    expect(document.querySelectorAll('[data-welcome-pending]')).toHaveLength(6)
    expect(document.querySelector('[data-welcome-pending]')!.textContent).toContain(wsw('pendingFigure'))
    expect(document.querySelector('[data-empty-pick-note]')!.textContent).toBe(wsw('welcomeNote', { count: 6 }))
  })

  it('没有待生成项：不写说明句（按钮自己说明了要做什么，2026-12-17 维护者）', async () => {
    await mount(<EmptyPickCards items={[fig('a.pdf'), fig('b.pdf')]} paperW={700} paperH={900} />)
    expect(document.querySelector('[data-empty-pick-note]')).toBeNull()
  })

  it('≥ 2 项：主按钮「全部添加到画布」+ 次按钮「选择要添加的图…」；已有的图一次加入（一条历史），待生成的进后台队列', async () => {
    const { useBatchPrepareStore } = await import('@/store/batchPrepareStore')
    const list = [asset('a.pdf'), asset('b.pdf')]
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    await mount(<EmptyPickCards items={[...list.map((panel) => ({ kind: 'figure' as const, panel })), scr('c.py')]} paperW={700} paperH={900} />)
    const primary = document.querySelector<HTMLButtonElement>('[data-welcome-primary]')!
    expect(primary.dataset.welcomePrimary).toBe('add-all')
    expect(primary.textContent).toBe(wsw('welcomeAddAll'))
    expect(document.querySelector('[data-welcome-choose]')!.textContent).toBe(wsw('welcomeChoose'))
    const before = useDocumentStore.getState().past.length
    await act(async () => primary.click())
    expect(useDocumentStore.getState().doc.objects.filter((o) => o.type === 'panel')).toHaveLength(2)
    expect(useDocumentStore.getState().past.length).toBe(before + 1)
    expect(useBatchPrepareStore.getState().run?.items.map((i) => i.script)).toEqual(['c.py'])
    useBatchPrepareStore.getState().clear()
  })

  it('选择框：全是待生成项时，标题下一句统一说明、行里不再逐行重复；已有图与待生成混排才在行内标出区别（n2）', async () => {
    await mount(<EmptyPickCards items={[scr('a.py'), scr('b.py')]} paperW={700} paperH={900} />)
    await act(async () => document.querySelector<HTMLButtonElement>('[data-welcome-choose]')!.click())
    expect(document.body.textContent).toContain(wsw('welcomePendingNote'))
    expect(document.querySelector('[data-welcome-pick-list]')!.textContent).not.toContain(wsw('pendingFigure'))
    await act(async () => document.querySelector<HTMLButtonElement>('[aria-label="关闭"], [data-dialog-close]')?.click())
  })

  it('选择框：已有图与待生成混排：不放统一说明，待生成的行里标出「添加后自动生成」（n2）', async () => {
    const list = [asset('a.pdf')]
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    await mount(<EmptyPickCards items={[...list.map((panel) => ({ kind: 'figure' as const, panel })), scr('c.py')]} paperW={700} paperH={900} />)
    await act(async () => document.querySelector<HTMLButtonElement>('[data-welcome-choose]')!.click())
    expect(document.body.textContent).not.toContain(wsw('welcomePendingNote'))
    expect(document.querySelector('[data-welcome-pick-row="script:c.py"]')!.textContent).toContain(wsw('pendingFigure'))
  })

  it('「选择要添加的图…」：勾选后「添加所选图」，只加勾选的', async () => {
    const list = [asset('a.pdf'), asset('b.pdf'), asset('c.pdf')]
    useAssetStore.setState({ panels: list, byId: Object.fromEntries(list.map((p) => [p.id, p])), loaded: true })
    await mount(<EmptyPickCards items={list.map((panel) => ({ kind: 'figure' as const, panel }))} paperW={700} paperH={900} />)
    await act(async () => document.querySelector<HTMLButtonElement>('[data-welcome-choose]')!.click())
    const add = () => document.querySelector<HTMLButtonElement>('[data-welcome-add-chosen]')!
    expect(add().disabled).toBe(true)
    await act(async () => document.querySelector<HTMLInputElement>('[data-welcome-pick-row="figure:b.pdf"] input')!.click())
    expect(add().disabled).toBe(false)
    await act(async () => add().click())
    expect(useDocumentStore.getState().doc.objects.filter((o) => o.type === 'panel').map((o) => (o.type === 'panel' ? o.fileId : ''))).toEqual(['b.pdf'])
    const { useBatchPrepareStore } = await import('@/store/batchPrepareStore')
    useBatchPrepareStore.getState().clear()
  })

  it('只有 1 张图：主按钮是「打开」，点它进入单图编辑，不出现「选择要添加的图…」', async () => {
    const a = asset('a.pdf')
    useAssetStore.setState({ panels: [a], byId: { [a.id]: a }, loaded: true })
    await mount(<EmptyPickCards items={[{ kind: 'figure', panel: a }]} paperW={700} paperH={900} />)
    const primary = document.querySelector<HTMLButtonElement>('[data-welcome-primary]')!
    expect(primary.dataset.welcomePrimary).toBe('open')
    expect(primary.textContent).toBe(wsw('welcomeOpen'))
    expect(document.querySelector('[data-welcome-choose]')).toBeNull()
    // 单图：没有待生成项时不写说明句
    expect(document.querySelector('[data-empty-pick-note]')).toBeNull()
    await act(async () => primary.click())
    const { useWorkspaceStore } = await import('@/store/workspaceStore')
    expect(useWorkspaceStore.getState().mode).toBe('fast_edit')
  })

  it('只有 1 个待生成的脚本：「打开」走「打开并运行」，不先放进画布', async () => {
    const { useProjectPreparationStore } = await import('@/store/projectPreparationStore')
    const open = vi.fn(async () => {})
    useProjectPreparationStore.setState({ open: open as never })
    await mount(<EmptyPickCards items={[scr('only.py')]} paperW={700} paperH={900} />)
    await act(async () => document.querySelector<HTMLButtonElement>('[data-welcome-primary]')!.click())
    expect(open).toHaveBeenCalledWith({ script: 'only.py', reuse_last_success: true }, { run: true })
    expect(useDocumentStore.getState().doc.objects).toHaveLength(0)
  })
})

describe('选图卡的版面', () => {
  it('纸面够宽 4 张一排，窄了两列再一列；纸面矮就只摆放得下的行', () => {
    expect(pickColumns(700, 4)).toBe(4)
    expect(pickColumns(480, 4)).toBe(2)
    expect(pickColumns(860, 3)).toBe(3)
    expect(pickColumns(400, 3)).toBe(2)
    expect(pickColumns(200, 4)).toBe(1)
    expect(pickRows(317)).toBe(1)
    // 窄窗口缩到一行都放不下：不摆卡片，只留标题与按钮
    expect(pickRows(190)).toBe(0)
    expect(pickRows(600)).toBe(2)
  })

  it('每张卡的包装宽度就是版面计算用的卡宽，长文件名不把卡撑开', async () => {
    const long = `${'a-very-long-figure-file-name-'.repeat(4)}.pdf`
    const list = [asset(long), asset('b.pdf')]
    await mount(<EmptyPickCards items={list.map((panel) => ({ kind: 'figure' as const, panel }))} paperW={700} paperH={600} />)
    const slots = [...document.querySelectorAll<HTMLElement>('[data-pick-slot]')]
    expect(slots).toHaveLength(2)
    for (const el of slots) expect(el.style.width).toBe(`${CARD_W}px`)
  })
})

describe('空画布提示坐在什么底上（宪法第二十八节）', () => {
  const hintBox = () => document.querySelector<HTMLElement>('[data-canvas-empty-hint] > div')!

  it('默认白纸：字直接落在纸上，用纸上的墨（data-on-paper），不垫底', async () => {
    await mount(<CanvasStage />)
    expect(hintBox().hasAttribute('data-on-paper')).toBe(true)
    expect(hintBox().className).not.toContain('bg-surface')
  })

  it('项目里有图（选图卡态）：默认白纸上同样走 data-on-paper 且不垫深色/面板外框（暗色下白纸正中不压黑块）', async () => {
    useAssetStore.setState({ panels: [asset('a.pdf'), asset('b.pdf')], byId: {}, loaded: true })
    await mount(<CanvasStage />)
    expect(document.querySelector('[data-empty-pick]')).not.toBeNull()
    expect(hintBox().hasAttribute('data-on-paper')).toBe(true)
    expect(hintBox().className).not.toContain('bg-surface')
  })

  it('拿着钢笔等画图工具：选图卡不接点击，点空画布就是画（e2e vector-pen 在变大的选图卡上第一下放了一张图）', async () => {
    useAssetStore.setState({ panels: [asset('a.pdf'), asset('b.pdf')], byId: {}, loaded: true })
    await mount(<CanvasStage />)
    expect(hintBox().className).toContain('pointer-events-auto')
    act(() => useUiStore.setState({ tool: 'pen' }))
    expect(hintBox().className).toContain('pointer-events-none')
    expect(hintBox().className).not.toContain('pointer-events-auto')
  })

  it('用户把页面背景设成深色：纸上的墨压不住，退回主题面板底 + 界面墨', async () => {
    act(() => useDocumentStore.setState((st) => ({ doc: { ...st.doc, page: { ...st.doc.page, bg: '#1f2430' } } })))
    await mount(<CanvasStage />)
    expect(hintBox().hasAttribute('data-on-paper')).toBe(false)
    expect(hintBox().className).toContain('bg-surface')
  })
})

describe('侧栏的空态', () => {
  it('图层树只留轻量占位：起步的那颗按钮只在画布中央出现一次', async () => {
    await mount(<LayerTree />)
    expect(document.body.textContent).toContain(t('layerTree.emptyTitle', { ns: 'workspace' }))
    expect(document.querySelectorAll('button')).toHaveLength(0)
  })
})

/**
 * 上次的排版没能恢复（ADR 0120 修订 2026-11-10）：这份空白是不许写的占位——画布正中摆的是恢复的出口
 * （一句话 + 一个主按钮），不是「添加图」/ 选图卡（点了也放不进去）。主语：`data-canvas-restore-issue` 那一块。
 */
describe('恢复没成时的空画布', () => {
  const needsUser = (kind: RestoreIssue['kind']) =>
    act(async () =>
      useDocumentStore.setState({
        restoreGate: { state: 'needs_user', gen: 7, pj: 'p1', docId: null, reason: 'failed' },
        restoreIssue: { pj: 'p1', gen: 7, kind, ref: { id: 'd_x', name: 'Fig X' }, alternatives: [] },
      }),
    )
  afterEach(() =>
    useDocumentStore.setState({
      restoreGate: { state: 'ready', gen: 8, pj: 'p1', docId: 'd_empty_start', reason: 'explicit' },
      restoreIssue: null,
    }),
  )

  it('画布正中是恢复卡（一个主按钮），不摆「添加图」与选图卡', async () => {
    useAssetStore.setState({ panels: [asset('a.pdf')], byId: {}, loaded: true })
    await mount(<CanvasStage />)
    expect(document.querySelector('[data-canvas-empty-hint]')).not.toBeNull()
    await needsUser('missing')
    const card = document.querySelector<HTMLElement>('[data-canvas-restore-issue]')
    expect(card).not.toBeNull()
    expect(document.querySelector('[data-canvas-empty-hint]')).toBeNull()
    const actions = [...card!.querySelectorAll<HTMLElement>('[data-restore-action]')]
    expect(actions.map((a) => a.dataset.restoreAction)).toEqual(['continue-new'])
    expect(actions[0].dataset.variant).toBe('primary')
    expect(card!.dataset.restoreHeld).toBeUndefined()
  })

  it('选着画图工具点卡片、选区里留着东西：卡片都还在（Codex #1839）', async () => {
    await mount(<CanvasStage />)
    await needsUser('missing')
    await act(async () => useUiStore.getState().setTool('rect'))
    const btn = document.querySelector<HTMLElement>('[data-canvas-restore-issue] [data-restore-action]')!
    await act(async () => {
      btn.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true, button: 0, clientX: 10, clientY: 10 }))
      btn.dispatchEvent(new MouseEvent('pointerup', { bubbles: true, button: 0, clientX: 10, clientY: 10 }))
    })
    expect(useSelectionStore.getState().ids).toEqual([])
    await act(async () => useSelectionStore.getState().set(['ghost']))
    expect(document.querySelector('[data-canvas-restore-issue] [data-restore-action]')).not.toBeNull()
    await act(async () => useUiStore.getState().setTool('select'))
  })

  it('暂时读不到且有动作在等：「继续新建」从 ⋯ 里拿出来摆在「重试」旁边；没有动作在等时仍折着', async () => {
    const issue: RestoreIssue = { pj: 'p1', gen: 7, kind: 'unavailable', ref: { id: 'd_x', name: 'Fig X' }, alternatives: [] }
    const shown = () =>
      [...document.querySelectorAll<HTMLElement>('[data-restore-action]')].map((a) => a.dataset.restoreAction)
    await mount(<RestoreIssueBody issue={issue} close={() => {}} />)
    expect(shown()).toEqual(['retry'])
    await act(async () => root.unmount())
    await mount(<RestoreIssueBody issue={issue} close={() => {}} held />)
    expect(shown()).toEqual(['retry', 'continue-new'])
    expect(document.querySelector('[data-restore-action="retry"]')!.getAttribute('data-variant')).toBe('primary')
    expect(document.querySelector('[data-restore-action="continue-new"]')!.getAttribute('data-variant')).not.toBe('primary')
  })
})
