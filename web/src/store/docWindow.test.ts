/**
 * 同一份排版在两个窗口开着（ADR 0181）：只读、动作记住、接管协议（两个方向）、旧版标签页、存成副本。
 * 两个「窗口」在一个 JS 上下文里用一条假的 BroadcastChannel 对话：假频道把本窗口发的消息收进 `sent`，
 * 用例用 `deliver` 扮演对面窗口发来的消息，并让假对面按需回 ack。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import {
  __setPresenceChannelFactory,
  __setTakeoverTimeoutForTests,
  __tabId,
  type PresenceChannel,
} from '@/lib/docPresence'
import { setCurrentProjectId } from '@/lib/session'
import { emptyProject, type TextObject } from '@/types/document'
import { enterContested, saveCopyHere, startDocWindow, takeOverHere } from './docWindow'
import { runManualSave } from './actions'
import { registerGesture } from './gestureCoordinator'
import { beginRestore, settleRestore, resetRestoreGateForTests, holdContentChanged, setProjectFile } from './documentStore'
import { writeBoundProjectFile } from './projectSave'
import { captureSaveContext } from './saveContext'
import { deferUserEntry, resetHeldEntriesForTests, takeDeferredEntryOutcome } from './documentRestore'
import { flushAutosave, getWindowHold, isAutosaveSuspendedFor, setWindowHold, startAutosave, useDocumentStore } from './documentStore'
import { useUiStore } from './uiStore'

const text = (id: string): TextObject => ({
  id, type: 'text', text: id, sizePt: 9, bold: false,
  color: '#000', align: 'left', x: 0, y: 0, w: 20, h: 8,
})
const revisionOf = (body: string) => `r${body.length}-${[...body].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7)}`

const autosave = new Map<string, string>()
const puts: string[] = []
let putStatus: 200 | 500 = 200
const posts: string[] = []
const projectFiles = new Map<string, string>()
/** 挂住项目文件的写（POST），用例手动放行——模拟写盘期间发生别的事 */
let layoutGate: Promise<void> | null = null
/** 挂住读自动保存槽位（载入最新版）的 GET */
let getGate: Promise<void> | null = null
let putGate: Promise<void> | null = null
let onPut: (() => void) | null = null
let onRead: (() => void) | null = null
let onPost: (() => void) | null = null

globalThis.fetch = (async (url: unknown, init?: RequestInit) => {
  const u = new URL(String(url), 'http://x')
  const auto = u.pathname.match(/^\/api\/autosave\/([^/]+)$/)
  if (auto) {
    const id = decodeURIComponent(auto[1])
    if (init?.method === 'PUT') {
      puts.push(id)
      onPut?.()
      if (putGate) await putGate
      if (putStatus === 500) return new Response('{"error":"disk full"}', { status: 500 })
      autosave.set(id, String(init.body))
      return new Response(JSON.stringify({ ok: true, saved_at: 1, revision: revisionOf(String(init.body)) }))
    }
    if (init?.method === 'DELETE') return new Response('{"ok":true}')
    onRead?.()
    if (getGate) await getGate
    const v = autosave.get(id)
    return new Response(v ?? '{}', { status: v ? 200 : 404, headers: v ? { 'X-Tavotto-Revision': revisionOf(v) } : {} })
  }
  const lay = u.pathname.match(/^\/api\/layouts\/([^/]+)$/)
  if (lay && init?.method === 'POST') {
    const name = decodeURIComponent(lay[1])
    posts.push(name)
    onPost?.()
    if (layoutGate) await layoutGate
    const base = u.searchParams.get('base_revision')
    if (base === 'absent' && projectFiles.has(name)) {
      return new Response(JSON.stringify({ code: 'external_change', error: 'x', revision: 'r', summary: null }), { status: 409 })
    }
    projectFiles.set(name, String(init.body))
    return new Response(JSON.stringify({ ok: true, revision: revisionOf(String(init.body)), name, file: `tavottofile/${name}.json` }))
  }
  return new Response('{}', { status: 404 })
}) as typeof fetch

const s = () => useDocumentStore.getState()
const edit = (id: string) => s().commit(literal('加字'), (d) => { d.objects.push(text(id)) })
const ids = () => s().doc.objects.map((o) => o.id)
const diskIds = (id: string) => (JSON.parse(autosave.get(id)!).canvases[0].objects as TextObject[]).map((o) => o.id)

type Msg = { type: string; docId?: string; tabId?: string; reqId?: string; flushed?: boolean }
const sent: Msg[] = []
let listener: ((ev: { data: unknown }) => void) | null = null
/** 假对面：收到本窗口的 takeover-request 时怎么回（null = 不回，模拟已关 / 卡死 / 旧版标签页） */
let peer: null | { flushed: boolean } = null
const channel: PresenceChannel = {
  postMessage: (d) => {
    const m = d as Msg
    sent.push(m)
    if (m.type === 'takeover-request' && peer) {
      const reply = { type: 'takeover-ack', docId: m.docId, tabId: 'peer-tab', reqId: m.reqId, flushed: peer.flushed }
      setTimeout(() => listener?.({ data: reply }), 0)
    }
  },
  addEventListener: (_t, fn) => { listener = fn },
  close: () => {},
}
const deliver = (m: Msg) => listener?.({ data: { tabId: 'peer-tab', ...m } })

const flushMicrotasks = () => new Promise((r) => setTimeout(r, 30))

let stop: () => void
let stopWindow: () => void
beforeEach(async () => {
  // 先换走上一条用例留下的文档（换走时的冲刷会写盘），再清假后端
  await s().switchDocument(emptyProject(), 'd_reset')
  await flushMicrotasks()
  localStorage.clear()
  autosave.clear()
  puts.length = 0
  posts.length = 0
  projectFiles.clear()
  layoutGate = null
  getGate = putGate = null
  onPut = onRead = onPost = null
  sent.length = 0
  putStatus = 200
  peer = null
  listener = null
  setCurrentProjectId(null)
  resetHeldEntriesForTests()
  useUiStore.setState({ status: null, statusAction: null })
  __setTakeoverTimeoutForTests(60)
  __setPresenceChannelFactory(() => channel)
  await s().switchDocument(emptyProject(), 'd_x')
  stop = startAutosave()
  stopWindow = startDocWindow()
})
afterEach(() => {
  stopWindow()
  stop()
  __setTakeoverTimeoutForTests(null)
  __setPresenceChannelFactory(null)
  resetHeldEntriesForTests()
})

/** 对面窗口存过一版「theirs」到盘上，本窗口（后开的）内存里还是空白 */
async function diskHasTheirs() {
  edit('theirs')
  await import('./documentStore').then((m) => m.saveNow())
  const body = autosave.get('d_x')!
  await s().switchDocument(emptyProject(), 'd_x')
  autosave.set('d_x', body)
  puts.length = 0
}

describe('后开的窗口：选之前只读', () => {
  it('不能改、不写盘；写入口被拒', async () => {
    enterContested('d_x')
    expect(getWindowHold()).toEqual({ role: 'contested', docId: 'd_x' })
    edit('a')
    expect(ids(), '编辑被拒').toEqual([])
    expect(flushAutosave()).toBe('skipped')
    await flushMicrotasks()
    expect(puts).toEqual([])
  })

  it('别的排版的冲突通知与本窗口无关', () => {
    enterContested('d_other')
    expect(getWindowHold()).toBeNull()
  })
})

describe('只读期间动手的操作被记住，选完接着做', () => {
  it('「在这里编辑」之后执行一次，且落在载入的最新版里', async () => {
    await diskHasTheirs()
    enterContested('d_x')
    const ran: string[][] = []
    const gate = deferUserEntry(() => { ran.push(ids()) })
    expect(gate).toBe('deferred')
    expect(ran).toEqual([])
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(true)
    expect(ran).toEqual([['theirs']])
    expect(deferUserEntry(() => {})).toBe('run') // 编辑权放开了
  })

  it('「存成副本」之后执行，落在副本（新 documentId）里', async () => {
    enterContested('d_x')
    let docWhenRun = ''
    deferUserEntry(() => { docWhenRun = s().documentId })
    expect(await saveCopyHere()).toBe(true)
    expect(s().documentId).not.toBe('d_x')
    expect(docWhenRun).toBe(s().documentId)
  })

  it('选之前换了排版：动作丢掉并说一句，不落进别的排版', async () => {
    enterContested('d_x')
    let ran = 0
    deferUserEntry(() => { ran += 1 })
    await s().switchDocument(emptyProject(), 'd_y')
    expect(ran).toBe(0)
    expect(useUiStore.getState().status).not.toBeNull()
  })
})

describe('接管协议：在这里编辑', () => {
  it('对面存好并回应：载入盘上最新版、放开编辑、不摆「未恢复的编辑」', async () => {
    await diskHasTheirs()
    enterContested('d_x')
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(true)
    expect(sent.some((m) => m.type === 'takeover-request' && m.docId === 'd_x')).toBe(true)
    expect(getWindowHold()).toBeNull()
    expect(ids()).toEqual(['theirs'])
    expect(s().saveState).toBe('clean')
    expect(s().docNotice, '这个窗口没有自己的改动，不该把过时的内存版本当恢复副本摆出来').toBeNull()
    edit('mine')
    expect(ids()).toEqual(['theirs', 'mine'])
  })

  it('对面回了 ack：不等满限时就接管（ack 真的被认）', async () => {
    await diskHasTheirs()
    enterContested('d_x')
    __setTakeoverTimeoutForTests(2000)
    peer = { flushed: true }
    const t0 = Date.now()
    expect(await takeOverHere()).toBe(true)
    expect(Date.now() - t0).toBeLessThan(1000)
  })

  it('对面限时内没回应（已关 / 卡死 / 旧版标签页）：直接接管，载入最新版', async () => {
    await diskHasTheirs()
    enterContested('d_x')
    peer = null
    expect(await takeOverHere()).toBe(true)
    expect(getWindowHold()).toBeNull()
    expect(ids()).toEqual(['theirs'])
  })

  it('对面存不进去：照样接管；这边载入的是盘上现有的版本', async () => {
    await diskHasTheirs()
    enterContested('d_x')
    peer = { flushed: false }
    expect(await takeOverHere()).toBe(true)
    expect(ids()).toEqual(['theirs'])
  })

  it('读不回盘上的版本：保持只读、动作放回去、说一句并给出口', async () => {
    enterContested('d_x') // 盘上没有这份
    let ran = 0
    deferUserEntry(() => { ran += 1 })
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(false)
    expect(getWindowHold()?.role).toBe('contested')
    expect(ran).toBe(0)
    expect(useUiStore.getState().statusTone).toBe('error')
    // 动作仍记着：之后接管成功就执行
    autosave.set('d_x', JSON.stringify(emptyProject()))
    expect(await takeOverHere()).toBe(true)
    expect(ran).toBe(1)
  })
})

describe('被接管的窗口（持有方）', () => {
  it('收到接管请求：先把没存的改动存好，再回 ack(flushed) 并变成只读', async () => {
    edit('mine')
    puts.length = 0
    deliver({ type: 'takeover-request', docId: 'd_x', reqId: 'r1' })
    await flushMicrotasks()
    expect(diskIds('d_x')).toEqual(['mine'])
    const ack = sent.find((m) => m.type === 'takeover-ack')
    expect(ack).toMatchObject({ docId: 'd_x', reqId: 'r1', flushed: true, tabId: __tabId() })
    expect(getWindowHold()).toEqual({ role: 'yielded', docId: 'd_x' })
    // 存盘先于 ack
    expect(sent.indexOf(ack!)).toBeGreaterThanOrEqual(0)
    edit('more')
    expect(ids()).toEqual(['mine'])
    await flushMicrotasks()
    expect(puts.length, '被接管后不再写盘').toBe(1)
  })

  it('存不进去：仍让出（ack flushed:false），改动留在内存里，「存成副本」把它们存成新排版', async () => {
    putStatus = 500
    edit('mine')
    deliver({ type: 'takeover-request', docId: 'd_x', reqId: 'r2' })
    await flushMicrotasks()
    expect(sent.find((m) => m.type === 'takeover-ack')).toMatchObject({ reqId: 'r2', flushed: false })
    expect(getWindowHold()?.role).toBe('yielded')
    expect(ids()).toEqual(['mine'])

    putStatus = 200
    expect(await saveCopyHere()).toBe(true)
    expect(s().documentId).not.toBe('d_x')
    await flushMicrotasks()
    expect(diskIds(s().documentId)).toEqual(['mine'])
    expect(autosave.has('d_x')).toBe(false)
  })

  it('反向「拿回来编辑」：同一个协议，对方让出，这边载入最新版', async () => {
    edit('mine')
    deliver({ type: 'takeover-request', docId: 'd_x', reqId: 'r3' })
    await flushMicrotasks()
    expect(getWindowHold()?.role).toBe('yielded')
    // 对面接管后又改了一版并存盘
    const next = emptyProject()
    next.canvases[0].objects = [text('theirs2')]
    autosave.set('d_x', JSON.stringify(next))
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(true)
    expect(sent.some((m) => m.type === 'takeover-request')).toBe(true)
    expect(getWindowHold()).toBeNull()
    expect(ids()).toEqual(['theirs2'])
    expect(s().saveState).toBe('clean')
    expect(s().docNotice, '让出时已经存好了，没有要保护的改动').toBeNull()
  })

  it('已经只读的窗口（后开的 / 已让出的）收到接管请求：不回话、不存盘（它不是编辑者）', async () => {
    enterContested('d_x')
    puts.length = 0
    deliver({ type: 'takeover-request', docId: 'd_x', reqId: 'r4' })
    await flushMicrotasks()
    expect(sent.some((m) => m.type === 'takeover-ack')).toBe(false)
    expect(puts).toEqual([])
    expect(getWindowHold()?.role).toBe('contested')
  })
})

describe('三个窗口：A 在编辑，B、C 只读', () => {
  it('B 点「在这里编辑」：C 不替 A 回话，B 等到 A 存盘完成的 ack 才载入；只有 C 在场时走超时', async () => {
    await diskHasTheirs()
    enterContested('d_x') // 本窗口 = B
    __setTakeoverTimeoutForTests(400)
    // C 先来一条（C 是只读的）：本窗口作为「C」收到别人的请求不回话——上面那条用例钉了。
    // 这里钉请求方：A 的 ack 晚到（A 存盘要时间），B 必须等它，不能被别的东西提前放行
    let release!: () => void
    const aSaved = new Promise<void>((r) => (release = r))
    const origPost = channel.postMessage
    channel.postMessage = (d) => {
      origPost(d)
      const m = d as Msg
      if (m.type === 'takeover-request') {
        void aSaved.then(() => {
          // A 存盘完成：盘上换成 A 的最新版，然后才回 ack
          const next = emptyProject()
          next.canvases[0].objects = [text('theirs'), text('fromA')]
          autosave.set('d_x', JSON.stringify(next))
          listener?.({ data: { type: 'takeover-ack', docId: m.docId, tabId: 'tab-A', reqId: m.reqId, flushed: true } })
        })
      }
    }
    const done = takeOverHere()
    await new Promise((r) => setTimeout(r, 100))
    expect(getWindowHold()?.role, 'A 还没回：B 仍只读、还没载入').toBe('contested')
    expect(ids()).toEqual([])
    release()
    expect(await done).toBe(true)
    expect(ids(), '载入的是 A 存盘之后的版本').toEqual(['theirs', 'fromA'])
    channel.postMessage = origPost

    // 只有只读窗口在场（没人回话）：等满限时再接管
    await s().switchDocument(emptyProject(), 'd_x')
    enterContested('d_x')
    peer = null
    const t0 = Date.now()
    expect(await takeOverHere()).toBe(true)
    expect(Date.now() - t0).toBeGreaterThanOrEqual(350)
  })
})

describe('旧版标签页', () => {
  it('不认识的消息被忽略；没登记处理方时不回 ack（请求方按超时接管）', async () => {
    stopWindow()
    deliver({ type: 'takeover-request', docId: 'd_x', reqId: 'r5' })
    deliver({ type: 'something-new', docId: 'd_x' })
    await flushMicrotasks()
    expect(sent.some((m) => m.type === 'takeover-ack')).toBe(false)
    expect(getWindowHold()).toBeNull()
    stopWindow = startDocWindow()
  })
})

const bind = () => {
  setCurrentProjectId('pjA')
  setProjectFile({ projectId: 'pjA', name: '排版一', file: 'tavottofile/排版一.json', revision: 'r0', dirty: false })
  projectFiles.set('排版一', '{"orig":1}')
}

describe('启动恢复结束后，只能把排队的动作交给用户等的那次载入', () => {
  it.each(['before', 'reopen', 'between', 'roundtrip', 'beforeReady'] as const)('恢复门已开后换到别处（%s），不把旧编辑带过去', async timing => {
    const token = beginRestore(null)
    const next = () => s().switchDocument(emptyProject(), 'd_y')
    let switched: Promise<boolean> | undefined
    if (timing === 'between') deferUserEntry(() => { switched = next() })
    deferUserEntry(() => edit('wrong document'))
    const done = takeDeferredEntryOutcome()
    if (timing === 'beforeReady') {
      setCurrentProjectId('other')
      setCurrentProjectId(null)
    }
    expect(settleRestore(token, { state: 'ready', reason: 'restored' })).toBe(true)
    if (timing === 'before') switched = next()
    if (timing === 'reopen') switched = s().switchDocument(emptyProject(), 'd_x')
    if (timing === 'roundtrip') {
      setCurrentProjectId('other')
      setCurrentProjectId(null)
    }
    expect(await done).toBe('dropped')
    if (switched) expect(await switched).toBe(true)
    expect(ids()).toEqual([])
  })
})

describe('交接不能授权后来重开的同名排版', () => {
  function answerRequest() {
    const req = sent.filter(m => m.type === 'takeover-request').at(-1)
    expect(req?.docId).toBe('d_x')
    deliver({ type: 'takeover-ack', reqId: req!.reqId, docId: 'd_x', flushed: true })
  }

  async function reopenContested() {
    await s().switchDocument(emptyProject(), 'd_y')
    const reopened = emptyProject()
    reopened.canvases[0].objects = [text('reopened')]
    // 新窗口已经接到只读通知，安装完成前不应把自己的副本冲到磁盘。
    await s().switchDocument(reopened, 'd_x', undefined, { onInstalled: () => enterContested('d_x') })
  }

  it('等确认时项目换出又换回，旧队列不能随下一次合法交接执行', async () => {
    await diskHasTheirs()
    setCurrentProjectId('pjA')
    enterContested('d_x')
    deferUserEntry(() => edit('stale'))
    const stale = takeDeferredEntryOutcome()
    const done = takeOverHere()
    setCurrentProjectId('pjB')
    setCurrentProjectId('pjA')
    deferUserEntry(() => edit('fresh'))
    answerRequest()
    await done
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(true)
    expect(ids()).toEqual(['theirs', 'fresh'])
    expect(await stale).toBe('dropped')
  })

  it.each(['take', 'copy'] as const)('%s 等盘时同一文档重新收回了编辑权，旧决定失效', async choice => {
    await diskHasTheirs()
    if (choice === 'copy') bind()
    enterContested('d_x')
    let release!: () => void
    const gate = new Promise<void>(r => { release = r })
    const writing = new Promise<void>(r => {
      if (choice === 'take') {
        getGate = gate
        onRead = r
      } else {
        layoutGate = gate
        onPost = r
      }
    })
    const done = choice === 'take' ? takeOverHere() : saveCopyHere()
    if (choice === 'take') answerRequest()
    await writing
    setWindowHold(null)
    enterContested('d_x')
    const next = getWindowHold()
    release()
    expect(await done).toBe(false)
    expect(getWindowHold()).toBe(next)
    expect(s().documentId).toBe('d_x')
    expect(ids()).toEqual([])
  })

  it('设只读的同步订阅换了文档，旧挂起不能跟到下一次载入', async () => {
    let switched: Promise<boolean> | undefined
    const stopListening = useDocumentStore.subscribe(state => {
      if (state.windowHold?.role !== 'contested') return
      stopListening()
      switched = s().switchDocument(emptyProject(), 'd_y')
    })
    try {
      enterContested('d_x')
      expect(await switched).toBe(true)
      expect(getWindowHold()).toBeNull()
      expect(isAutosaveSuspendedFor('d_x')).toBe(false)
    } finally {
      stopListening()
    }
  })

  it('载入触发同步切换时，恢复提示与保存状态不能跟到下一份', async () => {
    await diskHasTheirs()
    edit('unsaved')
    enterContested('d_x')
    let switched: Promise<boolean> | undefined
    const stopListening = useDocumentStore.subscribe((after, before) => {
      if (before.loadSeq === after.loadSeq || after.documentId !== 'd_x') return
      stopListening()
      switched = s().switchDocument(emptyProject(), 'd_y')
      edit('new edit')
    })
    try {
      peer = { flushed: true }
      expect(await takeOverHere()).toBe(false)
      expect(await switched).toBe(true)
      expect(s().documentId).toBe('d_y')
      expect(ids()).toEqual(['new edit'])
      expect(s().docNotice).toBeNull()
      expect(JSON.parse(localStorage.getItem('tavotto.recovery.d_x')!).canvases[0].objects[0].id).toBe('unsaved')
    } finally {
      stopListening()
    }
  })

  it('接管失败留在同一次打开，动作随重试恰好执行一次', async () => {
    await diskHasTheirs()
    const saved = autosave.get('d_x')!
    autosave.delete('d_x')
    enterContested('d_x')
    const ran: string[] = []
    deferUserEntry(() => ran.push('first'))
    const first = takeDeferredEntryOutcome()
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(false)
    expect(getWindowHold()?.role).toBe('contested')
    expect(ran).toEqual([])
    autosave.set('d_x', saved)
    deferUserEntry(() => ran.push('second'))
    expect(await takeOverHere()).toBe(true)
    expect(await first).toBe('ran')
    expect(ran).toEqual(['first', 'second'])
    expect(ids()).toEqual(['theirs'])
  })

  it('副本重名时交接已被取代，不继续写下一份文件', async () => {
    bind()
    enterContested('d_x')
    projectFiles.set('新排版 副本', 'existing')
    onPost = () => {
      setWindowHold(null)
      enterContested('d_x')
    }
    expect(await saveCopyHere()).toBe(false)
    expect(posts).toEqual(['新排版 副本'])
    expect(projectFiles.get('新排版 副本')).toBe('existing')
    expect(s().documentId).toBe('d_x')
    expect(getWindowHold()?.role).toBe('contested')
  })

  it('旧分叉的重试按钮不能给当前排版另存一份', async () => {
    enterContested('d_x')
    beginRestore(null)
    try {
      expect(await saveCopyHere()).toBe(false)
    } finally {
      resetRestoreGateForTests()
    }
    const retry = useUiStore.getState().statusAction
    expect(retry).not.toBeNull()
    await reopenContested()
    const hold = getWindowHold()
    retry!.run()
    expect(getWindowHold()).toBe(hold)
    expect(s().documentId).toBe('d_x')
    expect(ids()).toEqual(['reopened'])
  })

  it('放开只读的同步订阅切换了排版，排队操作不能越过它', async () => {
    await diskHasTheirs()
    enterContested('d_x')
    deferUserEntry(() => edit('wrong document'))
    const pending = takeDeferredEntryOutcome()
    let switched: Promise<boolean> | undefined
    const stopListening = useDocumentStore.subscribe((after, before) => {
      if (!before.windowHold || after.windowHold) return
      stopListening()
      switched = s().switchDocument(emptyProject(), 'd_y')
    })
    try {
      peer = { flushed: true }
      await takeOverHere()
      expect(await switched).toBe(true)
      expect(ids()).toEqual([])
      expect(await pending).toBe('dropped')
    } finally {
      stopListening()
    }
  })

  it('旧请求等对面确认时换出又换回，不能解开新窗口或替它执行动作', async () => {
    await diskHasTheirs()
    enterContested('d_x')
    const done = takeOverHere()
    await reopenContested()
    const hold = getWindowHold()
    deferUserEntry(() => edit('later'))
    answerRequest()
    expect(await done).toBe(false)
    expect(getWindowHold()).toBe(hold)
    expect(ids()).toEqual(['reopened'])
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(true)
    expect(ids()).toEqual(['theirs', 'later'])
  })

  it('等确认时往返项目，即使文档 id 没变也不能替原项目发起重载', async () => {
    await diskHasTheirs()
    setCurrentProjectId('pjA')
    enterContested('d_x')
    const hold = getWindowHold()
    const done = takeOverHere()
    setCurrentProjectId('pjB')
    setCurrentProjectId('pjA')
    answerRequest()
    expect(await done).toBe(false)
    expect(getWindowHold()).toBe(hold)
    expect(ids()).toEqual([])
  })

  it.each(['take', 'copy'] as const)('等待 %s 时换出又换回，旧操作不放进新队列', async (choice) => {
    await diskHasTheirs()
    if (choice === 'copy') bind()
    enterContested('d_x')
    const ran: string[] = []
    deferUserEntry(() => { ran.push('stale'); edit('stale') })
    const stale = takeDeferredEntryOutcome()
    let unlock!: () => void
    const barrier = new Promise<void>(r => { unlock = r })
    let started!: () => void
    const writing = new Promise<void>(r => { started = r })
    if (choice === 'take') {
      getGate = barrier
      onRead = started
    } else {
      layoutGate = barrier
      onPost = started
    }
    const done = choice === 'take' ? takeOverHere() : saveCopyHere()
    if (choice === 'take') answerRequest()
    await writing
    await reopenContested()
    const hold = getWindowHold()
    deferUserEntry(() => { ran.push('fresh'); edit('fresh') })
    unlock()
    expect(await done).toBe(false)
    expect(getWindowHold()).toBe(hold)
    expect(ids()).toEqual(['reopened'])
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(true)
    expect(ran).toEqual(['fresh'])
    expect(ids()).toEqual(['theirs', 'fresh'])
    expect(await stale).toBe('dropped')
  })

  it('让出方写入结束不能把新载入已只读的窗口标成自己让出的那一份', async () => {
    edit('outgoing')
    let release!: () => void
    putGate = new Promise<void>(r => { release = r })
    const writing = new Promise<void>(r => { onPut = r })
    deliver({ type: 'takeover-request', docId: 'd_x', reqId: 'leave' })
    await writing
    await reopenContested()
    const hold = getWindowHold()
    release()
    await flushMicrotasks()
    expect(diskIds('d_x')).toEqual(['outgoing'])
    expect(sent.some(m => m.type === 'takeover-ack' && m.reqId === 'leave')).toBe(false)
    expect(getWindowHold()).toBe(hold)
    expect(getWindowHold()?.role).toBe('contested')
    expect(ids()).toEqual(['reopened'])
  })

  it.each(['take', 'copy'] as const)('交接 %s 后头一个排队操作换了文档，后一个不能改写新文档', async choice => {
    await diskHasTheirs()
    enterContested('d_x')
    let switched: Promise<boolean> | undefined
    deferUserEntry(() => { switched = s().switchDocument(emptyProject(), 'd_y') })
    deferUserEntry(() => edit('wrong document'))
    const second = takeDeferredEntryOutcome()
    peer = { flushed: true }
    expect(await (choice === 'take' ? takeOverHere() : saveCopyHere())).toBe(true)
    expect(await switched).toBe(true)
    expect(s().documentId).toBe('d_y')
    expect(ids()).toEqual([])
    expect(await second).toBe('dropped')
  })
})

describe('只读窗口里的保存（⌘S / 菜单 / 命令面板都走 runManualSave）', () => {
  it('不写项目文件、不说「写成了」；记住，选完（接管）再做', async () => {
    await diskHasTheirs()
    bind()
    enterContested('d_x')
    await runManualSave()
    await flushMicrotasks()
    expect(posts, '只读窗口绝不写项目文件').toEqual([])
    expect(projectFiles.get('排版一')).toBe('{"orig":1}')
    // 记住了：选完接着做（接管载入最新版之后保存，写的是最新版）
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(true)
    await flushMicrotasks()
    expect(posts).toEqual(['排版一'])
    expect(JSON.parse(projectFiles.get('排版一')!).canvases[0].objects.map((o: TextObject) => o.id)).toEqual(['theirs'])
  })

  it('硬闸：绕过入口直接写项目文件也不发请求', async () => {
    bind()
    enterContested('d_x')
    expect(await writeBoundProjectFile(captureSaveContext())).toBe(false)
    expect(posts).toEqual([])
  })
})

describe('让出时先收尾进行中的手势；只读期间落进内存的改动一定被保护', () => {
  it('收到接管请求：先结束进行中的手势，它的改动进这一次存盘', async () => {
    s().beginTxn(literal('拖动'))
    s().txnUpdate((d) => { d.objects.push(text('dragged')) })
    let ended = 0
    registerGesture(() => {
      ended += 1
      s().endTxn()
    })
    deliver({ type: 'takeover-request', docId: 'd_x', reqId: 'g1' })
    await flushMicrotasks()
    expect(ended, '让出前手势被收尾').toBe(1)
    expect(diskIds('d_x')).toEqual(['dragged'])
    expect(sent.find((m) => m.type === 'takeover-ack')).toMatchObject({ flushed: true })
  })

  it('进入只读时先结束进行中的手势', () => {
    let finished = 0
    registerGesture(() => { finished += 1 })
    enterContested('d_x')
    expect(finished).toBe(1)
  })

  it('只读期间事务收尾把改动落进了内存：接管时仍当「自己的改动」保护进恢复副本', async () => {
    await diskHasTheirs()
    s().beginTxn(literal('拖动'))
    s().txnUpdate((d) => { d.objects.push(text('late')) })
    // 模拟手势没被收尾就进了只读（事务还开着）
    const { setWindowHold } = await import('./documentStore')
    setWindowHold({ role: 'contested', docId: 'd_x' })
    s().endTxn()
    expect(ids()).toContain('late')
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(true)
    expect(ids()).toEqual(['theirs'])
    expect(s().docNotice?.kind, '落进内存的改动没有静默消失').toBe('recovery')
  })

  it('内存被改而 dirty 没置位（绕过门的写入）：接管只认内容摘要也要保护', async () => {
    await diskHasTheirs()
    enterContested('d_x')
    const doc = s().doc
    useDocumentStore.setState({ doc: { ...doc, objects: [...doc.objects, text('sneaky')] } })
    expect(s().dirty).toBe(false)
    expect(holdContentChanged()).toBe(true)
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(true)
    expect(s().docNotice?.kind).toBe('recovery')
  })

  it('内存没被改：接管不摆「未恢复的编辑」', async () => {
    await diskHasTheirs()
    enterContested('d_x')
    expect(holdContentChanged()).toBe(false)
    peer = { flushed: true }
    await takeOverHere()
    expect(s().docNotice).toBeNull()
  })
})

describe('接管 / 分叉等待期间新记住的动作不丢', () => {
  it('接管：载入最新版的等待期间又动手，放开之后按先后顺序都执行', async () => {
    await diskHasTheirs()
    enterContested('d_x')
    const order: string[] = []
    deferUserEntry(() => order.push('first'))
    let release!: () => void
    getGate = new Promise<void>((r) => (release = r))
    peer = { flushed: true }
    const done = takeOverHere()
    await new Promise((r) => setTimeout(r, 60)) // ack 回来了，正卡在读盘上（first 已被取走）
    deferUserEntry(() => order.push('second')) // 等待期间进来的
    release()
    expect(await done).toBe(true)
    expect(order).toEqual(['first', 'second'])
    expect(useUiStore.getState().status?.key ?? '').not.toBe('docWindow.entryDropped')
  })

  it('存成副本（要写项目文件）：等待期间又动手，换文档之前被取走、落进副本', async () => {
    bind()
    enterContested('d_x')
    let release!: () => void
    layoutGate = new Promise<void>((r) => (release = r))
    const ran: string[] = []
    const done = saveCopyHere()
    deferUserEntry(() => ran.push(s().documentId))
    release()
    expect(await done).toBe(true)
    expect(ran).toEqual([s().documentId])
    expect(s().documentId).not.toBe('d_x')
  })
})

describe('存成副本没成也要说', () => {
  it('写的途中切走了（文件已写进项目）：说一句并点名文件', async () => {
    bind()
    enterContested('d_x')
    let release!: () => void
    layoutGate = new Promise<void>((r) => (release = r))
    const done = saveCopyHere()
    await vi.waitFor(() => expect(posts).toHaveLength(1))
    await s().switchDocument(emptyProject(), 'd_y')
    release()
    expect(await done).toBe(false)
    const st = useUiStore.getState()
    expect(st.status?.key).toBe('fork.switched')
    expect(JSON.stringify(st.status)).toContain('tavottofile/新排版 副本.json')
  })

  it('还没准备好（busy）：一句话 + 能走通的出口，不静默', async () => {
    enterContested('d_x')
    beginRestore(null)
    expect(await saveCopyHere()).toBe(false)
    const st = useUiStore.getState()
    expect(st.statusTone).toBe('error')
    expect(st.status?.key).toBe('fork.failed')
    expect(st.statusAction).not.toBeNull()
    resetRestoreGateForTests()
  })
})

describe('分叉期间原排版的本机槽位不被写', () => {
  it('写项目文件那段 await 里的防抖自动保存不写原 id；写失败后接回自动保存', async () => {
    bind()
    edit('mine')
    let release!: () => void
    layoutGate = new Promise<void>((r) => (release = r))
    puts.length = 0
    const done = saveCopyHere()
    edit('during') // 写文件的 await 里又改了一笔，防抖计时器会排上
    await new Promise((r) => setTimeout(r, 1300)) // 过了 1s 防抖
    expect(puts.filter((id) => id === 'd_x'), '原排版没被自动保存写').toEqual([])
    expect(localStorage.getItem('tavotto.autosave.d_x')).toBeNull()
    release()
    await done
  })
})

describe('让出时存盘失败：拿回来编辑不丢改动（Codex #1870 P1-a）', () => {
  it('持有方存盘失败后被接管，再「拿回来编辑」：没存下的改动进恢复槽位、能找回', async () => {
    await diskHasTheirs()
    edit('mine')
    putStatus = 500
    deliver({ type: 'takeover-request', docId: 'd_x', reqId: 'p1' })
    await flushMicrotasks()
    expect(sent.find((m) => m.type === 'takeover-ack')).toMatchObject({ flushed: false })
    expect(getWindowHold()).toMatchObject({ role: 'yielded', unsaved: true })
    // `dirty` 在排队写盘时就被清了：它不是「已落盘」的证据
    expect(s().dirty).toBe(false)

    putStatus = 200
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(true)
    expect(ids()).toEqual(['theirs'])
    const notice = s().docNotice
    expect(notice?.kind, '没存下的改动不能被载入最新版静默换掉').toBe('recovery')
    expect(notice && notice.kind === 'recovery' ? notice.summary.objects : -1).toBe(1)
  })

  it('保存状态卡在冲突：接管同样保护内存里这份', async () => {
    await diskHasTheirs()
    edit('mine')
    enterContested('d_x')
    useDocumentStore.setState({ saveState: 'conflict' })
    peer = { flushed: true }
    expect(await takeOverHere()).toBe(true)
    expect(s().docNotice?.kind).toBe('recovery')
  })
})

describe('读盘期间切了排版 / 项目：响应不装进新上下文（Codex #1870 P1-b）', () => {
  it('切了排版：新排版不被覆盖，记住的动作没执行，不清别人的编辑权', async () => {
    await diskHasTheirs()
    enterContested('d_x')
    let ran = 0
    deferUserEntry(() => { ran += 1 })
    let release!: () => void
    getGate = new Promise<void>((r) => (release = r))
    peer = { flushed: true }
    const done = takeOverHere()
    await new Promise((r) => setTimeout(r, 60)) // ack 已回，卡在读盘上
    const other = emptyProject()
    other.canvases[0].objects = [text('otherDoc')]
    await s().switchDocument(other, 'd_y')
    release()
    expect(await done).toBe(false)
    expect(s().documentId).toBe('d_y')
    expect(ids(), '新排版没被旧响应覆盖').toEqual(['otherDoc'])
    expect(ran, '对旧排版说的动作没执行').toBe(0)
    expect(getWindowHold()).toBeNull()
    expect(useUiStore.getState().statusTone).not.toBe('error')
  })

  it('切了项目：响应不落进去，动作丢掉，不报「读不回来」', async () => {
    await diskHasTheirs()
    setCurrentProjectId('pjA')
    enterContested('d_x')
    let ran = 0
    deferUserEntry(() => { ran += 1 })
    let release!: () => void
    getGate = new Promise<void>((r) => (release = r))
    peer = { flushed: true }
    const done = takeOverHere()
    await new Promise((r) => setTimeout(r, 60))
    setCurrentProjectId('pjB')
    release()
    expect(await done).toBe(false)
    expect(ids(), '旧项目的响应没装进来').toEqual([])
    expect(ran).toBe(0)
    expect(useUiStore.getState().statusTone).not.toBe('error')
    setCurrentProjectId(null)
  })
})
