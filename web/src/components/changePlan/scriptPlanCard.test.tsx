/**
 * 脚本修改方案卡与弹窗（ADR 0206 PR 6）：卡上一句话（+N −M）、「直接应用」走脚本应用、已应用有「撤销」（按备份还原，不看文档历史）、
 * 弹窗里「对比图 / 脚本改动」两个页签（脚本改动用现成的 `DiffView`）、越界失败卡列文件名。图片在 jsdom 里不加载，只看结构与锚点。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import type { ChangePlan } from '@/lib/api'
import { useChangePlanStore, type PlanEntry } from '@/store/changePlanStore'
import { useDocumentStore } from '@/store/documentStore'
import { type PanelObject } from '@/types/document'

vi.mock('@/hooks/useVariantPng', () => ({ useVariantPng: () => ({ url: null, loading: false, approximate: false }), variantNeedsRender: () => false }))
vi.mock('@/hooks/useRuntimePreview', () => ({ useRuntimePreview: () => ({ url: null, exact: false }) }))
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  enginePreviewPngSnapshot: vi.fn(),
}))

import { TooltipProvider } from '../ui/Tooltip'
import { ChangePlanDialog } from './ChangePlanDialog'
import { ChangePlanTranscript } from './ChangePlanTranscript'
import { oldProject } from '@/test/oldProject'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true
globalThis.ResizeObserver ??= class {
  observe() {}
  unobserve() {}
  disconnect() {}
}

const BASE = [{ gid: 'ax.title', prop: 'fontsize', value: 9 }]
const DIFF = '--- fig.py (修改前)\n+++ fig.py (修改后)\n@@ -1,3 +1,3 @@\n a\n-ax.set_title("old")\n+ax.set_title("new")\n c\n'
const PLAN: ChangePlan = {
  id: 'p1',
  version: 1,
  kind: 'script',
  source: 'assistant',
  base: { target: 'f_p1', fingerprint: 'fp', script_sha256: 'aa' },
  base_patches: BASE,
  candidate_patches: BASE,
  applied: null,
  groups: [{ key: 'script', kind: 'script', label: '改标题', comment_id: 'a1', atomic: true, changes: [], boxes: { after: [] }, script: { rel: 'fig.py', base_sha256: 'aa', new_sha256: 'bb', diff: DIFF, added: 1, removed: 1 } }],
  unhandled: [],
  preview: { before: '/b.png', after: '/a.png' },
}
const entry = (key: string, over: Partial<PlanEntry> = {}): PlanEntry => {
  const s = useDocumentStore.getState()
  return {
    key,
    from: 'assistant',
    instruction: '把标题改成 new',
    pj: null,
    panelId: 'p1',
    fileId: 'f_p1',
    source: { fileId: 'f_p1', script: 'fig.py' },
    documentId: s.documentId,
    loadSeq: s.loadSeq,
    canvasId: s.activeCanvasId,
    createdAt: 1,
    status: 'ready',
    planId: 'p1',
    plan: PLAN,
    beforeSrc: '/b.png',
    afterSrc: '/a.png',
    unchecked: {},
    drafts: {},
    request: { instruction: '把标题改成 new', mode: 'script' },
    comments: [],
    commentCount: 0,
    ...over,
  }
}
const put = (e: PlanEntry, dialogKey: string | null = null) =>
  act(() => useChangePlanStore.setState({ entries: { [e.key]: e }, order: [e.key], dialogKey }))

let host: HTMLDivElement
let root: Root
const render = (el: React.ReactNode) => act(() => root.render(<TooltipProvider>{el}</TooltipProvider>))
const q = (sel: string) => document.body.querySelector<HTMLElement>(sel)
const applyScript = vi.fn()
const undoScript = vi.fn()

beforeEach(async () => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  applyScript.mockReset().mockResolvedValue('applied')
  undoScript.mockReset().mockResolvedValue(true)
  useChangePlanStore.setState({ entries: {}, order: [], dialogKey: null, applyScript: applyScript as never, undoScript: undoScript as never })
  await useDocumentStore.getState().switchDocument(oldProject(), 'd_script_cards')
  useDocumentStore.getState().commit(literal('放入'), (d) => {
    d.objects.push({ id: 'p1', type: 'panel', x: 0, y: 0, w: 80, h: 60, fileId: 'f_p1', fileKind: 'pdf', nativeW: 80, nativeH: 60, script: 'fig.py', overrides: BASE } as PanelObject)
  })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  document.body.innerHTML = ''
})

it('待确认的脚本方案卡：一句话说改了几行，「直接应用」走脚本应用', async () => {
  await put(entry('a'))
  await render(<ChangePlanTranscript panelId="p1" />)
  const card = q('[data-change-plan-card="ready"]')!
  expect(card.textContent).toContain('+1 −1')
  expect(q('[data-change-plan-run-script]')).toBeNull()
  await act(async () => q('[data-change-plan-apply]')!.click())
  expect(applyScript).toHaveBeenCalledWith('a')
})

it('已应用：有「撤销」（按备份还原，不看文档历史）；点了走 undoScript', async () => {
  await put(entry('a', { status: 'applied', plan: { ...PLAN, applied: { backup: 'fig/1', after_sha256: 'bb' } } }))
  await render(<ChangePlanTranscript panelId="p1" />)
  expect(q('[data-change-plan-card="applied"]')!.textContent).toContain('脚本已修改')
  await act(async () => q('[data-change-plan-undo]')!.click())
  expect(undoScript).toHaveBeenCalledWith('a')
})

it('一句灰字：脚本没写进去 / 脚本在应用之后又改过', async () => {
  await put(entry('a', { notice: 'apply_failed' }))
  await render(<ChangePlanTranscript panelId="p1" />)
  expect(q('[data-change-plan-notice]')!.textContent).toContain('脚本没有改动')
  await put(entry('a', { status: 'applied', notice: 'undo_failed', plan: { ...PLAN, applied: { backup: 'x', after_sha256: 'bb' } } }))
  expect(q('[data-change-plan-notice]')!.textContent).toContain('没有替你撤销')
})

it('弹窗：对比图 / 脚本改动两个页签；脚本改动里是 diff；没有逐组勾选；主按钮「应用」走脚本应用', async () => {
  await put(entry('a'), 'a')
  await render(<ChangePlanDialog />)
  expect(q('[data-change-plan-dialog]')).toBeTruthy()
  expect(q('[data-change-plan-script-meta]')!.textContent).toContain('fig.py')
  expect(q('[data-change-plan-list]')).toBeNull()
  expect(q('[data-change-plan-script-diff]')).toBeNull()
  const tab = [...document.body.querySelectorAll<HTMLElement>('[role="radio"], [role="tab"], button')].find((b) => b.textContent === '脚本改动')!
  await act(async () => tab.click())
  expect(q('[data-change-plan-script-diff] [data-ai-diff]')).toBeTruthy()
  expect(q('[data-change-plan-script-diff]')!.textContent).toContain('ax.set_title("new")')
  await act(async () => q('[data-change-plan-confirm]')!.click())
  expect(applyScript).toHaveBeenCalledWith('a')
})

it('越界的失败卡：一句话 + 文件名（其余「等 N 个」）+「重试」', async () => {
  await put(
    entry('a', {
      status: 'failed',
      plan: undefined,
      failure: { code: 'change_plan_script_overreach', params: { files: ['a.txt', 'b.txt', 'c.txt', 'd.txt', 'e.txt'], total: 8, target_changed: false } },
    }),
  )
  await render(<ChangePlanTranscript panelId="p1" />)
  const card = q('[data-change-plan-card="failed"]')!
  expect(card.textContent).toContain('你的脚本没有被改动')
  expect(q('[data-change-plan-overreach-files]')!.textContent).toContain('等 8 个')
  expect(q('[data-change-plan-failed-action="retry"]')).toBeTruthy()
})

it('部分能改之后的脚本方案卡：同一条指令只画一次用户气泡；前一张收成一行灰字时由脚本卡画', async () => {
  const first = entry('a', { plan: { ...PLAN, kind: undefined, groups: [{ ...PLAN.groups[0], kind: undefined, script: undefined }] } })
  const second = entry('b', { followsKey: 'a' })
  act(() => useChangePlanStore.setState({ entries: { a: first, b: second }, order: ['a', 'b'], dialogKey: null }))
  await render(<ChangePlanTranscript panelId="p1" />)
  expect(document.body.querySelectorAll('[data-change-plan-user]')).toHaveLength(1)
  expect(document.body.querySelectorAll('[data-change-plan-card]')).toHaveLength(2)
  act(() => useChangePlanStore.setState({ entries: { a: { ...first, status: 'handoff' }, b: second }, order: ['a', 'b'] }))
  expect(document.body.querySelectorAll('[data-change-plan-user]')).toHaveLength(1)
  expect(q('[data-change-plan-handoff]')).toBeTruthy()
})

it('脚本被改过的冲突卡：一句话说清没自动还原，主按钮「恢复到开始前的版本」+ 次级「保留现在的版本」，没有「改脚本来做」', async () => {
  const restore = vi.fn()
  act(() => useChangePlanStore.setState({ restoreScript: restore as never }))
  await put(entry('a', { status: 'failed', plan: undefined, failure: { code: 'change_plan_script_overreach', params: { target_changed: true, backup: 'fig/1', script: 'fig.py', current_sha256: 'cc', files: [], total: 0 } } }))
  await render(<ChangePlanTranscript panelId="p1" />)
  expect(q('[data-change-plan-card="failed"]')!.textContent).toContain('没有自动还原')
  expect(q('[data-change-plan-run-script]')).toBeNull()
  expect(q('[data-change-plan-dismiss]')!.textContent).toBe('保留现在的版本')
  await act(async () => q('[data-change-plan-failed-action="restore"]')!.click())
  expect(restore).toHaveBeenCalledWith('a')
  expect(q('[data-change-plan-failed-action="restore"]')!.textContent).toBe('恢复到开始前的版本')
})

it('脚本改动页签：diff 区占满页签可用高度、在里面滚动，不是会话卡那种固定的小高度（长 diff 不再只露 7 行）', async () => {
  const body = Array.from({ length: 80 }, (_, i) => `-old line ${i}\n+new line ${i}`).join('\n')
  const long = `--- fig.py (修改前)\n+++ fig.py (修改后)\n@@ -1,80 +1,80 @@\n${body}\n`
  const plan = { ...PLAN, groups: [{ ...PLAN.groups[0], script: { ...PLAN.groups[0].script!, diff: long, added: 80, removed: 80 } }] }
  await put(entry('a', { plan }), 'a')
  await render(<ChangePlanDialog />)
  const tab = [...document.body.querySelectorAll<HTMLElement>('[role="radio"], [role="tab"], button')].find((b) => b.textContent === '脚本改动')!
  await act(async () => tab.click())
  const host = q('[data-change-plan-script-diff]')!
  // 容器是可伸展的纵向 flex 列（占满页签高度），diff 正文 flex-1 + 自身滚动；不再带 max-h-52
  expect(host.className).toContain('flex-1')
  expect(host.className).toContain('flex-col')
  const bodyEl = q('[data-change-plan-script-diff] [data-ai-diff-body]')!
  expect(bodyEl.className).toContain('overflow-auto')
  expect(bodyEl.className).toContain('flex-1')
  expect(bodyEl.className).not.toContain('max-h-52')
  expect(bodyEl.querySelectorAll('[data-diff-row]').length).toBeGreaterThan(100)
})

it('会话里的 diff 卡不变：正文仍是最高 max-h-52 的紧凑卡', async () => {
  const { DiffView } = await import('../ai/DiffView')
  await render(<DiffView diff={'--- a\n+++ b\n@@ -1 +1 @@\n-a\n+b\n'} script="fig.py" />)
  expect(q('[data-ai-diff-body]')!.className).toContain('max-h-52')
})

// ---- 接力停下的「未完成」方案（ADR 0243 §四 14–15）
it('未完成的脚本方案卡：摘要那一行改说已完成部分（不加第二行）；按钮依次为继续完成、应用已完成部分、查看；点继续只调一次', async () => {
  const continueScript = vi.fn().mockResolvedValue('started')
  act(() => useChangePlanStore.setState({ continueScript: continueScript as never }))
  await put(entry('a', { plan: { ...PLAN, incomplete: { reason: 'agent_budget' } } }))
  await render(<ChangePlanTranscript panelId="p1" />)
  expect(document.body.textContent).toContain('已完成部分修改（+1 −1），应用前原脚本不变')
  expect(document.body.textContent).not.toContain('改了脚本：')
  const order = [...document.querySelectorAll('[data-change-plan-continue],[data-change-plan-apply],[data-change-plan-view]')].map((b) => b.textContent)
  expect(order).toEqual(['继续完成', '应用已完成部分', '查看'])
  expect(q('[data-change-plan-continue]')!.textContent).toBe('继续完成')
  expect(q('[data-change-plan-apply]')!.textContent).toBe('应用已完成部分')
  expect(q('[data-change-plan-view]')).toBeTruthy()
  await act(async () => q('[data-change-plan-continue]')!.click())
  expect(continueScript).toHaveBeenCalledWith('a')
  await act(async () => q('[data-change-plan-apply]')!.click())
  expect(applyScript).toHaveBeenCalledWith('a')
})

it('完整的脚本方案卡没有「继续完成」、没有说明句、按钮文字照旧', async () => {
  await put(entry('a'))
  await render(<ChangePlanTranscript panelId="p1" />)
  expect(document.body.textContent).toContain('改了脚本：')
  expect(q('[data-change-plan-continue]')).toBeNull()
  expect(q('[data-change-plan-apply]')!.textContent).toBe('直接应用')
})

// ---- 生成中停止 / 追加（ADR 0243 §六 24）
const generating = (over: Partial<PlanEntry> = {}) => entry('g', { status: 'generating', plan: undefined, beforeSrc: undefined, afterSrc: undefined, ...over })

it('生成中的脚本方案卡：行尾有「停止」（文字按钮、不另加说明）；点了调 store.stop', async () => {
  const stop = vi.fn().mockResolvedValue(undefined)
  act(() => useChangePlanStore.setState({ stop: stop as never }))
  await put(generating())
  await render(<ChangePlanTranscript panelId="p1" />)
  const btn = q('[data-change-plan-stop]')!
  expect(btn.textContent).toBe('停止')
  expect(q('[data-change-plan-body]')!.contains(btn)).toBe(true)
  await act(async () => btn.click())
  expect(stop).toHaveBeenCalledWith('g')
})

it('停止进行中：按钮显示「正在停止…」', async () => {
  await put(generating({ stopping: true }))
  await render(<ChangePlanTranscript panelId="p1" />)
  expect(q('[data-change-plan-stop]')!.textContent).toContain('正在停止…')
})

it('生成中的图内方案卡没有「停止」；脚本方案出好（待确认）后也没有', async () => {
  await put(generating({ request: { instruction: '把标题改成 new' } }))
  await render(<ChangePlanTranscript panelId="p1" />)
  expect(q('[data-change-plan-thinking]')).toBeTruthy() // 图内方案生成中只一行思考小球
  expect(q('[data-change-plan-stop]')).toBeNull()
  await put(entry('a'))
  expect(q('[data-change-plan-stop]')).toBeNull()
})

it('停止后没有改动（change_plan_stopped）：失败卡只一句「已停止。」，下一步只有「收起」，没有重试 / 改脚本做', async () => {
  await put(entry('a', { status: 'failed', plan: undefined, failure: { code: 'change_plan_stopped' } }))
  await render(<ChangePlanTranscript panelId="p1" />)
  const card = q('[data-change-plan-card="failed"]')!
  expect(card.textContent).toContain('已停止。')
  expect(q('[data-change-plan-failed-action]')!.getAttribute('data-change-plan-failed-action')).toBe('dismiss')
  expect(q('[data-change-plan-run-script]')).toBeNull()
  expect(q('[data-change-plan-dismiss]')).toBeNull()
})
