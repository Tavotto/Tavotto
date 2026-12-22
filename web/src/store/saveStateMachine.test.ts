/**
 * 保存状态机、外部修改冲突、崩溃恢复（Prompt 03 / R-06 / R-08）。
 *
 * 与 `documentStore.test.ts` 的分工：那一份看的是**队列与基线**（谁先写、
 * 带什么基线、兜底副本清不清）；这一份看的是**用户看到的状态**——保存走到
 * 哪一步、卡住的时候卡的是什么、恢复副本什么时候出现、裁决之后落到哪。
 *
 * 全部用可控的假磁盘 + 手动 gate，**没有一处 sleep 等状态自己变**。
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import { emptyProject } from '@/types/document'
import type { ProjectDocument, TextObject } from '@/types/document'
import {
  discardLocalCopy,
  dismissDocNotice,
  flushAutosave,
  hasUnsavedWork,
  overwriteDisk,
  onDocumentPersisted,
  probeDocument,
  acceptProbe,
  readAutosaveDoc,
  recoverLocalCopy,
  reloadFromDisk,
  restoreSession,
  saveNow,
  startAutosave,
  isAutosaveSuspendedFor,
  resumeAutosave,
  suspendAutosaveFor,
  useDocumentStore,
} from './documentStore'
import { resetRestoreStateForTests } from './documentRestore'

const text = (id: string, t: string): TextObject => ({
  id, type: 'text', text: t, sizePt: 9, bold: false,
  color: '#000', align: 'left', x: 0, y: 0, w: 20, h: 8,
})

const s = () => useDocumentStore.getState()
/**
 * 把在途的微任务放干净。**用微任务而不是 `setTimeout`**：其中一个用例要在
 * 假时钟下走完整条 dirty→saving→saved→clean，而假时钟下 `setTimeout(0)` 不会
 * 自己到期——那样等的不是"异步跑完了"，是"这个用例挂住了"。
 * 假磁盘全是立刻 resolve 的 Promise，微任务足够。
 */
const tick = async () => {
  for (let i = 0; i < 12; i++) await Promise.resolve()
}
const slotKey = (id: string) => `tavotto.autosave.${id}`
const recoveryKey = (id: string) => `tavotto.recovery.${id}`

/* --------------------------- 假磁盘 --------------------------- */

/** 一份文档在假磁盘上的样子；`rev` 由内容现算，与真后端的 sha256 同义不同法 */
const disk = new Map<string, string>()
const revOf = (body: string) => `r${body.length}:${body.slice(0, 12).replace(/\W/g, '')}`

/** 下一次 PUT 的处置：正常写 / 409 外部修改 / 409 陈旧写 / 500 IO 失败 */
let putMode: 'ok' | 'external' | 'stale' | 'io' = 'ok'
/** PUT 的门：非空时 PUT 挂起，releasePuts() 放行 */
let gatePuts = false
const gates: (() => void)[] = []
const gateWaiters: (() => void)[] = []
let responseMicrotasks = 0
const nextHeldPut = () => new Promise<void>((resolve) => gateWaiters.push(resolve))
const puts: { id: string; rev: string | null; base: string | null }[] = []

const fakeFetch = (async (url: unknown, init?: RequestInit) => {
  const raw = String(url)
  const m = raw.match(/\/api\/autosave\/([^/?]+)/)
  if (!m) return new Response('{}', { status: 404 })
  const id = decodeURIComponent(m[1])
  const q = new URL(raw, 'http://t').searchParams

  if (raw.includes('/summary')) {
    const v = disk.get(id)
    if (!v) return new Response('{}', { status: 404 })
    const parsed = JSON.parse(v) as ProjectDocument
    return new Response(
      JSON.stringify({
        schema: parsed.schema, canvases: parsed.canvases.length,
        objects: parsed.canvases.reduce((n, c) => n + c.objects.length, 0),
        updatedAt: parsed.updatedAt, mtime: parsed.updatedAt,
        name: parsed.project.name, revision: revOf(v),
      }),
      { status: 200 },
    )
  }
  if (init?.method === 'PUT') {
    const body = String(init.body)
    puts.push({ id, rev: q.get('base_revision'), base: q.get('base') })
    if (gatePuts) await new Promise<void>((r) => {
      gates.push(r)
      gateWaiters.shift()?.()
    })
    for (let i = 0; i < responseMicrotasks; i++) await Promise.resolve()
    if (putMode === 'io') return new Response('{"error":"disk full"}', { status: 500 })
    // `stale_write` 比的是 updatedAt，**body 里没有磁盘修订号也没有摘要**
    if (putMode === 'stale') {
      return new Response(JSON.stringify({ code: 'stale_write', theirs: 999 }), { status: 409 })
    }
    if (putMode === 'external') {
      const v = disk.get(id)
      return new Response(
        JSON.stringify({
          code: 'external_change',
          revision: v ? revOf(v) : null,
          summary: v
            ? { schema: 3, canvases: 1, objects: 7, updatedAt: 999, mtime: 999,
                name: 'theirs', revision: revOf(v) }
            : null,
        }),
        { status: 409 },
      )
    }
    disk.set(id, body)
    return new Response(
      JSON.stringify({ ok: true, saved_at: 1234, revision: revOf(body) }),
      { status: 200 },
    )
  }
  if (init?.method === 'DELETE') {
    disk.delete(id)
    return new Response('{"ok":true}', { status: 200 })
  }
  const v = disk.get(id)
  return new Response(v ?? '{}', {
    status: v ? 200 : 404,
    headers: v ? { 'X-Tavotto-Revision': revOf(v) } : undefined,
  })
}) as typeof fetch

const releasePuts = async () => {
  while (gates.length) {
    gates.shift()!()
    await tick()
  }
  await tick()
}

/** 有内容的一份项目文档（空文档不落盘） */
const seeded = (updatedAt: number, name = 'proj', objects = 1): ProjectDocument => {
  const pd = emptyProject()
  pd.project.name = name
  pd.canvases[0].objects = Array.from({ length: objects }, (_, i) => text(`t${i}`, 'x'))
  pd.updatedAt = updatedAt
  return pd
}

let stopAutosave: (() => void) | null = null

beforeEach(async () => {
  globalThis.fetch = fakeFetch
  disk.clear()
  puts.length = 0
  gates.length = 0
  gateWaiters.length = 0
  responseMicrotasks = 0
  gatePuts = false
  putMode = 'ok'
  localStorage.clear()
  // 每个用例都是又一次全新启动：恢复门回初值（真实的全新启动是模块重新求值）
  resetRestoreStateForTests()
  await s().switchDocument(emptyProject(), 'd_reset')
  await tick()
  disk.clear()
  localStorage.clear()
  puts.length = 0
  // 订阅一直开着：`dirty` 是由它置上的，不是 `commit()` 自己置的。
  // 只在个别用例里开的话，"保存期间继续编辑"那条会因为根本没人把 dirty
  // 置上而恒绿——它守的正是那一位。
  stopAutosave = startAutosave()
})

afterEach(async () => {
  await releasePuts()
  stopAutosave?.()
  stopAutosave = null
  vi.useRealTimers()
})

describe('保存状态机', () => {
  it.each([10001, 10000, 9999])(
    '旧 PUT 完成时保留更新内容的本机副本（新副本时间戳 %s，#646）',
    async (nextTimestamp) => {
      await s().switchDocument(seeded(1), 'd_copy_race')
      await saveNow()
      const clock = vi.spyOn(Date, 'now').mockReturnValue(10000)
      try {
        gatePuts = true
        responseMicrotasks = 200 // HTTP 收尾可以经过任意多个异步任务，不能猜微任务轮数。
        const firstHeld = nextHeldPut()
        s().commit(literal('第一笔'), (d) => {
          d.objects.push(text('n1', 'A'))
        })
        flushAutosave()
        await firstHeld
        expect(gates).toHaveLength(1)
        const firstCopy = localStorage.getItem(slotKey('d_copy_race'))!

        clock.mockReturnValue(nextTimestamp)
        s().commit(literal('第二笔'), (d) => {
          d.objects.push(text('n2', 'B'))
        })
        flushAutosave()
        const nextCopy = localStorage.getItem(slotKey('d_copy_race'))!
        expect(nextCopy).not.toBe(firstCopy)

        // 只放行旧 PUT：更新的一版仍由第二道 gate 扣住，不依赖计时器。
        const secondHeld = nextHeldPut()
        gates.shift()!()
        await secondHeld
        expect(disk.get('d_copy_race')).toBe(firstCopy)
        expect(gates).toHaveLength(1)
        expect(localStorage.getItem(slotKey('d_copy_race'))).toBe(nextCopy)
        expect(puts.at(-1)?.base).toBe('10000')
        expect(puts.at(-1)?.rev).toBe(revOf(firstCopy))

        const written = new Promise<void>((resolve) => {
          const stop = onDocumentPersisted((id) => {
            if (id !== 'd_copy_race') return
            stop()
            resolve()
          })
        })
        gates.shift()!()
        await written
        expect(disk.get('d_copy_race')).toBe(nextCopy)
        expect(localStorage.getItem(slotKey('d_copy_race'))).toBeNull()
      } finally {
        responseMicrotasks = 0
        clock.mockRestore()
      }
    },
  )

  it('编辑 → dirty → saving → saved → clean（saved 是短暂反馈态）', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    await s().switchDocument(seeded(1), 'd_sm')
    await vi.advanceTimersByTimeAsync(50)
    expect(s().saveState).toBe('saved')

    s().commit(literal('改一笔'), (d) => {
      d.objects.push(text('n1', 'A'))
    })
    expect(s().saveState).toBe('dirty')

    gatePuts = true
    await vi.advanceTimersByTimeAsync(1200) // 防抖窗口过去
    await vi.advanceTimersByTimeAsync(0)
    expect(s().saveState).toBe('saving')

    gatePuts = false
    await releasePuts()
    expect(s().saveState).toBe('saved')
    expect(s().lastPersisted).toBe(1234) // 磁盘回的 saved_at，不是本机时钟

    await vi.advanceTimersByTimeAsync(2000)
    expect(s().saveState).toBe('clean')
  })

  it('保存期间继续编辑：写成功后仍是 dirty，绝不显示成已保存', async () => {
    await s().switchDocument(seeded(1), 'd_during')
    await tick()
    gatePuts = true
    s().commit(literal('第一笔'), (d) => {
      d.objects.push(text('n1', 'A'))
    })
    flushAutosave()
    await tick()
    expect(s().saveState).toBe('saving')

    // 快照已经发出去了，这一笔不在里面
    s().commit(literal('保存期间又改了一笔'), (d) => {
      d.objects.push(text('n2', 'B'))
    })
    gatePuts = false
    await releasePuts()
    expect(s().dirty).toBe(true)
    expect(s().saveState).toBe('dirty')
  })

  it('写盘失败 → save_error，内存与本机副本都留着，重试能救回来', async () => {
    await s().switchDocument(seeded(1), 'd_err')
    await tick()
    putMode = 'io'
    s().commit(literal('改一笔'), (d) => {
      d.objects.push(text('n1', 'A'))
    })
    expect(await saveNow()).toBe('save_error')
    expect(s().saveState).toBe('save_error')
    expect(localStorage.getItem(slotKey('d_err'))).not.toBeNull()

    putMode = 'ok'
    expect(await saveNow()).toBe('saved')
    expect(JSON.parse(disk.get('d_err')!).canvases[0].objects).toHaveLength(2)
  })

  it('hasUnsavedWork 只对真有未落盘工作的四个状态为真', () => {
    expect(['dirty', 'saving', 'save_error', 'conflict'].every(
      (v) => hasUnsavedWork(v as never))).toBe(true)
    expect(['clean', 'saved'].some((v) => hasUnsavedWork(v as never))).toBe(false)
  })
})

describe('挂起自动保存（教程重置窗口）', () => {
  it('挂起中：编辑不排防抖、flush 回 skipped、一个 PUT 都没有；switchDocument 之后恢复', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    await s().switchDocument(seeded(1), 'd_susp')
    await vi.advanceTimersByTimeAsync(50)
    puts.length = 0
    suspendAutosaveFor('d_susp')
    expect(isAutosaveSuspendedFor('d_susp')).toBe(true)
    s().commit(literal('拖了一下'), (d) => {
      d.objects.push(text('n1', 'A'))
    })
    await vi.advanceTimersByTimeAsync(3000)
    expect(flushAutosave()).toBe('skipped')
    expect(puts).toEqual([])
    // 换文档 = 挂起结束：新文档照常自动保存
    await s().switchDocument(seeded(2), 'd_after')
    expect(isAutosaveSuspendedFor('d_susp')).toBe(false)
    s().commit(literal('新文档改一笔'), (d) => {
      d.objects.push(text('n2', 'B'))
    })
    await vi.advanceTimersByTimeAsync(1200)
    await vi.advanceTimersByTimeAsync(0)
    // 切换时的那次落盘 + 编辑的那次防抖：都只写新文档，旧的那格一个字节没有
    expect(puts.length).toBeGreaterThan(0)
    expect(puts.every((p) => p.id === 'd_after')).toBe(true)
  })

  it('resumeAutosave 接回来：重置没做成时防抖照常写', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    await s().switchDocument(seeded(1), 'd_resume')
    await vi.advanceTimersByTimeAsync(50)
    puts.length = 0
    suspendAutosaveFor('d_resume')
    resumeAutosave()
    s().commit(literal('改一笔'), (d) => {
      d.objects.push(text('n1', 'A'))
    })
    await vi.advanceTimersByTimeAsync(1200)
    await vi.advanceTimersByTimeAsync(0)
    expect(puts.map((p) => p.id)).toEqual(['d_resume'])
  })
})

describe('手动保存（⌘S）', () => {
  it('saveNow 等到磁盘真的写完才返回', async () => {
    await s().switchDocument(seeded(1), 'd_manual')
    await tick()
    s().commit(literal('改一笔'), (d) => {
      d.objects.push(text('n1', 'A'))
    })
    const state = await saveNow()
    expect(state).toBe('saved')
    // 返回的那一刻磁盘上就是这一版——不是"排进队列了"
    expect(JSON.parse(disk.get('d_manual')!).canvases[0].objects).toHaveLength(2)
  })

  it('连按多次合并成一次写入，不并发覆盖', async () => {
    await s().switchDocument(seeded(1), 'd_multi')
    await tick()
    puts.length = 0
    gatePuts = true
    s().commit(literal('改一笔'), (d) => {
      d.objects.push(text('n1', 'A'))
    })
    const runs = [saveNow(), saveNow(), saveNow()]
    await tick()
    gatePuts = false
    await releasePuts()
    const states = await Promise.all(runs)
    expect(states.every((x) => x === 'saved' || x === 'clean')).toBe(true)
    // 三次调用最多一次在途 + 一次排队合并，绝不是三次并发 PUT
    expect(puts.length).toBeLessThanOrEqual(2)
  })

  it('空文档没什么可存：直接 clean，不产生 PUT', async () => {
    await s().switchDocument(emptyProject(), 'd_empty')
    await tick()
    puts.length = 0
    expect(await saveNow()).toBe('clean')
    expect(puts).toHaveLength(0)
  })
})

describe('外部修改冲突（R-08）', () => {
  const enterConflict = async () => {
    await s().switchDocument(seeded(1), 'd_conf')
    await tick()
    disk.set('d_conf', JSON.stringify(seeded(999, 'theirs', 7)))
    putMode = 'external'
    s().commit(literal('本窗口改一笔'), (d) => {
      d.objects.push(text('n1', 'A'))
    })
    await saveNow()
  }

  it('首次探测发现别人的版本时，切走前排队的同一文档也不能覆盖它', async () => {
    const id = 'd_probe_away'
    const other = JSON.stringify(seeded(999, '磁盘未确认的版本', 7))
    disk.set(id, other)
    let release!: () => void
    const hold = new Promise<void>((resolve) => { release = resolve })
    let signal!: () => void
    const seeingSummary = new Promise<void>((resolve) => { signal = resolve })
    globalThis.fetch = async (url, init) => {
      if (String(url).includes('/' + id + '/summary')) {
        signal()
        await hold
      }
      return fakeFetch(url, init)
    }
    try {
      await s().switchDocument(seeded(1, '我的版本'), id)
      await seeingSummary
      s().commit(literal('探测期间继续编辑'), (d) => {
        d.objects.push(text('unsaved', '最后一笔'))
      })
      await s().switchDocument(seeded(2, '另一份排版'), 'd_probe_next')
      expect(localStorage.getItem(slotKey(id))).toContain('最后一笔')
    } finally {
      release()
    }
    expect(await saveNow()).toBe('saved')
    expect.soft(puts.filter((p) => p.id === id)).toEqual([])
    expect.soft(disk.get(id) === other).toBe(true)
    expect(localStorage.getItem(slotKey(id))).toContain('最后一笔')
    expect(JSON.parse(disk.get('d_probe_next')!).project.name).toBe('另一份排版')
  })

  it('409 external_change → conflict，磁盘不被覆盖，摘要带上"那边是什么"', async () => {
    await enterConflict()
    expect(s().saveState).toBe('conflict')
    expect(s().saveIssue).toMatchObject({ kind: 'external', docId: 'd_conf' })
    expect(s().saveIssue!.disk).toMatchObject({ objects: 7, name: 'theirs' })
    expect(JSON.parse(disk.get('d_conf')!).project.name).toBe('theirs')
    expect(localStorage.getItem(slotKey('d_conf'))).not.toBeNull()
  })

  it('冲突期间的自动保存只写本机副本，一次都不再撞磁盘', async () => {
    await enterConflict()
    puts.length = 0
    s().commit(literal('冲突期间再改'), (d) => {
      d.objects.push(text('n2', 'B'))
    })
    flushAutosave()
    await tick()
    expect(puts).toHaveLength(0)
    expect(s().saveState).toBe('conflict')
    expect(JSON.parse(localStorage.getItem(slotKey('d_conf'))!).canvases[0].objects)
      .toHaveLength(3)
  })

  it('重新加载：磁盘那份进内存，**刚才的内存版本变成可恢复的副本**', async () => {
    await enterConflict()
    putMode = 'ok'
    expect(await reloadFromDisk()).toBe(true)
    expect(s().projectMeta.name).toBe('theirs')
    expect(s().doc.objects).toHaveLength(7)
    expect(s().saveState).toBe('clean')
    // 「重新加载」不是一个会丢东西的按钮
    expect(s().docNotice).toMatchObject({ kind: 'recovery', docId: 'd_conf' })
    expect(localStorage.getItem(recoveryKey('d_conf'))).not.toBeNull()
  })

  it('本机事务的回执只加载指定修订，且不会把旧内存版本先写回去', async () => {
    await s().switchDocument(seeded(1, 'before'), 'd_source_style')
    await saveNow()
    puts.length = 0
    const updated = JSON.stringify(seeded(2, 'committed'))
    disk.set('d_source_style', updated)

    const opts = { keepMine: false, expectedRevision: revOf(updated) }
    expect(await reloadFromDisk({ ...opts, expectedRevision: 'another revision' })).toBe(false)
    expect(await reloadFromDisk({ ...opts, canInstall: () => false })).toBe(false)
    expect(s().projectMeta.name).toBe('before')

    expect(await reloadFromDisk(opts)).toBe(true)
    expect(s().projectMeta.name).toBe('committed')
    expect(puts).toHaveLength(0)
    expect(disk.get('d_source_style')).toBe(updated)
  })

  it('A 切到 B 再重开 A，旧请求迟到的 409 不能阻止新一轮保存', async () => {
    const id = 'd_return_to_same_id'
    await s().switchDocument(seeded(1, '第一次载入'), id)
    await saveNow()
    let release!: () => void
    const hold = new Promise<void>((resolve) => { release = resolve })
    let signal!: () => void
    const sending = new Promise<void>((resolve) => { signal = resolve })
    const stale = disk.get(id)!
    globalThis.fetch = async (url, init) => {
      if (init?.method === 'PUT' && String(url).includes('/' + id + '?')) {
        globalThis.fetch = fakeFetch
        signal()
        await hold
        return new Response(JSON.stringify({ code: 'external_change', revision: revOf(disk.get(id)!) }), { status: 409 })
      }
      return fakeFetch(url, init)
    }
    s().commit(literal('离开前'), (d) => { d.objects.push(text('before', 'A1')) })
    const old = saveNow()
    try {
      await sending
      await s().switchDocument(emptyProject(), 'd_between')
      const external = JSON.stringify(seeded(200, '已明确重开的新版本', 4))
      expect(revOf(external)).not.toBe(revOf(stale))
      disk.set(id, external)
      const { doc } = await readAutosaveDoc(id)
      await s().switchDocument(doc!, id)
      s().commit(literal('重开后'), (d) => { d.objects.push(text('after', 'A2')) })
      flushAutosave()
      puts.length = 0
    } finally {
      release()
    }
    await old
    expect(puts.map((p) => p.id)).toEqual([id])
    expect(s().saveState).toBe('saved')
    expect(s().saveIssue).toBeNull()
    const restored = JSON.parse(disk.get(id)!) as ProjectDocument
    const ids = restored.canvases[0].objects.map((o) => o.id)
    expect(ids).toContain('after')
    expect(ids).not.toContain('before')
  })

  it('补读覆盖基线期间切走，不能替新文档解除冲突并发起保存', async () => {
    const id = 'd_while_confirming'
    await s().switchDocument(seeded(1), id)
    await saveNow()
    putMode = 'stale'
    s().commit(literal('我的改动'), (d) => { d.objects.push(text('mine', 'M')) })
    expect(await saveNow()).toBe('conflict')
    expect(s().saveIssue?.disk?.revision).toBeFalsy()
    let release!: () => void
    const hold = new Promise<void>((resolve) => { release = resolve })
    let asked = false
    globalThis.fetch = async (url, init) => {
      if (String(url).includes('/' + id + '/summary')) {
        asked = true
        await hold
      }
      return fakeFetch(url, init)
    }
    const old = overwriteDisk()
    const next = 'd_after_confirming'
    try {
      expect(asked).toBe(true)
      disk.set(next, JSON.stringify(seeded(200, 'B 的原稿')))
      await s().switchDocument(seeded(2, 'B 的本机稿'), next)
      expect(await saveNow()).toBe('conflict')
      expect(s().saveIssue?.docId).toBe(next)
      putMode = 'ok'
      puts.length = 0
    } finally {
      release()
    }
    await old
    expect(puts).toEqual([])
    expect(s().saveState).toBe('conflict')
    expect(s().saveIssue?.docId).toBe(next)
    expect(JSON.parse(disk.get(next)!).project.name).toBe('B 的原稿')
    expect(localStorage.getItem(slotKey(next))).toContain('B 的本机稿')
  })

  it('明确覆盖：拿 409 里回的 hash 当基线写过去，**不是关掉校验**', async () => {
    await enterConflict()
    putMode = 'ok'
    puts.length = 0
    expect(await overwriteDisk()).toBe('saved')
    expect(puts[0].rev).toBe(revOf(JSON.stringify(seeded(999, 'theirs', 7))))
    expect(JSON.parse(disk.get('d_conf')!).project.name).toBe('proj')

    // 覆盖之后校验仍然生效：再来一次外部修改照样挡下
    putMode = 'external'
    s().commit(literal('再改一笔'), (d) => {
      d.objects.push(text('n3', 'C'))
    })
    await saveNow()
    expect(s().saveState).toBe('conflict')
  })

  it('读到了却没有修订号：说不出所以然，**不猜成「磁盘上没有」**', async () => {
    // 旧后端 / 代理把响应头吃了。这时若图省事记成 `absent`，一个明明存在的
    // 文件就被记成「不存在」，下一次写入必然 409——判据把自己锁死，而用户
    // 看到的是一个永远存不上的文档。
    const noHeader = (async (url: unknown, init?: RequestInit) => {
      if (String(url).includes('/api/autosave/') && init?.method !== 'PUT'
          && !String(url).includes('/summary')) {
        const v = disk.get('d_norev')
        return new Response(v ?? '{}', { status: v ? 200 : 404 }) // 没有 X-Tavotto-Revision
      }
      return fakeFetch(url as RequestInfo, init)
    }) as typeof fetch

    disk.set('d_norev', JSON.stringify(seeded(100, 'main', 2)))
    globalThis.fetch = noHeader
    const { doc } = await readAutosaveDoc('d_norev')
    expect(doc!.project.name).toBe('main')

    puts.length = 0
    await s().switchDocument(doc!, 'd_norev')
    await saveNow()
    globalThis.fetch = fakeFetch
    // 读之后的**第一次**写：带不出 hash 就不带，退回 updatedAt 那条判据。
    // 不是带 `absent`（那会被后端当成"你以为没有文件但有" → 409），
    // 也不是当作"没确认过"（那会再探一次、探到一份"没读过的" → 冲突）。
    // 两条捷径都会把这份文档锁成永远存不上。
    expect(puts[0].rev).toBeNull()
    expect(puts[0].base).toBe('100') // updatedAt 基线照常带上
    expect(s().saveState).toBe('saved')
  })

  it('没有修订号时「覆盖」也只要点一次：去补一个基线，而不是再弹一次框', async () => {
    // 拿不到 hash（旧后端 / 代理吃掉响应头）→ 写入退回 updatedAt 判据 →
    // 撞上 `stale_write`，而那条 409 **不带磁盘修订号**。
    // 以前「覆盖」在这里只是把 diskRevision 删掉，于是下一次写之前的确认
    // 又探到一份「我从没读过的文档」→ 再来一次冲突：按钮写着「覆盖」，
    // 实际效果是**原样再弹一次同一个框**。
    const noHeader = (async (url: unknown, init?: RequestInit) => {
      if (String(url).includes('/api/autosave/') && init?.method !== 'PUT'
          && !String(url).includes('/summary')) {
        const v = disk.get('d_stale')
        return new Response(v ?? '{}', { status: v ? 200 : 404 }) // 没有 X-Tavotto-Revision
      }
      return fakeFetch(url as RequestInfo, init)
    }) as typeof fetch

    disk.set('d_stale', JSON.stringify(seeded(100, 'theirs', 3)))
    globalThis.fetch = noHeader
    const { doc } = await readAutosaveDoc('d_stale')
    await s().switchDocument(doc!, 'd_stale')

    putMode = 'stale'
    s().commit(literal('我的改动'), (d) => {
      d.objects.push(text('mine', 'M'))
    })
    await saveNow()
    expect(s().saveState).toBe('conflict')

    putMode = 'ok'
    puts.length = 0
    const onDisk = disk.get('d_stale')!
    expect(await overwriteDisk()).toBe('saved') // **一次**，不是"再弹一次框"
    // 基线是去摘要那里补来的、磁盘上那份的真 hash——不是空着（那等于此后
    // 每一次写都不再校验，按一次「覆盖」把外部修改检测永久关掉）
    expect(puts[0].rev).toBe(revOf(onDisk))
    // 我的那笔改动真的落到磁盘上了
    const saved = JSON.parse(disk.get('d_stale')!) as ProjectDocument
    expect(saved.canvases[0].objects.some((o) => o.id === 'mine')).toBe(true)
    globalThis.fetch = fakeFetch
  })

  it('从没读过磁盘就写：先确认，发现有一份没读过的 → 冲突而不是覆盖', async () => {
    // 另一个进程刚在这个 id 上写了一份，本窗口从没读过它
    disk.set('d_unseen', JSON.stringify(seeded(500, 'someone-else', 4)))
    await s().switchDocument(seeded(1), 'd_unseen')
    await tick()
    await tick()
    expect(s().saveState).toBe('conflict')
    expect(JSON.parse(disk.get('d_unseen')!).project.name).toBe('someone-else')
  })
})

describe('崩溃恢复', () => {
  it('legacy schema2 comparison: identical stored bytes are redundant before migration', async () => {
    const legacy = { schema: 2, name: 'Legacy Figure', page: { w: 80, h: 60 }, objects: [text('legacy_t', 'same')], guides: [], updatedAt: 100 }
    const bytes = JSON.stringify(legacy)
    disk.set('d_legacy_same', bytes)
    localStorage.setItem(slotKey('d_legacy_same'), bytes)
    const probe = await probeDocument('d_legacy_same', null)
    expect(probe).toMatchObject({ from: 'disk', pendingRecovery: null })
    expect(probe.doc?.schema).toBe(3)
    expect(localStorage.getItem(slotKey('d_legacy_same'))).toBe(bytes)
    expect(acceptProbe(probe, null)).toBeNull()
    expect(localStorage.getItem(slotKey('d_legacy_same'))).toBeNull()
    expect(localStorage.getItem(recoveryKey('d_legacy_same'))).toBeNull()
    expect(disk.get('d_legacy_same')).toBe(bytes)
    expect(puts).toHaveLength(0)
  })

  it('legacy schema2 comparison: timestamp and recursive key order do not create an edit', async () => {
    const legacy = { schema: 2, name: 'Legacy Figure', page: { w: 80, h: 60 }, objects: [text('legacy_t', 'same')], guides: [], updatedAt: 100 }
    const bytes = JSON.stringify(legacy)
    const localBytes = JSON.stringify({ ...legacy, updatedAt: 99 }, (_key, value) => {
      if (!value || typeof value !== 'object' || Array.isArray(value)) return value
      return Object.fromEntries(Object.entries(value).reverse())
    })
    disk.set('d_legacy_keys', bytes)
    localStorage.setItem(slotKey('d_legacy_keys'), localBytes)
    const probe = await probeDocument('d_legacy_keys', null)
    expect(probe.pendingRecovery).toBeNull()
    expect(acceptProbe(probe, null)).toBeNull()
    expect(localStorage.getItem(slotKey('d_legacy_keys'))).toBeNull()
    expect(localStorage.getItem(recoveryKey('d_legacy_keys'))).toBeNull()
    expect(disk.get('d_legacy_keys')).toBe(bytes)
    expect(puts).toHaveLength(0)
  })

  it('legacy schema2 comparison: different legacy content remains a user recovery candidate', async () => {
    const legacy = { schema: 2, name: 'Legacy Figure', page: { w: 80, h: 60 }, objects: [text('legacy_t', 'same')], guides: [], updatedAt: 100 }
    const local = { ...legacy, updatedAt: 99, objects: [text('legacy_t', 'unsaved legacy edit')] }
    const bytes = JSON.stringify(legacy)
    disk.set('d_legacy_edit', bytes)
    localStorage.setItem(slotKey('d_legacy_edit'), JSON.stringify(local))
    const probe = await probeDocument('d_legacy_edit', null)
    expect(probe.from).toBe('disk')
    expect(probe.pendingRecovery).not.toBeNull()
    expect((probe.doc!.canvases[0].objects[0] as TextObject).text).toBe('same')
    expect(acceptProbe(probe, null)).toMatchObject({ kind: 'recovery' })
    const kept = JSON.parse(localStorage.getItem(recoveryKey('d_legacy_edit'))!)
    expect(kept.canvases[0].objects[0].text).toBe('unsaved legacy edit')
    expect(disk.get('d_legacy_edit')).toBe(bytes)
    expect(puts).toHaveLength(0)
  })

  it('legacy schema2 comparison: accept rereads a distinct legacy draft that arrived after probe', async () => {
    const legacy = { schema: 2, name: 'Legacy Figure', page: { w: 80, h: 60 }, objects: [text('legacy_t', 'same')], guides: [], updatedAt: 100 }
    const bytes = JSON.stringify(legacy)
    disk.set('d_legacy_late', bytes)
    localStorage.setItem(slotKey('d_legacy_late'), bytes)
    const probe = await probeDocument('d_legacy_late', null)
    expect(probe.pendingRecovery).toBeNull()
    localStorage.setItem(slotKey('d_legacy_late'), JSON.stringify({
      ...legacy, updatedAt: 99, objects: [text('legacy_t', 'late legacy edit')],
    }))
    expect(acceptProbe(probe, null)).toMatchObject({ kind: 'recovery' })
    const kept = JSON.parse(localStorage.getItem(recoveryKey('d_legacy_late'))!)
    expect(kept.canvases[0].objects[0].text).toBe('late legacy edit')
    expect(disk.get('d_legacy_late')).toBe(bytes)
    expect(puts).toHaveLength(0)
  })

  it.each(['legacy disk', 'legacy local'] as const)('legacy schema2 comparison: mixed schemas retain modern identity (%s)', async (side) => {
    const legacy = { schema: 2, name: 'Legacy Figure', page: { w: 80, h: 60 }, objects: [text('legacy_t', 'same')], guides: [], updatedAt: 100 }
    const modern = {
      ...seeded(100, legacy.name, 1),
      project: { id: 'p_existing', name: legacy.name },
      canvases: [{ id: 'c_existing', name: legacy.name, page: legacy.page, objects: legacy.objects, guides: [] }],
      activeCanvasId: 'c_existing',
      createdAt: 1,
    }
    const diskBytes = JSON.stringify(side === 'legacy disk' ? legacy : modern)
    const localBytes = JSON.stringify(side === 'legacy local' ? legacy : modern)
    disk.set('d_mixed_identity', diskBytes)
    localStorage.setItem(slotKey('d_mixed_identity'), localBytes)
    const probe = await probeDocument('d_mixed_identity', null)
    expect(probe.from).toBe('disk')
    expect(probe.pendingRecovery).not.toBeNull()
    expect(acceptProbe(probe, null)).toMatchObject({ kind: 'recovery' })
    expect(localStorage.getItem(recoveryKey('d_mixed_identity'))).not.toBeNull()
    if (side === 'legacy disk') {
      const kept = JSON.parse(localStorage.getItem(recoveryKey('d_mixed_identity'))!)
      expect(kept.project.id).toBe('p_existing')
      expect(kept.canvases[0].id).toBe('c_existing')
    }
    expect(disk.get('d_mixed_identity')).toBe(diskBytes)
    expect(puts).toHaveLength(0)
  })

  it.each(['project', 'canvas'] as const)('legacy schema2 comparison: modern %s identity remains meaningful', async (identity) => {
    const main = seeded(100, 'main', 1)
    const local = structuredClone(main)
    if (identity === 'project') local.project.id = 'p_other'
    else {
      local.canvases[0].id = 'c_other'
      local.activeCanvasId = 'c_other'
    }
    const bytes = JSON.stringify(main)
    disk.set('d_modern_identity', bytes)
    localStorage.setItem(slotKey('d_modern_identity'), JSON.stringify(local))
    const probe = await probeDocument('d_modern_identity', null)
    expect(probe.pendingRecovery).not.toBeNull()
    expect(acceptProbe(probe, null)).toMatchObject({ kind: 'recovery' })
    expect(localStorage.getItem(recoveryKey('d_modern_identity'))).not.toBeNull()
    expect(disk.get('d_modern_identity')).toBe(bytes)
    expect(puts).toHaveLength(0)
  })

  it.each([100, 99])('重启时保留时间戳 %s 的不同稿，明确恢复并保存前不覆盖磁盘', async (updatedAt) => {
    const main = seeded(100, 'main', 1)
    const local = { ...main, updatedAt, project: { ...main.project, name: 'unsaved edit' } }
    const mainBytes = JSON.stringify(main)
    disk.set('d_clock_restart', mainBytes)
    localStorage.setItem(slotKey('d_clock_restart'), JSON.stringify(local))
    localStorage.setItem('tavotto.currentDoc', 'd_clock_restart')

    expect(await restoreSession()).toBe(true)
    expect(s().projectMeta.name).toBe('main')
    expect(s().docNotice).toMatchObject({ kind: 'recovery', docId: 'd_clock_restart' })
    expect(JSON.parse(localStorage.getItem(recoveryKey('d_clock_restart'))!).project.name).toBe('unsaved edit')
    expect(disk.get('d_clock_restart')).toBe(mainBytes)
    expect(puts).toHaveLength(0)

    expect(recoverLocalCopy()).toBe(true)
    expect(s().projectMeta.name).toBe('unsaved edit')
    expect(s().saveState).toBe('dirty')
    expect(disk.get('d_clock_restart')).toBe(mainBytes)
    expect(puts).toHaveLength(0)
    expect(await saveNow()).toBe('saved')
    expect(JSON.parse(disk.get('d_clock_restart')!).project.name).toBe('unsaved edit')
  })

  it('非活动画布的不同内容也保留为恢复候选，不只比较当前画布', async () => {
    const main = seeded(100, 'main', 1)
    main.canvases.push({ ...main.canvases[0], id: 'c_inactive', name: 'Other canvas', objects: [text('other', 'before')] })
    const local = structuredClone(main)
    local.updatedAt = 99
    ;(local.canvases[1].objects[0] as TextObject).text = 'unsaved inactive edit'
    disk.set('d_inactive', JSON.stringify(main))
    localStorage.setItem(slotKey('d_inactive'), JSON.stringify(local))
    const { doc, notice } = await readAutosaveDoc('d_inactive')
    expect(notice).toMatchObject({ kind: 'recovery' })
    expect((doc!.canvases[1].objects[0] as TextObject).text).toBe('before')
    const kept = JSON.parse(localStorage.getItem(recoveryKey('d_inactive'))!)
    expect(kept.canvases[1].objects[0].text).toBe('unsaved inactive edit')
    expect(puts).toHaveLength(0)
  })

  it.each([100, 99])('不同内容的副本在相同或回拨时间戳 %s 下仍可恢复，主文档保持磁盘版', async (updatedAt) => {
    const main = seeded(100, 'main', 1)
    const local = { ...main, updatedAt, project: { ...main.project, name: 'unsaved edit' } }
    const mainBytes = JSON.stringify(main)
    const localBytes = JSON.stringify(local)
    disk.set('d_clock', mainBytes)
    localStorage.setItem(slotKey('d_clock'), localBytes)

    const probe = await probeDocument('d_clock', null)
    expect(probe).toMatchObject({ from: 'disk', pendingRecovery: 'local_distinct' })
    expect(probe.doc?.project.name).toBe('main')
    expect(localStorage.getItem(slotKey('d_clock'))).toBe(localBytes)
    expect(localStorage.getItem(recoveryKey('d_clock'))).toBeNull()
    expect(puts).toHaveLength(0)

    const notice = acceptProbe(probe, null)
    expect(notice).toMatchObject({ kind: 'recovery', docId: 'd_clock', summary: { name: 'unsaved edit' } })
    expect(JSON.parse(localStorage.getItem(recoveryKey('d_clock'))!).project.name).toBe('unsaved edit')
    expect(disk.get('d_clock')).toBe(mainBytes)
    expect(puts).toHaveLength(0)
  })

  it('探测后出现的同时间戳不同副本，接受时重新判定并保留', async () => {
    const main = seeded(100, 'main', 1)
    disk.set('d_late_copy', JSON.stringify(main))
    localStorage.setItem(slotKey('d_late_copy'), JSON.stringify(main))
    const probe = await probeDocument('d_late_copy', null)
    expect(probe.pendingRecovery).toBeNull()
    localStorage.setItem(slotKey('d_late_copy'), JSON.stringify({
      ...main, project: { ...main.project, name: 'late unsaved edit' },
    }))
    expect(acceptProbe(probe, null)).toMatchObject({ kind: 'recovery' })
    expect(JSON.parse(localStorage.getItem(recoveryKey('d_late_copy'))!).project.name).toBe('late unsaved edit')
    expect(puts).toHaveLength(0)
  })

  it.each([99, 100, 101])('只有更新时间戳 %s 或 JSON 键序不同，没有恢复内容', async (updatedAt) => {
    const main = seeded(100, 'main', 1)
    disk.set('d_same_copy', JSON.stringify(main))
    localStorage.setItem(slotKey('d_same_copy'), JSON.stringify({ ...main, updatedAt }, (_key, value) => {
      if (!value || typeof value !== 'object' || Array.isArray(value)) return value
      return Object.fromEntries(Object.entries(value).reverse())
    }))
    const probe = await probeDocument('d_same_copy', null)
    expect(probe.pendingRecovery).toBeNull()
    expect(acceptProbe(probe, null)).toBeNull()
    expect(localStorage.getItem(slotKey('d_same_copy'))).toBeNull()
    expect(localStorage.getItem(recoveryKey('d_same_copy'))).toBeNull()
    expect(puts).toHaveLength(0)
  })

  it('本机副本比磁盘新 → 打开主文档 + 提供恢复；主文档一个字节不动', async () => {
    disk.set('d_rec', JSON.stringify(seeded(100, 'main', 2)))
    localStorage.setItem(slotKey('d_rec'), JSON.stringify(seeded(500, 'crashed', 5)))
    localStorage.setItem('tavotto.currentDoc', 'd_rec')

    expect(await restoreSession()).toBe(true)
    expect(s().projectMeta.name).toBe('main')
    expect(s().docNotice).toMatchObject({ kind: 'recovery', docId: 'd_rec' })
    expect(JSON.parse(disk.get('d_rec')!).project.name).toBe('main')
  })

  it('恢复动作只进内存并置 dirty —— 用户确认保存后才覆盖主文档', async () => {
    disk.set('d_rec2', JSON.stringify(seeded(100, 'main', 2)))
    localStorage.setItem(slotKey('d_rec2'), JSON.stringify(seeded(500, 'crashed', 5)))
    localStorage.setItem('tavotto.currentDoc', 'd_rec2')
    await restoreSession()

    expect(recoverLocalCopy()).toBe(true)
    expect(s().projectMeta.name).toBe('crashed')
    expect(s().doc.objects).toHaveLength(5)
    expect(s().saveState).toBe('dirty')
    // 两根轴都要置上：`dirty` 是「有改动尚未写入本机自动保存」，恢复进来的
    // 内容此刻仍靠恢复槽位保管。只置 saveState 的话
    // 画布标签上的未保存圆点不亮，顶栏却说「有未保存修改」。
    expect(s().dirty).toBe(true)
    expect(s().docNotice).toBeNull()
    // 关键：此刻磁盘上还是主版本
    expect(JSON.parse(disk.get('d_rec2')!).project.name).toBe('main')

    await saveNow()
    expect(JSON.parse(disk.get('d_rec2')!).project.name).toBe('crashed')
  })

  it('保留主版本：只删自己那一个恢复键，别的键一个不动', async () => {
    disk.set('d_rec3', JSON.stringify(seeded(100, 'main', 2)))
    localStorage.setItem(slotKey('d_rec3'), JSON.stringify(seeded(500, 'crashed', 5)))
    localStorage.setItem('tavotto.currentDoc', 'd_rec3')
    localStorage.setItem(recoveryKey('d_other'), '{"keep":"me"}')
    localStorage.setItem('unrelated.key', 'untouched')
    await restoreSession()

    discardLocalCopy()
    expect(s().docNotice).toBeNull()
    expect(localStorage.getItem(recoveryKey('d_rec3'))).toBeNull()
    expect(localStorage.getItem(recoveryKey('d_other'))).toBe('{"keep":"me"}')
    expect(localStorage.getItem('unrelated.key')).toBe('untouched')
  })

  it('没裁决完的恢复副本跨会话仍在：下一次打开还会问', async () => {
    disk.set('d_rec4', JSON.stringify(seeded(100, 'main', 2)))
    localStorage.setItem(recoveryKey('d_rec4'), JSON.stringify(seeded(500, 'crashed', 5)))
    const { doc, notice } = await readAutosaveDoc('d_rec4')
    expect(doc!.project.name).toBe('main')
    expect(notice).toMatchObject({ kind: 'recovery' })
  })

  it('损坏的恢复副本不拦住打开文档', async () => {
    disk.set('d_bad', JSON.stringify(seeded(100, 'main', 2)))
    localStorage.setItem(slotKey('d_bad'), '{ not json')
    const { doc, notice } = await readAutosaveDoc('d_bad')
    expect(doc!.project.name).toBe('main')
    expect(notice).toBeNull()
  })
})

describe('未来 schema 的文档', () => {
  it('不打开、不覆盖，明确说出来', async () => {
    disk.set('d_future', JSON.stringify({ ...seeded(100, 'newer'), schema: 9 }))
    localStorage.setItem('tavotto.currentDoc', 'd_future')

    expect(await restoreSession()).toBe(false)
    expect(s().docNotice).toEqual({ kind: 'schema_too_new', docId: 'd_future', schema: 9 })
    // 磁盘上那份原封不动
    expect(JSON.parse(disk.get('d_future')!).schema).toBe(9)

    dismissDocNotice()
    expect(s().docNotice).toBeNull()
  })
})

describe('关闭与刷新保护', () => {
  /** 派一个真的 beforeunload，看 `defaultPrevented`——那才是浏览器的判据 */
  const leave = () => {
    const ev = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(ev)
    return ev.defaultPrevented
  }

  it('clean 的文档刷新不拦：每次都弹一次的话，真该拦的那次也拦不住了', async () => {
    // 等**切文档自己那一次自动保存**落盘，不是猜「再放几个微任务应该够了」，也不是
    // 补一次手动保存：打开文档的链路每加一层 await（例如先读服务端绑定），固定预算
    // 就会悄悄不够——CI 上这条就是这样停在 saving 的。而补一次 `saveNow()` 等于换掉
    // 被测对象，把「切到干净文档会自动落盘」这个判据本身删掉了（那条路径断了它照样绿）。
    responseMicrotasks = 200 // 回执经过多少个微任务不是判据，放开来只等这一件事。
    const persisted = new Promise<void>((resolve) => {
      const stop = onDocumentPersisted((id) => {
        if (id !== 'd_clean') return
        stop()
        resolve()
      })
    })
    await s().switchDocument(seeded(1), 'd_clean')
    await persisted
    expect(s().saveState).toBe('saved')
    expect(leave()).toBe(false)
  })

  it('dirty / save_error / conflict 都拦，并且离开前再冲刷一次', async () => {
    await s().switchDocument(seeded(1), 'd_leave')
    await tick()
    s().commit(literal('改一笔'), (d) => {
      d.objects.push(text('n1', 'A'))
    })
    expect(s().saveState).toBe('dirty')
    expect(leave()).toBe(true)
    // 拦下来之前先把最后一次改动落进本机副本 + 排队写盘（防抖窗口内也不丢）
    await tick()
    expect(JSON.parse(disk.get('d_leave')!).canvases[0].objects).toHaveLength(2)

    putMode = 'io'
    s().commit(literal('再改一笔'), (d) => {
      d.objects.push(text('n2', 'B'))
    })
    await saveNow()
    expect(s().saveState).toBe('save_error')
    expect(leave()).toBe(true)
  })

  it('未决的恢复副本不算未保存工作：那份副本本来就在磁盘上躺着', async () => {
    disk.set('d_ln', JSON.stringify(seeded(100, 'main', 2)))
    localStorage.setItem(slotKey('d_ln'), JSON.stringify(seeded(500, 'crashed', 5)))
    localStorage.setItem('tavotto.currentDoc', 'd_ln')
    await restoreSession()
    expect(s().docNotice).toMatchObject({ kind: 'recovery' })
    expect(s().saveState).toBe('clean')
    expect(leave()).toBe(false)
  })
})
