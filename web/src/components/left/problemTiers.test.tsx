/**
 * 问题面板的分级呈现（检查面板第 1 期，附录 C）：
 * 「需要处理」（error）/「建议」（warn + suggestion，默认收起、开合跨会话记住）/「无法自动检查」；
 * 「检查依据」一行；组外小标题的「全部修复」；覆盖式 / 停靠式抽屉的卡片外观；没有等级筛选芯片。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import vectors from '../../../../tests/golden/journal_vectors.json'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { literal } from '@/i18n'
import { loadCatalog } from '@/lib/journals'
import { applyV2 } from '@/lib/journalV2'
import { selectJournal } from '@/store/actions'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore } from '@/store/documentStore'
import { useInspectorPrefs } from '@/store/inspectorPrefs'
import { useJournalCatalogStore } from '@/store/journalCatalogStore'
import { useUiStore } from '@/store/uiStore'
import { useSelectionStore } from '@/store/selectionStore'
import { runValidation, useValidationStore } from '@/store/validationStore'
import { seedExactRender } from '@/test/renderFixtures'
import { emptyProject, type PanelObject } from '@/types/document'
import { strictProject } from '@/test/strictProject'
import { openProblems } from '@/lib/issueFocus'
import { LeftPanel } from './LeftPanel'
import { ProblemPanel } from './ProblemPanel'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
Element.prototype.hasPointerCapture ??= () => false

vi.mock('@/lib/journalUi', async (importOriginal) => ({ ...(await importOriginal<typeof import('@/lib/journalUi')>()), journalCatalogUi: () => true }))
vi.mock('@/lib/api', async (importOriginal) => ({ ...(await importOriginal<typeof import('@/lib/api')>()), engineRender: () => new Promise(() => {}) }))

const panel: PanelObject = { id: 'p1', type: 'panel', fileId: 'Fig1.pdf', fileKind: 'pdf', nativeW: 80, nativeH: 60, overrides: [], x: 0, y: 0, w: 80, h: 60, script: 'fig1.py' }
const manifest = {
  stem: 'Fig1',
  size_mm: [80, 60],
  elements: [
    { gid: 'axes_0.xticks', role: 'ticks', label: 'X 刻度文字', bbox: [0.1, 0.9, 0.8, 0.05], draggable: false, editable: [{ prop: 'fontsize', type: 'number', value: 4 }] },
  ],
}

let container: HTMLDivElement
let root: Root
const q = <T extends Element = HTMLElement>(sel: string) => container.querySelector<T>(sel)
const click = async (el: Element | null) => {
  expect(el).not.toBeNull()
  await act(async () => {
    ;(el as HTMLElement).dispatchEvent(new MouseEvent('click', { bubbles: true }))
  })
}
const mount = async (node: React.ReactNode) => {
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  await act(async () => {
    root.render(<TooltipProvider>{node}</TooltipProvider>)
  })
}
const doc = () => useDocumentStore.getState()
const tiers = () => [...container.querySelectorAll<HTMLElement>('[data-problem-tier]')].map((e) => e.dataset.problemTier)
const suggestRow = () => q('li[data-problem-tier="suggest"]')!

beforeEach(async () => {
  localStorage.clear()
  // 点一行会定位选中画布上的对象（TechPopover 的 trigger 就是行主按钮）：选区不许漏进下一条用例
  useSelectionStore.getState().set([])
  useInspectorPrefs.setState({ foldOpen: {} })
  useJournalCatalogStore.setState({ catalog: loadCatalog(vectors.catalog) })
  useUiStore.setState({ problemFilter: null, problemScope: null, problemView: 'figure', problemDrill: null, problemCursor: null, problemContext: null, elementPanelId: null, leftTab: 'problems', leftOpen: true, layout: 'wide' })
  await doc().switchDocument(strictProject(), 'd_tiers')
  doc().commit(literal('准备'), (d) => {
    d.page = { w: 80, h: 60 }
    d.objects = [{ ...panel }]
  })
  useAssetStore.setState({ byId: { 'Fig1.pdf': { id: 'Fig1.pdf', mtime: 1 } } } as never)
  seedExactRender(panel, manifest as never)
  runValidation()
})
afterEach(async () => {
  await act(async () => root.unmount())
  container.remove()
  document.body.innerHTML = ''
  useJournalCatalogStore.setState({ catalog: loadCatalog() })
})

const issueTiers = () => useValidationStore.getState().issues.map((i) => i.severity)

describe('单条问题的条目行与导出对话框的芯片入口', () => {
  it('单条问题的「技术详情」点得开：点这一行弹层出现，行尾操作在开着期间保持可见；行尾没有 ⓘ', async () => {
    await mount(<ProblemPanel />)
    const item = q('li[data-problem-card="item"][data-problem-card-count="1"]')!
    expect(item).not.toBeNull()
    expect(document.querySelector('[data-issue-tech]')).toBeNull()
    expect(item.querySelector('[data-issue-tech-toggle]')).toBeNull()
    const row = item.querySelector<HTMLElement>('[data-issue-row]')!
    expect(row.getAttribute('aria-expanded')).toBe('false')
    await click(row)
    expect(document.querySelector('[data-issue-tech]')).not.toBeNull()
    expect(row.getAttribute('aria-expanded')).toBe('true')
    expect(item.querySelector('[data-problem-trail]')!.className).toContain('opacity-100')
  })

  it('从警告芯片打开面板：不留看不见的等级筛选，阻断项仍然可见，「建议」一段展开', async () => {
    await mount(<ProblemPanel />)
    expect(q('li[data-problem-card="item"]')).not.toBeNull()
    await act(async () => openProblems({ severities: ['warn'] }))
    expect(useUiStore.getState().problemFilter).toBeNull()
    expect(q('li[data-problem-tier="needs"] li[data-problem-card="item"]')).not.toBeNull()
    expect(useInspectorPrefs.getState().foldOpen['problems:suggest']).toBe(true)
  })
})

describe('分级呈现', () => {
  it('严格检查下 4 pt 是 error：只有「需要处理」，没有建议行；小标题带红点与项数，「全部修复」在右侧', async () => {
    await mount(<ProblemPanel />)
    expect(issueTiers()).toEqual(['error'])
    expect(tiers()).toEqual(['needs'])
    const head = q('[data-problem-tier-head="needs"]')!
    expect(head.textContent).toContain('需要处理')
    expect(head.querySelector('h3')!.getAttribute('aria-label')).toBe('需要处理，1 项')
    expect(head.querySelector('.bg-danger')).not.toBeNull()
    // 「全部修复」在小标题行里：可见字不带数，数在可达名里
    expect(head.querySelector('[data-problem-autofix]')?.textContent).toBe('全部修复')
    expect(head.querySelector('[data-problem-autofix]')?.getAttribute('aria-label')).toBe('全部修复 1')
    expect(q('[data-problem-footnote]')).toBeNull()
    expect(q('[data-problem-summary]')).toBeNull()
    expect(q('[data-problem-severity]')).toBeNull()
  })

  it('选了期刊、同一处变成建议：「需要处理」没有项时说一句，建议是收起的一行摘要，「不影响导出」在它的悬停提示里', async () => {
    selectJournal('fx-zeta')
    await act(async () => runValidation())
    await mount(<ProblemPanel />)
    expect(issueTiers()).toEqual(['suggestion'])
    expect(q('[data-problem-needs-none]')?.textContent).toBe('未发现需要处理的问题')
    // 与下面的摘要行同一张卡，不另起一张
    expect(q('[data-problem-needs-none]')!.closest('[data-card]')).toBe(suggestRow().closest('[data-card]'))
    // 只有建议时不画线稿
    expect(q('[data-problem-evidence]')).toBeNull()
    expect(q('[data-problem-tier="needs"]')).toBeNull()
    const row = suggestRow()
    const btn = row.querySelector<HTMLButtonElement>(':scope > button')!
    expect(btn.getAttribute('aria-expanded')).toBe('false')
    expect(btn.getAttribute('aria-label')).toBe('建议，1 项')
    expect(row.querySelector('[data-issue-row]')).toBeNull()
    // 不再在卡片下面单占一行（2026-12-17 维护者），收进摘要行的 title
    expect(q('[data-problem-footnote]')).toBeNull()
    expect(btn.title).toBe('建议与无法自动检查的项目不影响导出。')
  })

  it('「建议」的开合记进 inspectorPrefs 并跨会话保留；展开后列规则组与行，再点收起', async () => {
    selectJournal('fx-zeta')
    await act(async () => runValidation())
    await mount(<ProblemPanel />)
    await click(suggestRow().querySelector(':scope > button'))
    expect(suggestRow().querySelector(':scope > button')!.getAttribute('aria-expanded')).toBe('true')
    expect(suggestRow().querySelectorAll('[data-issue-row]').length).toBe(1)
    expect(useInspectorPrefs.getState().foldOpen['problems:suggest']).toBe(true)
    expect(JSON.parse(localStorage.getItem('tavotto.inspector')!).problemFolds).toEqual({ 'problems:suggest': true })
    await click(suggestRow().querySelector(':scope > button'))
    expect(suggestRow().querySelector('[data-issue-row]')).toBeNull()
    expect(JSON.parse(localStorage.getItem('tavotto.inspector')!).problemFolds).toEqual({ 'problems:suggest': false })
  })

  it('建议行的点按只开合这一段（记进偏好），不点名任何一条；F8 走进来时才由它撑开', async () => {
    selectJournal('fx-zeta')
    await act(async () => runValidation())
    await mount(<ProblemPanel />)
    const head = () => suggestRow().querySelector<HTMLElement>(':scope > button')!
    const was = head().getAttribute('aria-expanded')
    await click(head())
    expect(head().getAttribute('aria-expanded')).not.toBe(was)
    expect(useUiStore.getState().problemDrill).toBeNull()
  })

  it('范围胶囊的数字只计「需要处理」', async () => {
    selectJournal('fx-zeta')
    await act(async () => runValidation())
    await mount(<ProblemPanel />)
    // 只有一条建议、没有需要处理的：胶囊上的数是 0（不挂数字），可达名说 0 项
    expect(q('[data-problem-scope-trigger]')?.getAttribute('aria-label')).toContain('0 项')
    expect(q('[data-problem-scope-trigger]')?.textContent).not.toMatch(/\d/)
  })

})

/** 第二张图：字号合规，不报任何问题 */
const cleanPanel: PanelObject = { ...panel, id: 'p2', fileId: 'Fig2.pdf', script: 'fig2.py', x: 0, y: 70 }
const cleanManifest = {
  ...manifest,
  stem: 'Fig2',
  elements: [{ ...manifest.elements[0], editable: [{ prop: 'fontsize', type: 'number', value: 8 }] }],
}
const addCleanPanel = async (tall = true) => {
  doc().commit(literal('加一张干净的图'), (d) => {
    if (tall) d.page = { w: 80, h: 140 }
    d.objects = [...d.objects, tall ? { ...cleanPanel } : { ...cleanPanel, y: 0 }]
  })
  useAssetStore.setState({ byId: { 'Fig1.pdf': { id: 'Fig1.pdf', mtime: 1 }, 'Fig2.pdf': { id: 'Fig2.pdf', mtime: 1 } } } as never)
  seedExactRender(cleanPanel, cleanManifest as never)
  await act(async () => runValidation())
}
const passedRow = () => q('li[data-problem-tier="passed"]')

describe('已通过（检查面板第 2 期）', () => {
  it('每张图都有问题：没有「已通过」一行', async () => {
    await mount(<ProblemPanel />)
    expect(passedRow()).toBeNull()
  })

  it('有一张图各档都没问题：与建议、无法自动检查并成一组摘要，默认收起，数字是图数', async () => {
    await addCleanPanel()
    await mount(<ProblemPanel />)
    expect(useValidationStore.getState().issues.filter((i) => i.objectRef.objectId === 'p2').map((i) => i.ruleCode)).toEqual([])
    const row = passedRow()!
    expect(row.dataset.problemCardCount).toBe('1')
    const btn = row.querySelector<HTMLButtonElement>(':scope > button')!
    expect(btn.getAttribute('aria-expanded')).toBe('false')
    expect(btn.getAttribute('aria-label')).toBe('已通过，1 项')
    expect(row.querySelector('[data-problem-passed-item]')).toBeNull()
  })

  it('点按就地展开：列出通过的那张图（只读、没有按钮），再点收起；不点名任何问题', async () => {
    await addCleanPanel()
    await mount(<ProblemPanel />)
    await click(passedRow()!.querySelector(':scope > button'))
    const items = [...passedRow()!.querySelectorAll('[data-problem-passed-item]')]
    expect(items.map((e) => (e as HTMLElement).dataset.problemPassedItem)).toEqual(['p2'])
    expect(items[0].textContent).toContain('Fig2.pdf')
    expect(items[0].querySelector('button')).toBeNull()
    expect(useUiStore.getState().problemDrill).toBeNull()
    await click(passedRow()!.querySelector(':scope > button'))
    expect(passedRow()!.querySelector('[data-problem-passed-item]')).toBeNull()
  })

  it('只有建议、没有问题的那张图不算已通过', async () => {
    selectJournal('fx-zeta')
    await act(async () => runValidation())
    await mount(<ProblemPanel />)
    expect(issueTiers()).toEqual(['suggestion'])
    expect(passedRow()).toBeNull()
  })

  it('范围：当前图只数这一张；检查还没出结果 / 失败的一轮不给「已通过」', async () => {
    await addCleanPanel()
    useUiStore.setState({ problemScope: 'figure', elementPanelId: 'p1' })
    await mount(<ProblemPanel />)
    expect(passedRow()).toBeNull()
    await act(async () => useUiStore.setState({ elementPanelId: 'p2' }))
    expect(passedRow()?.dataset.problemCardCount).toBe('1')
    await act(async () => useValidationStore.setState({ failed: true }))
    expect(passedRow()).toBeNull()
  })

  it('全部通过：空状态下方保留「已通过」一行', async () => {
    doc().commit(literal('去掉有问题的图'), (d) => {
      d.objects = []
    })
    await addCleanPanel(false)
    await mount(<ProblemPanel />)
    expect(useValidationStore.getState().issues).toEqual([])
    expect(q('[data-problem-evidence]')).not.toBeNull()
    expect(passedRow()?.dataset.problemCardCount).toBe('1')
    // 全部通过时没有建议 / 无法自动检查，脚注（说的是那两档）不出
    expect(q('[data-problem-footnote]')).toBeNull()
  })

  it('只看着一张图时，建议行第二行不重复写图名；几张图都有建议时照写', async () => {
    selectJournal('fx-zeta')
    await act(async () => runValidation())
    await mount(<ProblemPanel />)
    await click(suggestRow().querySelector(':scope > button'))
    const metas = () => [...suggestRow().querySelectorAll('[data-problem-item-meta]')].map((e) => e.textContent ?? '')
    expect(metas().length).toBe(1)
    expect(metas()[0]).not.toBe('')
    expect(metas()[0]).not.toContain('Fig1')
    await act(async () => {
      const one = useDocumentStore.getState().doc.objects.find((o) => o.type === 'panel') as PanelObject
      useDocumentStore.getState().commit(literal('再放一张'), (d) => {
        d.objects.push({ ...one, id: 'p9', x: one.x + 1 })
      })
      useUiStore.getState().setProblemScope('document')
      runValidation()
    })
    const onFigures = [...suggestRow().querySelectorAll('[data-problem-card-objects="p1"], [data-problem-card-objects="p9"]')]
    expect(onFigures.length).toBeGreaterThan(1)
    expect(onFigures.every((li) => li.querySelector('[data-problem-item-meta]')?.textContent?.includes('Fig1'))).toBe(true)
  })
})

describe('检查依据', () => {
  it('没绑过规范的项目：检查依据写「通用可读性」（resolveCheckSpec 的回退，不是样式默认）', async () => {
    await doc().switchDocument(emptyProject(), 'd_tiers_unbound')
    await mount(<ProblemPanel />)
    expect(q<HTMLButtonElement>('[data-issues-journal-picker]')!.textContent).toContain('通用可读性')
  })

  it('一行：标签 + 此刻实际生效的规范名；选刊后换成刊名、说明进悬停提示；点按打开期刊选择器', async () => {
    await mount(<ProblemPanel />)
    const trigger = q<HTMLButtonElement>('[data-issues-journal-picker]')!
    expect(trigger.textContent).toContain('检查依据')
    expect(trigger.textContent).toContain('严格检查')
    expect(q('[data-problem-basis-hint]')).toBeNull()
    expect(trigger.title).toBe('')
    await click(trigger)
    await click(document.body.querySelector('[data-journal-option="fx-zeta"]'))
    expect(trigger.textContent).toContain('Fixture Zeta')
    // 不再在卡片下面单占一行（2026-12-17 维护者），收进行的 title
    expect(q('[data-problem-basis-hint]')).toBeNull()
    expect(trigger.title).toBe('按《Fixture Zeta》投稿要求检查，每项均注明要求出处。')
    expect(trigger.getAttribute('aria-label')).toBe('检查依据：Fixture Zeta')
  })
})

describe('抽屉外观与记号', () => {
  /** 问题面板里的第一张结果卡 */
  const resultCard = () => q('[data-left-drawer] [data-problem-tier] [data-card]') ?? q('[data-left-drawer] [data-problem-tier]')!.closest<HTMLElement>('[data-card]')!

  it('停靠式抽屉的分组卡片是 raised，覆盖式是 subtle（读 LeftPanel 给的模式，不比较颜色）', async () => {
    await mount(<LeftPanel />)
    expect(q('[data-left-drawer]')!.dataset.drawerMode).toBe('docked')
    // 检查依据是「按什么查」，不装卡；没有需要处理的问题时，那一句是结果卡的第一行
    expect(q('[data-problem-basis] [data-card]')).toBeNull()
    expect(resultCard().dataset.card).toBe('raised')
    await act(async () => root.unmount())
    container.remove()
    await mount(<LeftPanel overlay />)
    expect(q('[data-left-drawer]')!.dataset.drawerMode).toBe('overlay')
    expect(resultCard().dataset.card).toBe('subtle')
  })

  it('摘要行与依据行的图标进 IconSlot（槽高 = 行高，不靠 margin 凑对齐）', async () => {
    selectJournal('fx-zeta')
    await act(async () => runValidation())
    await mount(<ProblemPanel />)
    for (const btn of [q('[data-issues-journal-picker]')!, suggestRow().querySelector('button')!]) {
      expect(btn.querySelector('[data-icon-slot]')).not.toBeNull()
      expect(btn.className).toContain('items-center')
      expect(btn.className).toContain('h-9')
      expect(btn.querySelector('svg')!.getAttribute('class') ?? '').not.toMatch(/\bmt-/)
    }
  })

  it('等级筛选（别的入口写的 problemFilter）仍生效：筛掉全部时说「当前筛选下没有问题」并能清', async () => {
    useUiStore.setState({ problemFilter: ['suggestion'] })
    await mount(<ProblemPanel />)
    expect(container.textContent).toContain('当前筛选下没有问题')
    await click([...container.querySelectorAll('button')].find((b) => b.textContent === '显示全部') ?? null)
    expect(useUiStore.getState().problemFilter).toBeNull()
  })

  it('子图编号那一行只写一次编号：「(a) → (A)」', async () => {
    selectJournal('fx-zeta')
    const bound = applyV2(doc().doc.profile!, {
      catalog_rev: 2,
      rules: { panel_label_case: { value: 'upper', src: 'v2:s1:journal', quote: 'q', qualifier: 'exact', strength: 'required', stage: 'any' } },
      sources: { 'v2:s1:journal': { url: 'https://example.invalid/g', kind: 'html', retrieved: '2026-12-25', coverage: 'journal_specific' } },
      confirm: [],
    } as never)
    await act(async () => {
      doc().commit(literal('按期刊写法'), (d) => {
        d.objects = [{ ...panel }, { id: 't1', type: 'text', text: '(a)', bold: true, x: 5, y: 5, w: 10, h: 5, fontSizePt: 10, color: '#000000', align: 'left' } as never]
        d.profile = bound
      })
      useUiStore.getState().setProblemScope('document')
      runValidation()
    })
    await mount(<ProblemPanel />)
    await click(suggestRow().querySelector(':scope > button'))
    expect(q('[data-issue-rule="panel-label-style"] [data-problem-item-meta]')?.textContent).toBe('(a) → (A)')
    // 编号不算又一张图：别的建议行不因此多写图名
    const others = [...suggestRow().querySelectorAll('[data-problem-card-objects="p1"] [data-problem-item-meta]')]
    expect(others.length).toBeGreaterThan(0)
    expect(others.some((e) => e.textContent?.includes('Fig1'))).toBe(false)
  })
})
