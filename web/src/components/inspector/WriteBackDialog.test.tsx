/**
 * 写回对话框的阻断分支与成功回执。
 *
 * 写回是本工具唯一会覆盖用户磁盘原件的动作，后端把它做成了
 * prepare → verify → commit 的事务：素材被外部改过、脚本在会话背后改过、
 * 热态与干净重放对不上，三种都以 409 + 专属 code 阻断（原文件零改动）。
 *
 * 这三条**都不是「再点一次就好」的错误**。文案要么说清该去做什么（刷新素材 /
 * 重新渲染），要么说清这是引擎级问题、该报告给开发者——否则用户面对一句
 * 「更新失败：HTTP 409」只会反复点确认，而每一次都注定失败。
 */
import { act, Profiler } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/store/actions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/store/actions')>()),
  rebuildPanel: vi.fn(async () => 'rebuilt'),
}))

import { WriteBackDialog } from '@/components/inspector/UpdateSourceButton'
import { TopBar } from '@/components/TopBar'
import { rebuildPanel } from '@/store/actions'
import { useDiagSendStore } from '@/store/diagSendStore'
import { formatMessage, i18n } from '@/i18n'
import { writeBackMultipageOwner } from '@/lib/writeBackMultipageNotice'
import { useUiStore } from '@/store/uiStore'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useAssetStore } from '@/store/assetStore'
import { heldEntryCount, takeWindowEntries } from '@/store/documentRestore'
import { setWindowHold, useDocumentStore } from '@/store/documentStore'
import { useProjectStore } from '@/store/projectStore'
import { emptyProject, type PanelObject, type TextObject } from '@/types/document'
import { currentTimelineCtx } from '@/lib/timelineContext'
import { setMomentSink, type MomentSnapshot } from '@/lib/timelineCheckpoint'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const panel: PanelObject = {
  id: 'p1',
  type: 'panel',
  fileId: 'Fig1.pdf',
  fileKind: 'pdf',
  nativeW: 80,
  nativeH: 60,
  overrides: [{ gid: 'axes_0.title', prop: 'text', value: '改过的标题' }],
  x: 0,
  y: 0,
  w: 80,
  h: 60,
}

const OK_BODY = {
  updated: ['Fig1.pdf', 'Fig1.png'],
  backup_dir: '/data/original_backups/0818_101010',
  warnings: [],
  baked: true,
  patch_hash: 'sha256:abc',
  source_sha1: { 'Fig1.pdf': 'aa', 'Fig1.png': 'bb' },
  manifest_hash: 'sha256:def',
  verification: { replay: 'ok', elements: 17 },
}

/** 写回端点回这个响应；其余端点（重拉素材列表）一律给空成功。 */
function stubFetch(status: number, body: unknown) {
  const calls: string[] = []
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    const url = String(input)
    calls.push(url)
    if (url.includes('/api/engine/update_source')) {
      return new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      })
    }
    return new Response(JSON.stringify({ figures_dir: '/figs', panels: [] }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }) as typeof fetch
  return calls
}

let container: HTMLDivElement
let root: Root

beforeEach(async () => {
  localStorage.clear()
  // 有用例会切到 en-US；不还原的话下一条断言中文的用例会莫名其妙地红
  if (i18n.language !== 'zh-CN') await i18n.changeLanguage('zh-CN')
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_writeback')
  useAssetStore.setState({ byId: { 'Fig1.pdf': { mtime: 1755000000 } } } as never)
  // 备份目录是**每项目**设置：上一条用例塞进去的绝对路径不能漏给下一条
  useProjectStore.setState({ project: null } as never)
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  setWindowHold(null)
  act(() => root.unmount())
  container.remove()
  vi.restoreAllMocks()
})

const scripted: PanelObject = { ...panel, id: 'p2', script: 'figs/fig1.py' }

it('拖动不刷新已收起的写回入口，菜单与确认框各自打开时跟随当前修改', async () => {
  useDocumentStore.getState().silent((d) => { d.objects.push(panel) })
  const rendered = vi.fn()
  await act(async () => {
    root.render(
      <TooltipProvider>
        <Profiler id="topbar" onRender={rendered}><TopBar /></Profiler>
      </TooltipProvider>,
    )
  })
  const setEdited = (edited: boolean) => act(() => useDocumentStore.getState().silent((d) => {
    const p = d.objects[0]
    if (p.type !== 'panel') throw new Error('missing test panel')
    p.overrides = edited ? [...panel.overrides] : []
  }))
  const menu = () => document.querySelector<HTMLElement>('[data-write-back-entry="menu"]')
  const confirm = () => document.querySelector<HTMLButtonElement>('[data-write-back="confirm"]')
  expect(rendered).toHaveBeenCalled()
  expect(menu()).toBeNull()
  rendered.mockClear()
  act(() => useDocumentStore.getState().silent((d) => { d.objects[0].x += 1 }))
  expect(rendered).not.toHaveBeenCalled()

  setEdited(false)
  const trigger = container.querySelector<HTMLElement>('[data-more-menu]')!
  await act(async () => {
    trigger.dispatchEvent(new PointerEvent('pointerdown', { bubbles: true, button: 0 }))
    trigger.click()
  })
  expect(menu()?.hasAttribute('data-disabled')).toBe(true)
  setEdited(true)
  expect(menu()?.hasAttribute('data-disabled')).toBe(false)
  await act(async () => menu()!.click())
  expect(menu()).toBeNull()
  expect(confirm()?.disabled).toBe(false)
  setEdited(false)
  expect(confirm()?.disabled).toBe(true)
  setEdited(true)
  expect(confirm()?.disabled).toBe(false)
})

const render = (panels: PanelObject[] = [panel]) =>
  act(() =>
    root.render(
      <TooltipProvider>
        <WriteBackDialog panels={panels} open onOpenChange={() => {}} />
      </TooltipProvider>,
    ),
  )

/** 对话框走 Portal，落在 document.body 上 */
const text = () => document.body.textContent ?? ''

const confirm = async (label = '写回原始文件') => {
  const btn = [...document.body.querySelectorAll('button')].find((b) =>
    b.textContent?.includes(label),
  )
  expect(btn, `找不到「${label}」按钮`).toBeTruthy()
  await act(async () => {
    btn!.click()
    await Promise.resolve()
  })
  // 状态更新排在 fetch 之后的一轮微任务里
  await act(async () => {
    await new Promise<void>((r) => setTimeout(r, 0))
  })
}

describe('只读窗口（ADR 0181）', () => {
  it('确认写回不发请求（窗口里的内容可能是旧的）：记住，编辑权放开后才写', async () => {
    const calls = stubFetch(200, OK_BODY)
    setWindowHold({ role: 'contested', docId: useDocumentStore.getState().documentId })
    render()
    await confirm()
    expect(calls.some((u) => u.includes('/api/engine/update_source'))).toBe(false)
    expect(heldEntryCount()).toBe(1)
    const entries = takeWindowEntries()
    setWindowHold(null)
    await act(async () => entries.run())
    await act(async () => {
      await new Promise<void>((r) => setTimeout(r, 0))
    })
    expect(calls.some((u) => u.includes('/api/engine/update_source'))).toBe(true)
  })
})

describe('写回被阻断时的文案', () => {
  it('source_changed：告诉用户去重新加载图库，不是「重试」', async () => {
    stubFetch(409, {
      error: 'Fig1.pdf 已被外部修改（本工具之外）…',
      code: 'source_changed',
      file: 'Fig1.pdf',
      expected: 1,
      actual: 2,
    })
    render()
    await confirm()
    expect(text()).toContain('重新加载图库')
    expect(text()).toContain('Fig1.pdf')
  })

  it('script_changed：一句话 + 「重新渲染」主按钮，点下去重画那张图并撤掉阻断', async () => {
    stubFetch(409, {
      error: '脚本已改动…',
      code: 'script_changed',
      script: 'fig1.py',
    })
    vi.mocked(rebuildPanel).mockClear()
    render([scripted])
    await confirm()
    expect(text()).toContain('fig1.py')
    const btn = document.body.querySelector<HTMLButtonElement>('[data-write-back-rerender]')!
    expect(btn).not.toBeNull()
    expect(btn.dataset.variant).toBe('primary')
    await act(async () => {
      btn.click()
      await Promise.resolve()
    })
    expect(rebuildPanel).toHaveBeenCalledWith('p2', expect.anything())
    // 渲染完阻断撤掉，用户可以直接再点写回
    expect(document.body.querySelector('[data-write-back-rerender]')).toBeNull()
    expect(text()).not.toContain('fig1.py')
  })

  it('script_changed：重新渲染失败时不撤阻断（没有新图可写）', async () => {
    stubFetch(409, { error: '脚本已改动…', code: 'script_changed', script: 'fig1.py' })
    vi.mocked(rebuildPanel).mockResolvedValueOnce('failed' as never)
    render([scripted])
    await confirm()
    await act(async () => {
      document.body.querySelector<HTMLButtonElement>('[data-write-back-rerender]')!.click()
      await Promise.resolve()
    })
    expect(document.body.querySelector('[data-write-back-rerender]')).not.toBeNull()
  })

  it('script_changed：重新渲染什么都没渲染（skipped）时不撤阻断，按钮换成发送问题反馈', async () => {
    useDiagSendStore.setState({ capability: { enabled: true, note_max_chars: 1000, retention_days: 30, categories: ['other'] } } as never)
    stubFetch(409, { error: '脚本已改动…', code: 'script_changed', script: 'fig1.py' })
    vi.mocked(rebuildPanel).mockResolvedValueOnce('skipped' as never)
    render([scripted])
    await confirm()
    await act(async () => {
      document.body.querySelector<HTMLButtonElement>('[data-write-back-rerender]')!.click()
      await Promise.resolve()
    })
    expect(text()).toContain('fig1.py') // 阻断还在
    expect(document.body.querySelector('[data-write-back-rerender]')).toBeNull() // 不留点了没用的按钮
    expect(document.body.querySelector('[data-send-report]')).not.toBeNull()
    useDiagSendStore.setState({ capability: null })
  })

  it('script_changed：把面板本身交给 rebuildPanel（临时面板不在文档里也能重画）', async () => {
    stubFetch(409, { error: '脚本已改动…', code: 'script_changed', script: 'fig1.py' })
    vi.mocked(rebuildPanel).mockClear()
    render([{ ...scripted, id: 'sync:p2' }])
    await confirm()
    await act(async () => {
      document.body.querySelector<HTMLButtonElement>('[data-write-back-rerender]')!.click()
      await Promise.resolve()
    })
    expect(rebuildPanel).toHaveBeenCalledWith('sync:p2', expect.objectContaining({ id: 'sync:p2', fileId: 'Fig1.pdf' }))
  })

  it('script_changed：图没有脚本可重画时不摆按钮', async () => {
    stubFetch(409, { error: '脚本已改动…', code: 'script_changed', script: 'fig1.py' })
    render()
    await confirm()
    expect(document.body.querySelector('[data-write-back-rerender]')).toBeNull()
  })

  it('replay_divergence：人话一句 + 发送反馈主按钮，内部字段折进「详情」', async () => {
    useDiagSendStore.setState({ capability: { enabled: true, note_max_chars: 1000, retention_days: 30, categories: ['other'] } } as never)
    stubFetch(409, {
      error: '热编辑状态与全新重放不一致…',
      code: 'replay_divergence',
      diffs: [
        { gid: 'axes_0', field: 'bbox', hot: [0, 0, 1, 1], fresh: [0, 0.4, 1, 1] },
        { gid: 'axes_0.title', field: 'anchor', hot: [0.5, 0.1], fresh: [0.5, 0.6] },
      ],
    })
    render()
    await confirm()
    expect(text()).toContain('写回已阻断')
    const send = document.body.querySelector<HTMLButtonElement>('[data-send-report]')!
    expect(send).not.toBeNull()
    expect(send.dataset.variant).toBe('primary')
    // 内部字段不直接摆出来：只在默认收起的折叠里
    const fold = document.body.querySelector<HTMLDetailsElement>('details[data-write-back-diffs]')!
    expect(fold.open).toBe(false)
    expect(fold.textContent).toContain('axes_0.bbox')
    expect(fold.textContent).toContain('axes_0.title.anchor')
    useDiagSendStore.setState({ capability: null })
  })

  it('replay_divergence：反馈开关关着时不渲染按钮，也没有「报告给开发者」', async () => {
    useDiagSendStore.setState({ capability: null })
    stubFetch(409, { error: 'x', code: 'replay_divergence', diffs: [] })
    render()
    await confirm()
    expect(text()).toContain('写回已阻断')
    expect(document.body.querySelector('[data-send-report]')).toBeNull()
    expect(text()).not.toContain('开发者')
  })

  /*
   * file_locked 的**界面**这半场（issue #30）。后端的 `error` 字段是中文原句，
   * 而 `errors.json` 两侧都登记过 `backend.file_locked`——不查它，英文界面上
   * 就会原样吐出一句中文。这两条钉的正是「查了没有」。
   *
   * 这里是 jsdom 的快线；真实浏览器 + 真实独占锁那半场在
   * `web/e2e/error-recovery-en.spec.ts`，只在 windows-exe-smoke 上执行。
   */
  const LOCKED = {
    // app.py 的 _write_back_error 原样：**中文**，且带文件名
    error: 'Fig1.pdf 被其他程序占用。请关闭正在打开它的程序（PDF 阅读器 / 看图工具）后重试。',
    code: 'file_locked',
    file: 'Fig1.pdf',
    updated: [],
    rolled_back: [],
    rollback_failed: [],
  }

  it('file_locked（en-US）：说英文、给下一步，不漏中文', async () => {
    stubFetch(409, LOCKED)
    await i18n.changeLanguage('en-US')
    render()
    await confirm('Write back')
    expect(text()).toContain('The file is locked by another program')
    expect(text()).toContain('retry')
    // 后端原句一个字都不许出现在英文界面上
    expect(text()).not.toMatch(/[\u4e00-\u9fff]/)
  })

  it('file_locked（zh-CN）：走的是文案表那句，不是后端拼好的原句', async () => {
    stubFetch(409, LOCKED)
    render()
    await confirm()
    // 文案表那句以「文件被其他程序占用」起头；后端原句是「Fig1.pdf 被其他程序占用」
    expect(text()).toContain('文件被其他程序占用')
    expect(text()).not.toContain('Fig1.pdf 被其他程序占用')
  })

  describe('目标是脚本用 PdfPages 写的多页 PDF（#1370）', () => {
    const MULTIPAGE = {
      error: 'Fig1.pdf 是脚本用 PdfPages 写的 PDF，写回不会覆盖它；请用导出',
      code: 'write_back_multipage_pdf',
      params: { file: 'Fig1.pdf' },
    }

    it('对话框里说清楚（文案表那句），并在通知轨挂一条带「导出」的胶囊；按钮打开导出对话框', async () => {
      stubFetch(409, MULTIPAGE)
      useUiStore.setState({ status: null, statusAction: null, exportOpen: false } as never)
      render()
      await confirm()
      expect(text()).toContain('写回不会覆盖它')
      const ui = useUiStore.getState()
      expect(ui.statusOwner).toBe(writeBackMultipageOwner('Fig1.pdf'))
      expect(ui.statusTone).toBe('info')
      expect(formatMessage(ui.statusAction!.label)).toBe('导出')
      expect(ui.exportOpen).toBe(false)
      act(() => ui.statusAction!.run())
      expect(useUiStore.getState().exportOpen).toBe(true)
    })

    it('别的 409 不挂这条胶囊', async () => {
      stubFetch(409, { error: 'x', code: 'write_back_foreign_file', params: { file: 'Fig1.pdf' } })
      useUiStore.setState({ status: null, statusAction: null, statusOwner: null } as never)
      render()
      await confirm()
      expect(useUiStore.getState().statusOwner).toBeNull()
    })
  })

  it('未知错误仍旧原样呈现，不吞掉后端说了什么', async () => {
    stubFetch(500, { error: 'worker 炸了' })
    render()
    await confirm()
    expect(text()).toContain('worker 炸了')
  })
})

describe('写回成功的回执', () => {
  it('带上「已从头重画核对」与元素数', async () => {
    stubFetch(200, OK_BODY)
    render()
    await confirm()
    expect(text()).toContain('已更新以下文件')
    expect(text()).toContain('已从头重画核对，17 个元素一致')
    expect(text()).toContain(OK_BODY.backup_dir)
  })

  it('成功回执不再带「还没有可写回的图内修改」（QA-WIN-13）', async () => {
    stubFetch(200, OK_BODY)
    render()
    await confirm()
    expect(text()).toContain('已更新以下文件')
    expect(text()).not.toContain('还没有可写回的图内修改')
  })

  it('热态无从对照时不谎称校验过', async () => {
    stubFetch(200, {
      ...OK_BODY,
      verification: { replay: 'fresh_only', elements: 0, reason: 'hot_state_differs' },
    })
    render()
    await confirm()
    expect(text()).toContain('已更新以下文件')
    expect(text()).not.toContain('已从头重画核对')
  })

  it('落盘后尺寸对不上要说出来（文件已换、备份仍在）', async () => {
    stubFetch(200, { ...OK_BODY, post_check: 'size_mismatch' })
    render()
    await confirm()
    expect(text()).toContain('页面尺寸和预期对不上')
    expect(text()).toContain('备份')
    expect(text()).not.toContain('开发者')
  })

  it('落盘后尺寸对不上：有反馈开关时给「发送问题反馈」主按钮', async () => {
    useDiagSendStore.setState({ capability: { enabled: true, note_max_chars: 1000, retention_days: 30, categories: ['other'] } } as never)
    stubFetch(200, { ...OK_BODY, post_check: 'size_mismatch' })
    render()
    await confirm()
    expect(document.body.querySelector('[data-send-report]')).not.toBeNull()
    useDiagSendStore.setState({ capability: null })
  })
})

describe('写回的时间线节点（ADR 0101；Codex #679）', () => {
  const note: TextObject = {
    id: 't_note', type: 'text', text: '标注', sizePt: 9, bold: false,
    color: '#000', align: 'left', x: 10, y: 10, w: 20, h: 8,
  }
  let snaps: MomentSnapshot[] = []
  beforeEach(async () => {
    snaps = []
    setMomentSink(async (_m, snap) => {
      if (snap) snaps.push(snap)
      return null
    })
    const pd = emptyProject()
    pd.canvases[0].objects = [panel, note]
    await useDocumentStore.getState().switchDocument(pd, 'd_writeback_ann')
  })
  afterEach(() => setMomentSink(null))

  const ids = (snap: MomentSnapshot) => snap.identity.doc.objects.map((o) => o.id)

  /**
   * 「面板此刻有没有冻结的 SVG」不再在这一层判断（Codex #679 P1 追加）：手里有 SVG 字段，
   * 到合成器手里也可能才发现解析 / 解码失败、退到合成时才现取的 render——这一层猜不出
   * 合成器最终会走哪一路。所以这里不管 renderStore 是什么状态，`thumbDoc` 都整份保留全部
   * 标注原件；「这条标注最终画不画」的归属只交给 `bakedInto`（`objectId → panelId`），
   * 真正的判定挪到了 `composeTimelineThumb`（见 `timelineThumbCompose.test.ts`）。
   */
  it('带标注写回：标注的面板归属交给合成器判断（bakedInto），thumbDoc 不预先摘除任何标注', async () => {
    const at = currentTimelineCtx()
    stubFetch(200, OK_BODY)
    render()
    const toggle = document.body.querySelector<HTMLElement>('input[type="checkbox"][aria-label*="标注"]')
    expect(toggle, '找不到「同时写入标注」开关').toBeTruthy()
    await act(async () => toggle!.click())
    await confirm()
    expect(useDocumentStore.getState().doc.objects.map((o) => o.id)).toEqual(['p1']) // 原件确实删了
    expect(snaps).toHaveLength(1)
    expect(ids(snaps[0])).toEqual(['p1']) // 节点记的文档去掉了标注原件
    expect(snaps[0].ctx).toBe(at)
    // thumbDoc 整份保留（不再按「此刻有没有 SVG」预先摘除）
    expect(snaps[0].thumbDoc?.objects.map((o) => o.id)).toEqual(['p1', 't_note'])
    // 归属：t_note 是被写回烙进 p1 的（按 collectPanelAnnotations 的重叠面积判据）
    expect(snaps[0].bakedInto?.get('t_note')).toBe('p1')
  })

  it('同一次写回混着两个面板：各自的标注按重叠面积各归各的面板，thumbDoc 整份保留', async () => {
    // p2 与 p1 不重叠，各自的标注原件按重叠面积归属到各自的面板
    const second: PanelObject = {
      ...panel,
      id: 'p2',
      fileId: 'Fig2.pdf',
      x: 100,
      y: 0,
      overrides: [{ gid: 'axes_0.title', prop: 'text', value: '改过 2' }],
    }
    const note2: TextObject = {
      id: 't_note2', type: 'text', text: '标注2', sizePt: 9, bold: false,
      color: '#000', align: 'left', x: 110, y: 10, w: 20, h: 8,
    }
    const pd = emptyProject()
    pd.canvases[0].objects = [panel, note, second, note2]
    await useDocumentStore.getState().switchDocument(pd, 'd_writeback_ann_mixed')
    useAssetStore.setState({
      byId: { 'Fig1.pdf': { mtime: 1755000000 }, 'Fig2.pdf': { mtime: 1755000001 } },
    } as never)
    stubFetch(200, OK_BODY)
    act(() =>
      root.render(
        <TooltipProvider>
          <WriteBackDialog panels={[panel, second]} open onOpenChange={() => {}} />
        </TooltipProvider>,
      ),
    )
    const toggle = document.body.querySelector<HTMLElement>('input[type="checkbox"][aria-label*="标注"]')
    expect(toggle, '找不到「同时写入标注」开关').toBeTruthy()
    await act(async () => toggle!.click())
    await confirm()
    // 节点记的文档：两个面板各自烙进去的标注原件都删了
    expect(snaps).toHaveLength(1)
    expect(ids(snaps[0])).toEqual(['p1', 'p2'])
    // thumbDoc：整份保留，两条标注原件都还在（原顺序）
    expect(snaps[0].thumbDoc?.objects.map((o) => o.id)).toEqual(['p1', 't_note', 'p2', 't_note2'])
    // 归属各归各的面板，不会串
    expect(snaps[0].bakedInto?.get('t_note')).toBe('p1')
    expect(snaps[0].bakedInto?.get('t_note2')).toBe('p2')
  })

  it('对照：不带标注写回，文档没变，节点就是发起时那份（标注还在）', async () => {
    stubFetch(200, OK_BODY)
    render()
    await confirm()
    expect(snaps).toHaveLength(1)
    expect(ids(snaps[0])).toEqual(['p1', 't_note'])
    expect(snaps[0].thumbDoc ?? snaps[0].identity.doc).toBe(snaps[0].identity.doc)
  })
})

describe('前置校验的入参', () => {
  it('请求带上素材当前的 mtime（后端据此判 source_changed）', async () => {
    const bodies: string[] = []
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes('/api/engine/update_source')) {
        bodies.push(String(init?.body))
        return new Response(JSON.stringify(OK_BODY), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      return new Response(JSON.stringify({ figures_dir: '/figs', panels: [] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    }) as typeof fetch
    render()
    await confirm()
    expect(JSON.parse(bodies[0]).expected_mtime).toBe(1755000000)
  })
})

describe('确认框打开时锁定的 mtime 基线（QA-WIN-50）', () => {
  const captureBodies = (status = 200, body: unknown = OK_BODY) => {
    const bodies: string[] = []
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).includes('/api/engine/update_source')) {
        bodies.push(String(init?.body))
        return new Response(JSON.stringify(body), {
          status,
          headers: { 'Content-Type': 'application/json' },
        })
      }
      return new Response(JSON.stringify({ figures_dir: '/figs', panels: [] }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    }) as typeof fetch
    return bodies
  }

  it('框开着时素材 store 刷新了 mtime，提交仍带打开那一刻的旧值', async () => {
    const bodies = captureBodies()
    render()
    act(() => {
      useAssetStore.setState({ byId: { 'Fig1.pdf': { mtime: 1793268487 } } } as never)
    })
    await confirm()
    expect(JSON.parse(bodies[0]).expected_mtime).toBe(1755000000)
  })

  it('后端回 409 source_changed：显示现有那一句', async () => {
    captureBodies(409, { error: 'x', code: 'source_changed', file: 'Fig1.pdf' })
    render()
    act(() => {
      useAssetStore.setState({ byId: { 'Fig1.pdf': { mtime: 1793268487 } } } as never)
    })
    await confirm()
    expect(text()).toContain('Fig1.pdf 已在外部改动')
  })
})

/**
 * 确认页的信息结构（审计 T34）。
 *
 * 原来这里是三段并排的散文：覆盖什么、备份到哪、怎么恢复，每段都以一个粗体
 * 词起头，路径整条铺在句子中间。三件事都是真的，但要**读完**才建立得起
 * 「我按下去会发生什么」——而这正是一个覆盖磁盘原件的确认框最该一眼给出的。
 *
 * 现在：短摘要（多少项、写进哪张图）→ 目标文件清单 → 备份与恢复折叠项。
 * 折叠的是**说明**不是事实：收起时备份到哪个目录就写在那一行上。
 *
 * **这几条判据只管信息呈现。** 事务保护（prepare → verify → commit）由上面
 * 那几个 describe 钉住，任何一条都不许因为「文案更短了」而松口。
 */
describe('确认页的信息结构', () => {
  /** 对话框正文里那个「备份与恢复」折叠项 */
  const backupDetails = () => {
    const all = [...document.body.querySelectorAll('details')]
    return all.find((d) => d.querySelector('summary')?.textContent?.includes('备份')) ?? null
  }

  it('短摘要说清「多少项修改」与「写进哪张图」，不必读正文', async () => {
    render()
    // 1 条 override、面板 Fig1.pdf
    expect(text()).toContain('把 1 项修改写回「Fig1」的原始文件')
  })

  it('目标文件成清单列出，一眼能数出覆盖的是哪几个（同名 PNG 在素材清单里才列）', async () => {
    useAssetStore.setState({ byId: { 'Fig1.pdf': { mtime: 1755000000 }, 'Fig1.png': { mtime: 1755000000 } }, figuresDir: '/p/figures' } as never)
    render()
    const items = [...document.body.querySelectorAll('li')].map((li) => li.textContent)
    expect(items).toContain('Fig1.pdf')
    expect(items).toContain('Fig1.png')
    expect(text()).toContain('将覆盖这些文件')
    expect(text()).toContain('/p/figures')
  })

  it('多个面板时摘要报「几张图」，清单把每张图的两个后缀都列出来', async () => {
    const second: PanelObject = { ...panel, id: 'p2', fileId: 'Fig2.pdf', overrides: [
      { gid: 'axes_0', prop: 'facecolor', value: '#fff' },
      { gid: 'axes_0.title', prop: 'text', value: 'x' },
    ] }
    useAssetStore.setState({
      byId: { 'Fig1.pdf': { mtime: 1 }, 'Fig1.png': { mtime: 1 }, 'Fig2.pdf': { mtime: 1 }, 'Fig2.png': { mtime: 1 } },
    } as never)
    act(() =>
      root.render(
        <TooltipProvider>
          <WriteBackDialog panels={[panel, second]} open onOpenChange={() => {}} />
        </TooltipProvider>,
      ),
    )
    // 1 + 2 项修改、2 张图
    expect(text()).toContain('把 3 项修改写回 2 张图的原始文件')
    const items = [...document.body.querySelectorAll('li')].map((li) => li.textContent)
    expect(items).toEqual(
      expect.arrayContaining(['Fig1.pdf', 'Fig1.png', 'Fig2.pdf', 'Fig2.png']),
    )
  })

  it('备份位置就在这个对话框里：摘要行给整条路径（放不下中间省略、头尾都在），不是只藏在设置页的问号后面', () => {
    useProjectStore.setState({
      project: {
        backup_dir: '/Users/somebody/Library/Application Support/Tavotto/cache/original_backups',
      },
    } as never)
    render()
    const summary = backupDetails()?.querySelector('summary')
    expect(summary, '确认页里找不到备份折叠项').toBeTruthy()
    expect(summary!.textContent).toContain('original_backups')
    // 句子里的路径交给 ui/MiddleEllipsis(path)：放不下就中间省略，不再只剩末级目录
    expect(summary!.querySelector('[data-middle-ellipsis="path"]')).toBeTruthy()
  })

  it('展开项里是全路径 + 复制入口 + 恢复办法', () => {
    useProjectStore.setState({
      project: {
        backup_dir: '/Users/somebody/Library/Application Support/Tavotto/cache/original_backups',
      },
    } as never)
    render()
    const d = backupDetails()!
    const body = d.textContent ?? ''
    expect(body).toContain('/Users/somebody/Library/Application Support/Tavotto/cache/original_backups')
    expect(body).toContain('复制')
    // 恢复路径仍然完整可查：写回记录 + 备份目录 + 脚本不受影响
    expect(body).toContain('写回记录')
    expect(body).toContain('备份目录')
    expect(body).toContain('写回记录')
  })

  it('主动作按钮直说「写回原始文件」，不是含糊的「确认」', () => {
    render()
    const primary = [...document.body.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('写回原始文件'),
    )
    expect(primary, '找不到主动作按钮').toBeTruthy()
    expect(text()).not.toContain('确认写回')
  })

  /**
   * 这颗按钮的 e2e 锚点在这里钉住。
   *
   * `error-recovery-en.spec.ts` 的 file_locked 那条**只在 Windows 上真跑**
   * （posix 上是 skip），所以它是唯一用到这个锚点的地方，而那条腿一天只跑一次。
   * 审计 T34 把英文文案从「Write back」改成「Write back to the original files」
   * 之后，那条用例按 `/^Write back$/` 找不到按钮、等满 180 秒（#299）——
   * 换成锚点之后，锚点自己得有一个天天在跑的正向断言，不然它照样会被人删掉。
   */
  it('确认按钮带着 e2e 锚点 data-write-back="confirm"', () => {
    render()
    const anchored = document.body.querySelector('[data-write-back="confirm"]')
    expect(anchored, '确认按钮上没有 data-write-back 锚点').toBeTruthy()
    expect(anchored!.tagName).toBe('BUTTON')
    // 锚点与那句话指的是同一颗按钮，不是两颗
    expect(anchored!.textContent).toContain('写回原始文件')
  })

  it('成功回执里的备份位置同样是整条路径（中间省略）+ 展开看全路径', async () => {
    stubFetch(200, OK_BODY)
    render()
    await confirm()
    const d = backupDetails()
    expect(d, '回执里找不到备份折叠项').toBeTruthy()
    expect(d!.querySelector('summary')!.textContent).toContain('0818_101010')
    expect(d!.querySelector('summary [data-middle-ellipsis="path"]')).toBeTruthy()
    expect(d!.textContent).toContain(OK_BODY.backup_dir)
  })
})
