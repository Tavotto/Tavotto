/**
 * 投稿核对「保存到文件夹」（ADR 0216 §八.5）：逐块画布导出进选的文件夹、撞名先问、停止就收、核验只照 manifest 说、
 * 报告与预览同一份内容。导出与报告的后端只桩两条路由 + 作业状态。
 */
import { act } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { literal } from '@/i18n'
import type { ArtifactManifestSummary, ExportJob, SubmissionCheckRequirement } from '@/lib/api'
import { buildSubmitReport, submitExportDefaults, submitFileBases, verifyText } from '@/lib/submitReport'
import { emptyProject, type PanelObject } from '@/types/document'

const submissionCheckExportStart = vi.fn()
const submissionCheckReport = vi.fn()
const submissionCheckFolder = vi.fn()
const exportState = vi.fn()
const cancelExport = vi.fn()
const submissionCheckColorMode = vi.fn()

const desktop = { isDesktop: vi.fn(() => false), pickDirectory: vi.fn() }
vi.mock('@/lib/desktop', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/desktop')>()),
  isDesktop: () => desktop.isDesktop(),
  pickDirectory: (...a: unknown[]) => desktop.pickDirectory(...a),
}))

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  submissionCheckExportStart: (...a: unknown[]) => submissionCheckExportStart(...a),
  submissionCheckReport: (...a: unknown[]) => submissionCheckReport(...a),
  submissionCheckFolder: (...a: unknown[]) => submissionCheckFolder(...a),
  exportState: (...a: unknown[]) => exportState(...a),
  cancelExport: (...a: unknown[]) => cancelExport(...a),
  submissionCheckColorMode: (...a: unknown[]) => submissionCheckColorMode(...a),
}))

import { useDocumentStore } from './documentStore'
import { openSubmitDialog, useSubmitStore } from './submissionCheckActions'
import {
  chooseFolderAndSave,
  currentReport,
  replaceAndSave,
  saveSubmission,
  setSubmitColor,
  setSubmitFormat,
  setSubmitNaming,
  stopSaving,
  useSubmitSaveStore,
} from './submissionSaveActions'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

const s = () => useDocumentStore.getState()

const panel = (id: string): PanelObject =>
  ({ id, type: 'panel', x: 0, y: 0, w: 89, h: 60, fileId: `${id}.pdf`, fileKind: 'pdf', nativeW: 89, nativeH: 60, overrides: [] }) as PanelObject

const req = (partial: Partial<SubmissionCheckRequirement>): SubmissionCheckRequirement => ({
  id: 'v1:page_columns#single',
  aliases: [],
  check: 'width_final',
  relation: 'eq',
  value: 89,
  unit: 'mm',
  strength: 'must',
  stage: 'any',
  source_state: 'preflight',
  conditions: { column: 'single' },
  origin: { catalog: 'v2', fact_id: 'f1', subject: 'width', quote: 'Single column 89 mm.', link: 'https://www.nature.com/x', retrieved: '2026-10-31' },
  state: 'pass',
  per_canvas: [],
  ...partial,
})

const MANIFEST: ArtifactManifestSummary = {
  checks: { integrity: 'verified', size: 'verified', fonts_embedded: 'unknown' },
  size_pt: [252.28, 170.08],
} as unknown as ArtifactManifestSummary

const job = (status: ExportJob['status'], name: string, extra: Partial<ExportJob> = {}): ExportJob =>
  ({
    job_id: `j-${name}`,
    status,
    outputs: status === 'done' ? [{ format: 'pdf', name, status: 'done', manifest: MANIFEST, error: null }] : [],
    warnings: [],
    conflicts: [],
    error: null,
    ...extra,
  }) as unknown as ExportJob

/** 两块画布 A（激活）/ B，各一张图；对话框停在结果页 */
async function seedResult(skipB = false) {
  await s().switchDocument(emptyProject(), 'd_save')
  const a = s().activeCanvasId
  s().commit(literal('放入'), (d) => {
    d.page.w = 89
    d.page.h = 60
    d.objects.push(panel('pa'))
  })
  const b = s().addCanvas('机理')
  s().commit(literal('放入'), (d) => {
    d.page.w = 183
    d.page.h = 90
    d.objects.push({ ...panel('pb'), w: 183, h: 90, nativeW: 183, nativeH: 90 })
  })
  s().switchCanvas(a)
  openSubmitDialog()
  useSubmitStore.setState({
    journal: { id: 'nature', label: 'Nature', binding: { id: 'journal-base-v1' } },
    phase: 'result',
    canvases: [
      { id: a, name: '分组对比', fromW: 89 },
      { id: b, name: '机理', fromW: 183, ...(skipB ? { skipped: 'render_failed' as const } : {}) },
    ],
    requirements: [
      req({}),
      req({ id: 'v2:f2', check: null, state: 'confirm', origin: { catalog: 'v2', fact_id: 'f2', subject: 'figure_guidance_text', quote: 'Use RGB.', link: '', retrieved: '' } }),
    ],
    done: {},
  })
  return { a, b }
}

beforeEach(() => {
  for (const f of [submissionCheckExportStart, submissionCheckReport, submissionCheckFolder, exportState, cancelExport]) f.mockReset()
  submissionCheckFolder.mockResolvedValue({ ok: true, folder: '/tmp/out', existing: [] })
  cancelExport.mockResolvedValue({ cancelling: true })
  submissionCheckColorMode.mockReset()
  submissionCheckColorMode.mockResolvedValue(null)
  useSubmitSaveStore.setState({ color: 'cmyk', cmykOnly: false })
  submissionCheckReport.mockResolvedValue({ ok: true, name: '投稿核对报告.pdf', folder: '/tmp/out', pages: 1 })
  useSubmitStore.setState({ open: false, seq: 0, phase: 'setup', journal: null, busy: false, pendingId: null, canvases: [], requirements: [], done: {}, failure: null })
})

describe('文件名与格式', () => {
  it('Figure N / FigN / 画布名；画布名不合规退回 Figure N，同名加序号', () => {
    expect(submitFileBases(['a', 'b'], 'figure')).toEqual(['Figure 1', 'Figure 2'])
    expect(submitFileBases(['a', 'b'], 'fig')).toEqual(['Fig1', 'Fig2'])
    expect(submitFileBases(['结果', 'a/b', '结果', ' '], 'name')).toEqual(['结果', 'Figure 2', '结果 (2)', 'Figure 4'])
    // 照导出的文件名规则：先去扩展名再查重；首尾空白不 trim、判不合规退回 Figure N
    expect(submitFileBases(['A', 'A.pdf', ' B'], 'name')).toEqual(['A', 'A (2)', 'Figure 3'])
    // 画布恰好叫「投稿核对报告」：让开报告的名字（Codex #2438 P1）
    expect(submitFileBases(['投稿核对报告', 'x'], 'name', ['投稿核对报告'])).toEqual(['投稿核对报告 (2)', 'x'])
  })

  it('格式默认 PDF；期刊只收位图时换成它列的位图，ppi 只往上抬', () => {
    expect(submitExportDefaults(null)).toEqual({ format: 'pdf', ppi: 600 })
    const binding = {
      id: 'j',
      journalRef: { id: 'j', label: 'J' },
      journalSources: {
        'info.formats_raw': { value: { preferred: ['TIFF'], accepted: [] } },
        min_raster_dpi: { value: 1200 },
      },
    } as never
    expect(submitExportDefaults(binding)).toEqual({ format: 'tiff', ppi: 1200 })
  })
})

describe('核验那一格只照 manifest 说', () => {
  const file = (manifest: ArtifactManifestSummary | null) => ({ canvasId: 'c', name: 'Figure 1.pdf', status: 'done' as const, manifest, mm: null })
  it('尺寸核过、其余没核到；没有 manifest = 没核到；有失败 = 没通过', () => {
    expect(verifyText(file(MANIFEST))).toBe('尺寸已核验；其余没核到')
    expect(verifyText(file({ checks: { size: 'verified', integrity: 'verified' } } as never))).toBe('尺寸已核验')
    expect(verifyText(file(null))).toBe('没核到')
    expect(verifyText(file({ checks: { size: 'failed' }, verdict: 'rejected' } as never))).toBe('没通过：尺寸')
    expect(verifyText({ ...file(null), status: 'failed' })).toBe('没导出：导出出错')
  })
})

describe('报告', () => {
  it('保存前核验写「保存时量」、尺寸取画布；没判过没处理的写「需要你确认」；跳过的图写原因', async () => {
    await seedResult(true)
    const r = currentReport()!
    expect(r.title).toBe('Nature')
    expect(r.files.rows).toEqual([
      ['Figure 1.pdf', '89 × 60 mm', '保存时量'],
      ['Figure 2.pdf', '—', '没导出：脚本运行出错，这次先不带'],
    ])
    expect(r.items.map((i) => [i.name, i.result])).toEqual([
      ['图宽', '符合'],
      ['原文要求', '需要你确认'],
    ])
    expect(r.items[0]).toMatchObject({ quote: 'Single column 89 mm.', source: 'www.nature.com · 2026-10-31' })
    expect(r.footer).toContain('Tavotto')
  })

  it('看过了的写「作者看过了」', async () => {
    await seedResult()
    useSubmitStore.setState({ done: { 'v2:f2': 'acked' } })
    expect(currentReport()!.items[1].result).toBe('作者看过了')
  })

  it('换命名，报告里的文件名跟着换', async () => {
    await seedResult()
    setSubmitNaming('name')
    expect(currentReport()!.files.rows.map((r) => r[0])).toEqual(['分组对比.pdf', '机理.pdf'])
  })

  it('纯函数：v1 截图走资产根，v2 截图走本地事实端点', () => {
    const base = {
      journal: { id: 'nature', label: 'Nature' },
      date: '2026-11-30',
      canvases: [],
      bases: [],
      format: 'pdf' as const,
      done: {},
      isJudged: () => true,
      v1Sources: null,
      assetBase: '/api/journal-catalog/assets/',
    }
    const v2 = req({ origin: { catalog: 'v2', fact_id: 'f1', snapshot: { file: 'snapshots/ab.webp', width: 10, height: 5 } } })
    const [item] = buildSubmitReport({ ...base, requirements: [v2] }).items
    expect(item.snapshotSrc).toBe('/api/journal-facts/snapshot?journal_id=nature&file=snapshots%2Fab.webp')
    const v1 = req({ origin: { catalog: 'v1', path: 'page_columns', snapshot: { file: 'snapshots/cd.webp', width: 10, height: 5 } } })
    expect(buildSubmitReport({ ...base, requirements: [v1] }).items[0].snapshotSrc).toBe('/api/journal-catalog/assets/snapshots/cd.webp')
  })
})

describe('保存', () => {
  it('写第一个文件之前先问一次文件夹：撞名的全部列出来，什么都不写；选替换才写，且不再问', async () => {
    await seedResult()
    submissionCheckFolder.mockResolvedValue({ ok: true, folder: '/tmp/out', existing: ['Figure 2.pdf', '投稿核对报告.pdf'] })
    await saveSubmission('/tmp/out')
    expect(submissionCheckFolder.mock.calls[0][1]).toEqual(['Figure 1.pdf', 'Figure 2.pdf', '投稿核对报告.pdf'])
    expect(useSubmitSaveStore.getState()).toMatchObject({ view: 'saving', conflict: ['Figure 2.pdf', '投稿核对报告.pdf'] })
    expect(submissionCheckExportStart).not.toHaveBeenCalled()
    submissionCheckExportStart.mockResolvedValue({ ...job('running', 'F'), folder: '/tmp/out' })
    exportState.mockResolvedValue(job('done', 'F.pdf'))
    submissionCheckFolder.mockClear()
    await replaceAndSave()
    expect(submissionCheckFolder).not.toHaveBeenCalled()
    expect(submissionCheckExportStart.mock.calls.every((c) => c[1].overwrite === 'replace')).toBe(true)
    expect(useSubmitSaveStore.getState().view).toBe('saved')
  })

  it('TIFF 的文件名是 .tiff（与导出同一处补扩展名）', async () => {
    await seedResult()
    useSubmitSaveStore.setState({ format: 'tiff' })
    await saveSubmission('/tmp/out').catch(() => undefined)
    expect(submissionCheckFolder.mock.calls[0][1]).toEqual(['Figure 1.tiff', 'Figure 2.tiff', '投稿核对报告.pdf'])
  })

  it('作业刚起时就点了停止：回来的作业也取消', async () => {
    await seedResult()
    submissionCheckExportStart.mockImplementation(async () => {
      stopSaving()
      return { ...job('running', 'Late'), folder: '/tmp/out' }
    })
    await saveSubmission('/tmp/out')
    expect(cancelExport).toHaveBeenCalledWith('j-Late')
    expect(exportState).not.toHaveBeenCalled()
  })

  it('每块画布一个文件进选的文件夹（scope=canvas、同一份命名），量到的尺寸进报告，最后写报告', async () => {
    const ids = await seedResult()
    submissionCheckExportStart.mockImplementation(async (_f: string, r: { filename: string }) => ({ ...job('running', r.filename), folder: '/tmp/out' }))
    exportState.mockImplementation(async (id: string) => job('done', `${id.slice(2)}.pdf`))
    await saveSubmission('/tmp/out')
    expect(submissionCheckExportStart).toHaveBeenCalledTimes(2)
    const [folder, request] = submissionCheckExportStart.mock.calls[0]
    expect(folder).toBe('/tmp/out')
    expect(request).toMatchObject({ scope: 'canvas', formats: ['pdf'], filename: 'Figure 1', overwrite: 'ask' })
    expect(request.canvas.page_w_mm).toBe(89)
    expect(submissionCheckExportStart.mock.calls[1][1].canvas.page_w_mm).toBe(183) // 非激活画布取快照
    const v = useSubmitSaveStore.getState()
    expect(v.view).toBe('saved')
    expect(v.files.map((f) => [f.canvasId, f.name])).toEqual([
      [ids.a, 'Figure 1.pdf'],
      [ids.b, 'Figure 2.pdf'],
    ])
    expect(v.reportName).toBe('投稿核对报告.pdf')
    const body = submissionCheckReport.mock.calls[0][0]
    expect(body).toMatchObject({ folder: '/tmp/out', filename: '投稿核对报告', overwrite: 'ask' })
    expect(body.report.files.rows[0]).toEqual(['Figure 1.pdf', '89 × 60 mm', '尺寸已核验；其余没核到'])
    expect(body.report.items.every((i: { snapshot: unknown }) => i.snapshot === null)).toBe(true)
  })

  it('单图画布留着默认页面（150 × 100）：按图幅导出，报告写图幅', async () => {
    await seedResult()
    s().commit(literal('缩进页面'), (d) => {
      d.page.w = 150
      d.page.h = 100
      Object.assign(d.objects[0], { x: 30, y: 20, w: 44.5, h: 30 })
    })
    submissionCheckExportStart.mockImplementation(async (_f: string, r: { filename: string }) => ({ ...job('running', r.filename), folder: '/tmp/out' }))
    exportState.mockImplementation(async (id: string) => job('done', `${id.slice(2)}.pdf`))
    await saveSubmission('/tmp/out')
    const { canvas } = submissionCheckExportStart.mock.calls[0][1]
    expect([canvas.page_w_mm, canvas.page_h_mm]).toEqual([89, 60])
    expect(canvas.objects[0]).toMatchObject({ x_mm: 0, y_mm: 0, w_mm: 89, h_mm: 60 })
    expect(s().doc.page.w).toBe(150) // 只是换算着看，不改文档
  })

  it('跳过的画布不导出，报告照实写', async () => {
    await seedResult(true)
    submissionCheckExportStart.mockResolvedValue({ ...job('running', 'Figure 1'), folder: '/tmp/out' })
    exportState.mockResolvedValue(job('done', 'Figure 1.pdf'))
    await saveSubmission('/tmp/out')
    expect(submissionCheckExportStart).toHaveBeenCalledTimes(1)
    expect(submissionCheckReport.mock.calls[0][0].report.files.rows[1][2]).toMatch(/^没导出/)
  })

  it('撞名先问：停在保存中带同名列表；选替换从头再写一遍（replace）', async () => {
    await seedResult()
    submissionCheckExportStart.mockResolvedValue({ ...job('running', 'Figure 1'), folder: '/tmp/out' })
    exportState.mockResolvedValueOnce(job('conflict', 'x', { conflicts: ['Figure 1.pdf'] }))
    await saveSubmission('/tmp/out')
    expect(useSubmitSaveStore.getState()).toMatchObject({ view: 'saving', conflict: ['Figure 1.pdf'] })
    expect(submissionCheckReport).not.toHaveBeenCalled()
    exportState.mockResolvedValue(job('done', 'Figure 1.pdf'))
    await replaceAndSave()
    expect(submissionCheckExportStart.mock.calls.at(-1)![1].overwrite).toBe('replace')
    expect(submissionCheckReport.mock.calls[0][0].overwrite).toBe('replace')
    expect(useSubmitSaveStore.getState().view).toBe('saved')
  })

  it('报告撞名也问', async () => {
    await seedResult()
    submissionCheckExportStart.mockResolvedValue({ ...job('running', 'F'), folder: '/tmp/out' })
    exportState.mockResolvedValue(job('done', 'F.pdf'))
    submissionCheckReport.mockResolvedValueOnce({ ok: false, code: 'conflict' })
    await saveSubmission('/tmp/out')
    expect(useSubmitSaveStore.getState()).toMatchObject({ view: 'saving', conflict: ['投稿核对报告.pdf'] })
  })

  it('没授权 / 文件夹写不进：回结果页说一句，不往下走', async () => {
    await seedResult()
    submissionCheckExportStart.mockResolvedValue({ ok: false, code: 'folder_unwritable' })
    await saveSubmission('/nope')
    expect(useSubmitSaveStore.getState()).toMatchObject({ view: null, failure: 'folder_unwritable' })
    expect(exportState).not.toHaveBeenCalled()
  })

  it('停止：取消正在跑的作业、回结果页、不写报告', async () => {
    await seedResult()
    submissionCheckExportStart.mockResolvedValue({ ...job('running', 'F'), folder: '/tmp/out' })
    exportState.mockImplementation(async () => {
      stopSaving()
      return job('running', 'F')
    })
    await saveSubmission('/tmp/out')
    expect(cancelExport).toHaveBeenCalledWith('j-F')
    expect(useSubmitSaveStore.getState().view).toBe(null)
    expect(submissionCheckReport).not.toHaveBeenCalled()
  })

  it('还有图没选栏宽：不保存', async () => {
    await seedResult()
    useSubmitStore.setState({
      requirements: [
        req({ id: 'v1:page_columns#single', state: 'choose', per_canvas: [{ canvas: useSubmitStore.getState().canvases[0].id, state: 'choose', target: { op: 'canvas.width', width_mm: 89 } }] }),
        req({ id: 'v1:page_columns#double', value: 183, conditions: { column: 'double' }, state: 'choose', per_canvas: [{ canvas: useSubmitStore.getState().canvases[0].id, state: 'choose', target: { op: 'canvas.width', width_mm: 183 } }] }),
      ],
    })
    await saveSubmission('/tmp/out')
    expect(submissionCheckExportStart).not.toHaveBeenCalled()
  })

  it('查状态的请求偶尔失败不当结论：接着问，作业照样算导出了（Codex #2438 P2）', async () => {
    await seedResult()
    submissionCheckExportStart.mockResolvedValue({ ...job('running', 'F'), folder: '/tmp/out' })
    exportState.mockRejectedValueOnce(new Error('net')).mockResolvedValue(job('done', 'Figure 1.pdf'))
    await saveSubmission('/tmp/out')
    const v = useSubmitSaveStore.getState()
    expect(v.view).toBe('saved')
    expect(v.files.every((f) => f.status === 'done')).toBe(true)
  })

  it('一直问不到作业状态：停下说一句，不写「没导出」的报告', async () => {
    vi.useFakeTimers()
    try {
      await seedResult()
      submissionCheckExportStart.mockResolvedValue({ ...job('running', 'F'), folder: '/tmp/out' })
      exportState.mockRejectedValue(new Error('net'))
      const done = saveSubmission('/tmp/out')
      await vi.runAllTimersAsync()
      await done
      expect(useSubmitSaveStore.getState()).toMatchObject({ view: null, failure: 'failed' })
      expect(submissionCheckReport).not.toHaveBeenCalled()
    } finally {
      vi.useRealTimers()
    }
  })

  it('导出失败的图记失败、照样写报告', async () => {
    await seedResult()
    submissionCheckExportStart.mockResolvedValue({ ...job('running', 'F'), folder: '/tmp/out' })
    exportState.mockResolvedValueOnce(job('failed', 'F')).mockResolvedValue(job('done', 'Figure 2.pdf'))
    await saveSubmission('/tmp/out')
    const v = useSubmitSaveStore.getState()
    expect(v.view).toBe('saved')
    expect(v.files.map((f) => f.status)).toEqual(['failed', 'done'])
    expect(submissionCheckReport.mock.calls[0][0].report.files.rows[0][2]).toBe('没导出：导出出错')
  })
})

describe('选文件夹', () => {
  it('桌面版弹系统对话框，选了就存进去；取消什么都不做；浏览器交给目录浏览器', async () => {
    await seedResult()
    submissionCheckExportStart.mockResolvedValue({ ...job('running', 'F'), folder: '/Users/me/投稿' })
    exportState.mockResolvedValue(job('done', 'F.pdf'))
    desktop.isDesktop.mockReturnValue(false)
    expect(await chooseFolderAndSave()).toBe('browse')
    expect(desktop.pickDirectory).not.toHaveBeenCalled()

    desktop.isDesktop.mockReturnValue(true)
    desktop.pickDirectory.mockResolvedValueOnce(null)
    expect(await chooseFolderAndSave()).toBe('cancelled')
    expect(submissionCheckFolder).not.toHaveBeenCalled()

    desktop.pickDirectory.mockResolvedValueOnce('/Users/me/投稿')
    expect(await chooseFolderAndSave()).toBe('picked')
    await vi.waitFor(() => expect(useSubmitSaveStore.getState().view).toBe('saved'))
    expect(submissionCheckFolder.mock.calls[0][0]).toBe('/Users/me/投稿')
    expect(desktop.pickDirectory.mock.calls[0][0]).toBe('把投稿文件放到哪个文件夹')
  })
})

describe('投稿保存的 ppi 初值：画布列表填好之后按实际图类补算（ADR 0227 §六）', () => {
  const rasterPanel = (id: string, kind?: 'photo' | 'line_art'): PanelObject =>
    ({ id, type: 'panel', x: 0, y: 0, w: 89, h: 60, fileId: `${id}.png`, fileKind: 'raster', nativeW: 89, nativeH: 60, overrides: [], ...(kind ? { rasterKind: kind } : {}) }) as unknown as PanelObject
  const binding = {
    id: 'journal-base-v1',
    journalRef: { id: 'j', label: 'J' },
    journalSources: {
      min_raster_dpi_photo: { value: 300, unset: false },
      min_raster_dpi_line_art: { value: 1000, unset: false },
    },
  } as never

  async function seedKinds(kind: 'photo' | 'line_art' | undefined) {
    await s().switchDocument(emptyProject(), 'd_kinds')
    const a = s().activeCanvasId
    s().commit(literal('放入'), (d) => {
      d.objects.push(rasterPanel('pa', kind))
    })
    openSubmitDialog()
    // 打开 / 换期刊时画布列表还是空的：图类算不出来，按期刊最高一档
    useSubmitStore.setState({ journal: { id: 'j', label: 'J', binding } })
    return a
  }
  const fillCanvases = (a: string) => useSubmitStore.setState({ canvases: [{ id: a, name: '图', fromW: 89 }] })

  it('只有照片：画布列表填好后从最高一档 1000 回到 600（只升不降的默认，照片门槛 300 不会再往上抬）', async () => {
    const a = await seedKinds('photo')
    expect(useSubmitSaveStore.getState().ppi).toBe(1000)
    await act(async () => fillCanvases(a))
    expect(useSubmitSaveStore.getState().ppi).toBe(600)
  })

  it('有线条图 / 有未定的：仍是 1000', async () => {
    const a = await seedKinds('line_art')
    await act(async () => fillCanvases(a))
    expect(useSubmitSaveStore.getState().ppi).toBe(1000)
    const b = await seedKinds(undefined)
    await act(async () => fillCanvases(b))
    expect(useSubmitSaveStore.getState().ppi).toBe(1000)
  })

  it('用户已经改过格式：补算不冲掉他的选择', async () => {
    const a = await seedKinds('photo')
    await act(async () => setSubmitFormat('png'))
    await act(async () => fillCanvases(a))
    expect(useSubmitSaveStore.getState().format).toBe('png')
    expect(useSubmitSaveStore.getState().ppi).toBe(1000)
  })
})

it('色彩模式行在结果到达时按画布下结论：有静态 PDF 素材不说「符合」，全是重画的图才说', async () => {
  const rgb = req({ id: 'v2:c', check: null, source_state: 'confirm', state: 'confirm', color_mode: 'rgb' })
  await seedResult()
  useSubmitStore.setState({ requirements: [rgb] })
  expect(useSubmitStore.getState().requirements[0].state).toBe('confirm')
  // 两块画布的图都带上重画记号（跳过的画布不导出，不算）
  const [a, b] = useSubmitStore.getState().canvases
  for (const id of [a.id, b.id]) {
    s().switchCanvas(id)
    s().commit(literal('重画'), (d) => {
      const p = d.objects[0] as PanelObject
      p.overrides = [{ gid: 'figure', prop: 'frame', value: 'savefig' }]
    })
  }
  useSubmitStore.setState({ requirements: [{ ...rgb }] })
  expect(useSubmitStore.getState().requirements[0].state).toBe('pass')
})

describe('单个文件大小（ADR 0218 第 4 期 file_size_max）', () => {
  const sizeReq = () =>
    req({
      id: 'v2:s', check: 'file_size_max', relation: 'lte', value: 10, unit: 'MB', source_state: 'confirm', state: 'confirm',
      conditions: {}, file_size: { pass_max: 10_000_000, over_above: 10_485_760 },
    })
  const row = () => useSubmitStore.getState().requirements[0]
  const sized = (name: string, bytes: number) =>
    job('done', name, { outputs: [{ format: 'pdf', name, status: 'done', manifest: MANIFEST, error: null, bytes }] as unknown as ExportJob['outputs'] })

  async function seed(second: ExportJob) {
    await seedResult()
    useSubmitStore.setState({ requirements: [sizeReq()] })
    submissionCheckFolder.mockResolvedValue({ ok: true, existing: [] })
    submissionCheckReport.mockResolvedValue({ ok: true, name: '投稿核对报告.pdf' })
    submissionCheckExportStart
      .mockResolvedValueOnce(sized('Figure 1.pdf', 1_000))
      .mockResolvedValueOnce(second)
    exportState.mockImplementation(async (id: string) => (id.includes('Figure 1') ? sized('Figure 1.pdf', 1_000) : second))
  }
  const reportResult = () => submissionCheckReport.mock.calls.at(-1)![0].report.items[0].result

  it('写报告之前按真实字节判：超过的点名，报告与已保存页读同一行', async () => {
    await seed(sized('Figure 2.pdf', 20_000_000))
    await saveSubmission('/out')
    expect(row().per_canvas.map((p) => !!p.over)).toEqual([false, true])
    expect(reportResult()).toBe('图 2 超过上限')
  })
  it('重新保存：旧结论先撤掉，按这次的文件重判', async () => {
    await seed(sized('Figure 2.pdf', 20_000_000))
    await saveSubmission('/out')
    submissionCheckExportStart.mockReset()
    submissionCheckExportStart.mockImplementation(async () => {
      expect(row().per_canvas).toEqual([])
      return sized('Figure 1.pdf', 1_000)
    })
    exportState.mockImplementation(async () => sized('Figure 1.pdf', 1_000))
    await saveSubmission('/out')
    expect([row().state, reportResult()]).toEqual(['pass', '符合'])
  })
  it('部分失败：不说符合', async () => {
    await seed(job('failed', 'Figure 2.pdf'))
    await saveSubmission('/out')
    expect([row().state, row().source_state]).toEqual(['confirm', 'confirm'])
    expect(reportResult()).toBe('需要你确认')
  })
  it('保存失败：上一次的结论清掉', async () => {
    await seed(sized('Figure 2.pdf', 2_000))
    await saveSubmission('/out')
    expect(row().state).toBe('pass')
    submissionCheckFolder.mockResolvedValue({ ok: false, code: 'folder_unwritable' })
    await saveSubmission('/out')
    expect(row()).toMatchObject({ state: 'confirm', source_state: 'confirm', per_canvas: [] })
  })
  it('报告撞名后换个文件夹：结论撤掉', async () => {
    await seed(sized('Figure 2.pdf', 2_000))
    submissionCheckReport.mockResolvedValue({ ok: false, code: 'conflict' })
    await saveSubmission('/out')
    expect(row().state).toBe('pass')
    stopSaving()
    expect(row().state).toBe('confirm')
  })
})

describe('保存时转 CMYK（ADR 0256）', () => {
  const colorReq = () =>
    req({
      id: 'v2:c', check: null, relation: 'in', value: ['CMYK'], unit: null, color_mode: 'cmyk',
      source_state: 'confirm', state: 'confirm', conditions: {},
    })
  const row = () => useSubmitStore.getState().requirements[0]
  // 后端回执的真实形状：`color_space` 在每个 output 上
  const colored = (name: string, color_space?: 'cmyk' | 'rgb') =>
    job('done', name, {
      outputs: [{ format: 'pdf', name, status: 'done', manifest: MANIFEST, error: null, bytes: 9, ...(color_space ? { color_space } : {}) }],
    } as unknown as Partial<ExportJob>)
  const reportResult = () => submissionCheckReport.mock.calls.at(-1)![0].report.items[0].result

  async function seed(second: 'cmyk' | 'rgb' | undefined) {
    await seedResult()
    useSubmitStore.setState({ requirements: [colorReq()] })
    submissionCheckExportStart.mockImplementation(async (_f: string, r: { filename: string }) =>
      colored(`${r.filename}.pdf`, r.filename === 'Figure 2' ? second : 'cmyk'),
    )
    exportState.mockImplementation(async (id: string) =>
      id.includes('Figure 2') ? colored('Figure 2.pdf', second) : colored('Figure 1.pdf', 'cmyk'),
    )
  }
  const sentCmyk = () => submissionCheckExportStart.mock.calls.map((c) => c[2])

  it('默认发 cmyk；全部成品是 CMYK 才写符合，并带颜色会变', async () => {
    await seed('cmyk')
    expect([row().will_convert, row().state]).toEqual([true, 'confirm'])
    await saveSubmission('/out')
    expect(sentCmyk()).toEqual([true, true])
    expect([row().state, reportResult()]).toEqual(['pass', '符合 · 颜色略有变化'])
  })
  it('有一张回执是 rgb：按图点名', async () => {
    await seed('rgb')
    await saveSubmission('/out')
    expect([row().state, reportResult()]).toEqual(['confirm', '图 2 未能转为 CMYK'])
  })
  it('回执没带 color_space：不说符合', async () => {
    await seed(undefined)
    await saveSubmission('/out')
    expect([row().state, row().saved_color]).toEqual(['confirm', undefined])
  })
  it('改回 RGB：请求不带转换，仍写要另行转换', async () => {
    await seed(undefined)
    await act(async () => setSubmitColor('rgb'))
    await act(async () => setSubmitFormat('tiff'))
    await act(async () => useSubmitStore.setState({ requirements: [colorReq()] }))
    await saveSubmission('/out')
    expect(sentCmyk()).toEqual([false, false])
    expect([row().needs_conversion, row().will_convert]).toEqual([true, undefined])
  })
  it('存 PNG 不转', async () => {
    await seed(undefined)
    await act(async () => setSubmitFormat('png'))
    await saveSubmission('/out')
    expect(sentCmyk()).toEqual([false, false])
  })
  it('重新保存 / 停止：上一次的结论撤掉', async () => {
    await seed('cmyk')
    await saveSubmission('/out')
    stopSaving()
    expect([row().state, row().saved_color, row().will_convert]).toEqual(['confirm', undefined, true])
  })
  it('起步页的「色彩」行：按选中期刊问后端，迟到的旧回答不算数', async () => {
    await seedResult()
    let late: (v: string) => void = () => {}
    submissionCheckColorMode
      .mockImplementationOnce(() => new Promise((done) => (late = done)))
      .mockResolvedValue('rgb')
    const pick = (id: string) => useSubmitStore.setState({ journal: { id, label: id, binding: { id: 'journal-base-v1' } } })
    await act(async () => pick('first'))
    await act(async () => pick('second'))
    await act(async () => late('cmyk'))
    expect(useSubmitSaveStore.getState().cmykOnly).toBe(false)
    submissionCheckColorMode.mockResolvedValue('cmyk')
    await act(async () => pick('third'))
    expect(useSubmitSaveStore.getState().cmykOnly).toBe(true)
  })
})

describe('字体嵌入（ADR 0218 第 4 期 font_embedding）', () => {
  const fontReq = () =>
    req({
      id: 'v2:e', check: 'font_embedding', relation: 'in', value: ['embedded'], unit: null, source_state: 'confirm', state: 'confirm',
      conditions: {}, origin: { catalog: 'v2', fact_id: 'e', subject: 'font_embedding', quote: 'q', link: '', retrieved: '' },
    })
  const row = () => useSubmitStore.getState().requirements[0]
  const made = (name: string, embedded: string) =>
    job('done', name, {
      outputs: [{ format: 'pdf', name, status: 'done', error: null, manifest: { ...MANIFEST, checks: { size: 'verified', fonts_embedded: embedded } } }] as unknown as ExportJob['outputs'],
    })

  async function seed(first: string, second: string) {
    await seedResult()
    useSubmitStore.setState({ requirements: [fontReq()] })
    submissionCheckExportStart.mockResolvedValueOnce(made('Figure 1.pdf', first)).mockResolvedValueOnce(made('Figure 2.pdf', second))
    exportState.mockImplementation(async (id: string) => (id.includes('Figure 1') ? made('Figure 1.pdf', first) : made('Figure 2.pdf', second)))
  }

  it('写报告之前按成品判：没嵌入的点名', async () => {
    await seed('verified', 'failed')
    await saveSubmission('/out')
    expect(row().per_canvas.map((p) => !!p.unembedded)).toEqual([false, true])
    expect(submissionCheckReport.mock.calls.at(-1)![0].report.items[0].result).toBe('图 2 字体未嵌入')
  })

  it('全部嵌入才符合；重新保存、停止都先撤掉旧结论', async () => {
    await seed('verified', 'not_applicable')
    await saveSubmission('/out')
    expect(row().state).toBe('pass')
    submissionCheckExportStart.mockReset()
    submissionCheckExportStart.mockImplementation(async () => {
      expect([row().state, row().per_canvas]).toEqual(['confirm', []])
      throw new Error('boom')
    })
    await saveSubmission('/out')
    expect(submissionCheckExportStart).toHaveBeenCalled()
    expect(row().state).toBe('confirm')
    useSubmitStore.setState({ requirements: [{ ...fontReq(), source_state: 'preflight', state: 'pass', per_canvas: [{ canvas: 'x', state: 'pass' }] }] })
    stopSaving()
    expect([row().state, row().per_canvas]).toEqual(['confirm', []])
  })

  it('选位图：结果一到就不适用，选 PDF 时原样', async () => {
    await seedResult()
    useSubmitStore.setState({ requirements: [fontReq()] })
    expect(row().state).toBe('confirm')
    setSubmitFormat('tiff')
    useSubmitStore.setState({ requirements: [fontReq()] })
    expect(row().state).toBe('not_applicable')
  })
})
