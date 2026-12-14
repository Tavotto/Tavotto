/**
 * 版本缩略图缓存的**身份与回收**（#137 评审 P1）。
 *
 * 缓存键少带一个维度的后果不是「慢一点」，而是**把别的图当成这一版的样子
 * 显示出来**，而且一次请求都不发——正是 issue #131 要修掉的那类「无提示地
 * 冒充版本视觉状态」。`fileId` 是项目内相对路径，两个项目里同名同 overrides
 * 的图完全可能是两张不同的图。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearVariantPngCache, discardFailedVariant, useVariantPng, variantNeedsRender } from './useVariantPng'
import { SCRIPT_BACKED_SOURCE_POLICY, type AdoptionGuard } from '@/lib/artifactValidation'
import { setCurrentProjectId } from '@/lib/session'
import { useDocumentStore } from '@/store/documentStore'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const previewPng = vi.fn()

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  enginePreviewPngSnapshot: async () => ({ url: 'blob:guarded' }),
  enginePreviewPng: (id: string, patches: unknown[], bucket: number, signal?: AbortSignal, options?: unknown, pj?: string | null) =>
    previewPng(id, patches, bucket, signal, options, pj),
}))

const OV = [{ gid: 't1', prop: 'pos_frac', value: [0.1, 0.2] }]

let created = 0
let revoked: string[] = []
let container: HTMLDivElement
let root: Root
/** 最近一次渲染读到的 hook 结果 */
let last: ReturnType<typeof useVariantPng>

function Probe({
  fileId,
  overrides,
  bucket = 200,
  rev = 0,
  guard,
}: {
  fileId: string
  overrides: unknown[]
  bucket?: number
  rev?: number
  guard?: AdoptionGuard
}) {
  last = useVariantPng(fileId, overrides, bucket, true, rev, guard)
  return null
}

beforeEach(() => {
  previewPng.mockReset()
  previewPng.mockResolvedValue(new Blob(['png']))
  clearVariantPngCache()
  created = 0
  revoked = []
  setCurrentProjectId('projA')
  globalThis.URL.createObjectURL = vi.fn(() => `blob:url-${++created}`)
  globalThis.URL.revokeObjectURL = vi.fn((u: string) => {
    revoked.push(u)
  })
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
})

afterEach(() => {
  act(() => root.unmount())
  container.remove()
})

/** 挂一次 Probe 并等取数落定 */
async function fetchOnce(
  fileId: string,
  overrides: unknown[],
  bucket = 200,
  rev = 0,
): Promise<string | null> {
  await act(async () => {
    root.render(<Probe fileId={fileId} overrides={overrides} bucket={bucket} rev={rev} />)
  })
  // 取数是一个 microtask 链（fetch → blob → setState），冲干净再断言；
  // 不是「等 N 毫秒应该就好了」——这里等的是队列排空，不是墙钟
  await act(async () => {
    await Promise.resolve()
    await Promise.resolve()
  })
  return last.url
}

describe('缓存键：项目 + 素材版本 + 变体，少一个都会串图', () => {
  it('同一项目同一变体命中缓存，只发一次请求', async () => {
    const a = await fetchOnce('fig1.pdf', OV)
    const b = await fetchOnce('fig1.pdf', OV)
    expect(a).toBe(b)
    expect(a).not.toBeNull()
    expect(previewPng).toHaveBeenCalledTimes(1)
  })

  it('解码失败后重取这一张，不提前回收仍被引用的地址或清除其他图', async () => {
    const other = await fetchOnce('other.pdf', OV)
    const broken = await fetchOnce('fig1.pdf', OV)
    discardFailedVariant(broken!)
    expect(revoked).not.toContain(broken)
    await act(async () => root.render(null))
    expect(revoked).toContain(broken)
    expect(await fetchOnce('fig1.pdf', OV)).not.toBe(broken)
    expect(await fetchOnce('other.pdf', OV)).toBe(other)
    expect(previewPng).toHaveBeenCalledTimes(3)
  })

  it('换项目之后同名同 overrides 不得命中旧项目的图', async () => {
    const a = await fetchOnce('fig1.pdf', OV)
    await act(async () => setCurrentProjectId('projB'))
    const b = await fetchOnce('fig1.pdf', OV)
    expect(b).not.toBe(a)
    expect(previewPng).toHaveBeenCalledTimes(2)
  })

  it('项目 A 的请求晚于切换到 B 返回，挂载中的预览只接受 B 的图', async () => {
    let finishA!: (image: Blob) => void
    previewPng.mockImplementationOnce(() => new Promise<Blob>(resolve => { finishA = resolve }))
    await fetchOnce('fig1.pdf', OV)
    await act(async () => { setCurrentProjectId('projB') })
    const b = last.url
    await act(async () => { finishA(new Blob(['A'])) })
    expect(previewPng).toHaveBeenCalledTimes(2)
    expect(b).not.toBeNull()
    expect(last.url).toBe(b)
    expect(revoked).not.toContain(b)
  })

  it('磁盘素材被改过（rev 变了）也不得命中旧缩略图', async () => {
    const a = await fetchOnce('fig1.pdf', OV, 200, 1000)
    const b = await fetchOnce('fig1.pdf', OV, 200, 2000)
    expect(b).not.toBe(a)
    expect(previewPng).toHaveBeenCalledTimes(2)
  })

  /**
   * 整份恢复 / 重新载入**同一个** `documentId`（`switchDocument` / `applyProject` 把 `loadSeq` +1，
   * 项目 id 与文件都没变）：上一代取回的图不能当这一代的。只按「项目 + 文件 + 变体」分键的话，
   * 这里会一次请求都不发、直接把重载前那张图显示成重载后的样子——正是本层要修的那类冒充。
   */
  it('同一份文档重新载入（loadSeq 变了）也不得命中上一代的缩略图', async () => {
    const a = await fetchOnce('fig1.pdf', OV)
    await act(async () => {
      useDocumentStore.setState({ loadSeq: useDocumentStore.getState().loadSeq + 1 })
    })
    const b = await fetchOnce('fig1.pdf', OV)
    expect(b).not.toBe(a)
    expect(previewPng).toHaveBeenCalledTimes(2)
  })

  /** 后端按「项目 + 相对路径」解析文件：请求必须带上发起时的项目，否则同名文件会取到别的项目里那张 */
  it('请求带上发起时的项目 id', async () => {
    await fetchOnce('fig1.pdf', OV)
    await act(async () => setCurrentProjectId('projB'))
    await fetchOnce('fig1.pdf', OV)
    expect(previewPng.mock.calls.map((c) => c[5])).toEqual(['projA', 'projB'])
  })

  it('没有 overrides 的面板压根不发请求（与磁盘图一模一样）', async () => {
    expect(await fetchOnce('fig1.pdf', [])).toBeNull()
    expect(previewPng).not.toHaveBeenCalled()
  })
})

describe('回收：blob 不许泄漏', () => {
  it('整版同时显示超过 24 张图时，不能在浏览器解码前撤销还在屏幕上的图', async () => {
    const photos = Array.from({ length: 28 }, (_, i) => <Probe key={i} fileId={`fig${i}.pdf`} overrides={OV} />)
    await act(async () => root.render(photos))
    expect(created).toBe(28)
    expect(revoked).toEqual([])
    await act(async () => root.render(null))
    expect(revoked).toHaveLength(4)
    clearVariantPngCache()
    expect(new Set(revoked).size).toBe(28)
  })

  it('页签与大预览同时请求同一变体，两处关闭后都能回收', async () => {
    await act(async () => root.render(<><Probe fileId="p.pdf" overrides={OV} /><Probe fileId="p.pdf" overrides={OV} /></>))
    expect(revoked).toEqual([])
    await act(async () => root.render(null))
    clearVariantPngCache()
    expect(created).toBeGreaterThan(0)
    expect(new Set(revoked).size).toBe(created)
  })

  it('采用脚本的 PNG 不能跨次复用，关预览即释放', async () => {
    const guard = {
      version: 1, policy: SCRIPT_BACKED_SOURCE_POLICY, sourceId: 'p.png', bytesSha256: 'a'.repeat(64),
      sizeBytes: 123, status: 'exact', reconstructionSha256: 'b'.repeat(64),
    } as const
    const patches = [{ gid: 'figure', prop: 'frame', value: 'figsize' }, ...OV]
    await act(async () => root.render(<Probe fileId="p.png" overrides={patches} guard={guard} />))
    expect(last.url).toBe('blob:guarded')
    expect(revoked).toEqual([])
    await act(async () => root.render(null))
    expect(revoked).toEqual(['blob:guarded'])
  })

  it('超出上限的老条目当场 revoke', async () => {
    for (let i = 0; i < 30; i++) {
      await fetchOnce('fig1.pdf', [{ gid: 't', prop: 'p', value: i }])
    }
    // 上限 24：最早那几个必须已经还回去了
    expect(revoked.length).toBeGreaterThanOrEqual(6)
    expect(revoked).toContain('blob:url-1')
  })

  it('clearVariantPngCache 整表释放', async () => {
    await fetchOnce('fig1.pdf', OV)
    await fetchOnce('fig2.pdf', OV)
    revoked = []
    clearVariantPngCache()
    expect(revoked).toHaveLength(2)
  })
})

describe('失败：退回磁盘图，但必须标成近似', () => {
  it('请求失败 → url 为空、approximate 置位', async () => {
    previewPng.mockRejectedValue(new Error('engine down'))
    await fetchOnce('fig1.pdf', OV)
    expect(last.url).toBeNull()
    expect(last.approximate).toBe(true)
  })
})

describe('variantNeedsRender：哪些版本永远不出引擎图（快照据此判断「还在出」）', () => {
  const frame = { gid: 'figure', prop: 'frame', value: [0, 0, 1, 1] }
  const edit = { gid: 'ax0', prop: 'title', value: 'x' }
  const guard = { policy: 'script_backed' } as never
  it('没有 override 不出', () => expect(variantNeedsRender([], guard)).toBe(false))
  it('来源驱动面板只有结构性 FRAME 不出（磁盘原像素即是）', () => expect(variantNeedsRender([frame], guard)).toBe(false))
  it('来源驱动面板有真实编辑要出', () => expect(variantNeedsRender([frame, edit], guard)).toBe(true))
  it('普通面板只要有 override 就出', () => expect(variantNeedsRender([frame], undefined)).toBe(true))
})
