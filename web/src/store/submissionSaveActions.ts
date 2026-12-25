/**
 * 投稿核对「保存到文件夹」（ADR 0216 §二.4 / §八.5，高级功能 `submission-pack`）：
 * 一块画布导出一个文件进用户选的文件夹 → 量（导出服务自带的 manifest 核验）→ 写核对报告 PDF。
 *
 * * 导出走同一个导出服务（`/api/pro/submission-check/export/start` → `/api/export/state`），**不碰导出对话框的全局作业**
 *   （`exportStore`），也不改项目的导出位置设置。
 * * 撞名先问：写第一个文件之前先问一次文件夹（`/api/pro/submission-check/folder`），这次要写的全部文件名里撞上的
 *   一次列全，问「替换」还是换个文件夹；选替换才按 `replace` 写。导出作业本身仍是 `overwrite: ask`（问过之后又冒出来的
 *   同名照样停下来问），不会悄悄盖掉没问过的文件。
 * * 「停止」取消正在跑的那一个作业，回到结果页；已经写进文件夹的文件留着（和普通导出一样）。
 * * 任何一步失败都只说一句（不弹窗、不报红）；没导出的图在报告里照实写「没导出」。
 * * 这里没有权益判断：置灰只是画法，权威在后端两条路由。
 */
import { create } from 'zustand'
import { t as translate } from '@/i18n'
import {
  cancelExport,
  exportState,
  submissionCheckColorMode,
  submissionCheckExportStart,
  submissionCheckFolder,
  submissionCheckReport,
  type ExportJob,
  type SubmissionReportDoc,
} from '@/lib/api'
import { isDesktop, pickDirectory } from '@/lib/desktop'
import { outputName } from '@/lib/exportName'
import { embedsStaticPdf, judgeColorRows, judgeSavedColorRows, savesAsCmyk } from '@/lib/journalColors'
import { judgeFileSizeRows } from '@/lib/journalFileSize'
import { judgeFormatRows } from '@/lib/journalFormats'
import { exportImageKinds } from '@/lib/exportImageKinds'
import { buildExportRequest } from '@/lib/exportRequest'
import { captureExportSources } from '@/lib/exportSources'
import type { RasterKind } from '@/lib/rasterKind'
import { journalSources } from '@/lib/journals'
import {
  buildSubmitReport,
  reportDate,
  savedFileOf,
  submitExportDefaults,
  submitFileBases,
  submitTargetNames,
  type SubmitFormat,
  type SubmitNaming,
  type SubmitReport,
  type SubmitSavedFile,
} from '@/lib/submitReport'
import { canvasToDoc, type FigureDocument } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { useJournalCatalogStore } from './journalCatalogStore'
import { useRenderStore } from './renderStore'
import { columnChoices, isJudged, useSubmitStore } from './submissionCheckActions'

const st = (key: string, values?: Record<string, unknown>) =>
  translate(`submissionCheck.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/** 结果页之后的三个画面：报告预览 / 保存中 / 存好了。null = 还在结果页 */
export type SubmitSaveView = 'report' | 'saving' | 'saved' | null
export type SubmitSaveStep = 'export' | 'measure' | 'report'
export type SubmitSaveFailure = 'not_licensed' | 'invalid_folder' | 'folder_unwritable' | 'failed'

interface SaveState {
  naming: SubmitNaming
  format: SubmitFormat
  ppi: number
  /** 只收 CMYK 的刊：保存成 CMYK（默认）还是照旧 RGB（ADR 0256） */
  color: 'cmyk' | 'rgb'
  /** 这本刊只收 CMYK：起步页才给「颜色」那一行 */
  cmykOnly: boolean
  view: SubmitSaveView
  step: SubmitSaveStep
  /** 正在导出第几张（1 起），清单上的「图 2 / 4」 */
  current: number
  total: number
  folder: string | null
  files: SubmitSavedFile[]
  reportName: string | null
  /** 文件夹里已有同名文件：停下问替换还是换个文件夹 */
  conflict: string[] | null
  failure: SubmitSaveFailure | null
  seq: number
}

const INITIAL: Omit<SaveState, 'seq'> = {
  naming: 'figure',
  format: 'pdf',
  ppi: 600,
  color: 'cmyk',
  cmykOnly: false,
  view: null,
  step: 'export',
  current: 0,
  total: 0,
  folder: null,
  files: [],
  reportName: null,
  conflict: null,
  failure: null,
}

export const useSubmitSaveStore = create<SaveState>(() => ({ ...INITIAL, seq: 0 }))

/** 要保存的（没跳过的）画布里实际包含的图类并集；任何一张画布有未定的、或一张面板都没有 = null（ADR 0227 §六） */
function submitImageKinds(canvases: readonly { id: string; skipped?: unknown }[]): Set<RasterKind> | null {
  const render = useRenderStore.getState()
  const all = new Set<RasterKind>()
  for (const c of canvases) {
    if (c.skipped) continue
    const objects = liveDoc(c.id)?.objects
    if (!objects) return null
    if (!objects.some((o) => o.type === 'panel' && !o.hidden)) continue // 没有面板的画布不影响别的
    const kinds = exportImageKinds(objects, render)
    if (!kinds) return null
    for (const k of kinds) all.add(k)
  }
  return all.size ? all : null
}

// 打开 / 关上对话框、换期刊：保存状态整个重来；格式初值跟着期刊走（journalExport 的建议）
/** 最近一次算给保存状态的初值：用户没动过格式 / ppi（还等于它）时，画布列表填好之后才重算（ADR 0227 §六） */
let appliedDefaults: { format: SubmitFormat; ppi: number } | null = null

useSubmitStore.subscribe((s, prev) => {
  if (s.open !== prev.open || s.journal !== prev.journal) {
    const d = submitExportDefaults(s.journal?.binding, submitImageKinds(s.canvases))
    appliedDefaults = d
    useSubmitSaveStore.setState((x) => ({ ...INITIAL, format: d.format, ppi: d.ppi, naming: s.open !== prev.open ? 'figure' : x.naming, seq: x.seq + 1 }))
  } else if (s.canvases !== prev.canvases && s.canvases.length && appliedDefaults) {
    // 打开 / 换期刊时画布列表还是空的（核对跑完才填），图类那时算不出来：填好之后补算一次，
    // 但用户已经改过格式 / ppi（不再等于上次算给他的初值）就不动
    const cur = useSubmitSaveStore.getState()
    if (cur.format === appliedDefaults.format && cur.ppi === appliedDefaults.ppi) {
      const d = submitExportDefaults(s.journal?.binding, submitImageKinds(s.canvases))
      appliedDefaults = d
      useSubmitSaveStore.setState({ format: d.format, ppi: d.ppi })
    }
  } else if (s.phase !== 'result' && prev.phase === 'result') {
    useSubmitSaveStore.setState((x) => ({ view: null, conflict: null, failure: null, seq: x.seq + 1 }))
  }
  // 文件格式、色彩模式那几条由「这次保存出什么文件」判（上面已经把格式初值定好；格式只在起步页能改）
  if (s.journal !== prev.journal && s.journal) void askColorMode(s.journal.id)
  if (s.requirements !== prev.requirements && s.requirements.length) {
    const { format, color } = useSubmitSaveStore.getState()
    const staticPdf = s.canvases.some((c) => {
      const doc = c.skipped ? null : liveDoc(c.id)
      return !!doc && embedsStaticPdf(doc)
    })
    const judged = judgeColorRows(judgeFormatRows(s.requirements, format), format, staticPdf, color)
    if (judged !== s.requirements) useSubmitStore.setState({ requirements: judged })
  }
})

/** 起步页问这本刊要不要给「颜色」那一行；问不到就不给（保存时照核对结果里的归类办） */
async function askColorMode(journalId: string): Promise<void> {
  const mode = await submissionCheckColorMode(journalId).catch(() => null)
  if (useSubmitStore.getState().journal?.id === journalId) useSubmitSaveStore.setState({ cmykOnly: mode === 'cmyk' })
}

export function setSubmitColor(color: 'cmyk' | 'rgb'): void {
  useSubmitSaveStore.setState({ color })
}

export function setSubmitNaming(naming: SubmitNaming): void {
  useSubmitSaveStore.setState({ naming })
}

export function setSubmitFormat(format: SubmitFormat): void {
  useSubmitSaveStore.setState({ format })
}

export function showSubmitReport(show: boolean): void {
  if (useSubmitSaveStore.getState().view === 'saving') return
  useSubmitSaveStore.setState({ view: show ? 'report' : null, failure: null })
}

/** 还有图没选栏宽：保存灰着（§五） */
export function pendingColumnFigures(): number[] {
  const s = useSubmitStore.getState()
  return s.canvases.flatMap((c, i) => (!c.skipped && columnChoices(s.requirements, c.id).some((ch) => ch.judged) ? [i + 1] : []))
}

/** 每块画布此刻的文档（激活画布取 `doc`，其余取快照） */
function liveDoc(id: string): FigureDocument | null {
  const d = useDocumentStore.getState()
  if (id === d.activeCanvasId) return d.doc
  const c = d.canvases.find((x) => x.id === id)
  return c ? canvasToDoc(c) : null
}

/** 按这次写出的文件给单个文件大小那一行下结论；null = 撤掉上一次的结论 */
function judgeSavedSizes(files: readonly SubmitSavedFile[] | null): void {
  const { requirements } = useSubmitStore.getState()
  const judged = judgeFileSizeRows(requirements, files)
  if (judged !== requirements) useSubmitStore.setState({ requirements: judged })
}

/** 按这次成品的色彩模式给「只收 CMYK」那一行下结论；null = 撤掉上一次的结论 */
function judgeSavedColors(files: readonly SubmitSavedFile[] | null): void {
  const { requirements } = useSubmitStore.getState()
  const judged = judgeSavedColorRows(requirements, files)
  if (judged !== requirements) useSubmitStore.setState({ requirements: judged })
}

/** 报告的输入（预览与写文件同一份） */
export function currentReport(saved?: ReadonlyMap<string, SubmitSavedFile>): SubmitReport | null {
  const s = useSubmitStore.getState()
  const v = useSubmitSaveStore.getState()
  if (!s.journal) return null
  const catalog = useJournalCatalogStore.getState()
  let v1: ReturnType<typeof journalSources> | null = null
  try {
    v1 = journalSources(s.journal.id, catalog.catalog)
  } catch {
    v1 = null // 只在 v2 里的刊
  }
  const canvases = s.canvases.map((c) => {
    const doc = liveDoc(c.id)
    return { id: c.id, name: c.name, skipped: c.skipped, pageMm: [doc?.page.w ?? c.fromW, doc?.page.h ?? 0] as [number, number] }
  })
  return buildSubmitReport({
    journal: { id: s.journal.id, label: s.journal.label },
    date: reportDate(),
    canvases,
    bases: submitFileBases(canvases.map((c) => c.name), v.naming, [st('report.fileName')]),
    format: v.format,
    requirements: s.requirements,
    done: s.done,
    isJudged,
    v1Sources: v1,
    assetBase: catalog.assetBase,
    saved,
  })
}

const knownFailure = (code: string): SubmitSaveFailure =>
  code === 'not_licensed' || code === 'invalid_folder' || code === 'folder_unwritable' ? code : 'failed'

const TERMINAL = new Set(['done', 'partial', 'failed', 'conflict', 'cancelled', 'unknown'])
const POLL_MS = 250
/** 状态请求连续失败多少次算「问不到了」（每次隔 POLL_RETRY_MS，约 20 秒） */
const POLL_MAX_MISSES = 40
const POLL_RETRY_MS = 500

/** 一个作业跑到终局；被停止 / 被新一轮取代时取消它、回 null */
async function waitJob(jobId: string, seq: number): Promise<ExportJob | null | 'lost'> {
  let misses = 0
  for (;;) {
    if (useSubmitSaveStore.getState().seq !== seq) {
      void cancelExport(jobId).catch(() => undefined)
      return null
    }
    let job: ExportJob | null = null
    try {
      job = await exportState(jobId)
      misses = 0
    } catch {
      // 一次状态请求失败不是导出的结论：作业还在服务器上跑，接着问；一直问不到才放弃（`lost`）
      misses += 1
      if (misses >= POLL_MAX_MISSES) return 'lost'
    }
    if (job && TERMINAL.has(job.status)) return job
    await new Promise((r) => setTimeout(r, misses ? POLL_RETRY_MS : POLL_MS))
  }
}

/** 期刊库截图（webp）→ PNG base64：后端父进程不解 webp。取不到就不带截图（报告退回原话） */
export async function snapshotPng(src: string): Promise<string | null> {
  try {
    const img = new Image()
    img.decoding = 'async'
    const loaded = new Promise<void>((resolve, reject) => {
      img.onload = () => resolve()
      img.onerror = () => reject(new Error('snapshot'))
    })
    img.src = src
    await loaded
    const canvas = document.createElement('canvas')
    canvas.width = img.naturalWidth
    canvas.height = img.naturalHeight
    const ctx = canvas.getContext('2d')
    if (!ctx || !canvas.width || !canvas.height) return null
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, canvas.width, canvas.height)
    ctx.drawImage(img, 0, 0)
    const url = canvas.toDataURL('image/png')
    const comma = url.indexOf(',')
    return url.startsWith('data:image/png') && comma > 0 ? url.slice(comma + 1) : null
  } catch {
    return null
  }
}

async function reportDoc(report: SubmitReport): Promise<SubmissionReportDoc> {
  const cache = new Map<string, Promise<string | null>>()
  const items = await Promise.all(
    report.items.map(async (it) => {
      let snapshot: string | null = null
      if (it.snapshotSrc) {
        if (!cache.has(it.snapshotSrc)) cache.set(it.snapshotSrc, snapshotPng(it.snapshotSrc))
        snapshot = await cache.get(it.snapshotSrc)!
      }
      return { name: it.name, want: it.want, result: it.result, quote: it.quote, source: it.source, snapshot }
    }),
  )
  return { ...report, items }
}

/**
 * 保存到 `folder`：逐块画布导出 → 量 → 写报告。`overwrite: 'replace'` = 用户在撞名时选了替换。
 * 结束时 `view` 是 `saved`（可能部分图没导出、报告没写成，都照实记着），或回结果页带一句 `failure`。
 */
export async function saveSubmission(folder: string, overwrite: 'ask' | 'replace' = 'ask'): Promise<void> {
  const s = useSubmitStore.getState()
  if (!s.journal || s.phase !== 'result' || s.busy || pendingColumnFigures().length) return
  const seq = useSubmitSaveStore.getState().seq + 1
  const v = useSubmitSaveStore.getState()
  const todo = s.canvases.filter((c) => !c.skipped)
  judgeSavedSizes(null)
  judgeSavedColors(null)
  const cmyk = savesAsCmyk(s.requirements, v.format, v.color)
  useSubmitSaveStore.setState({
    seq,
    view: 'saving',
    step: 'export',
    current: 0,
    total: todo.length,
    folder,
    files: [],
    reportName: null,
    conflict: null,
    failure: null,
  })
  const live = () => useSubmitSaveStore.getState().seq === seq
  const reportBase = st('report.fileName')
  const bases = submitFileBases(s.canvases.map((c) => c.name), v.naming, [reportBase])
  if (overwrite === 'ask') {
    const pre = await submissionCheckFolder(folder, submitTargetNames(s.canvases, bases, v.format, reportBase)).catch(
      () => ({ ok: false as const, code: 'failed' }),
    )
    if (!live()) return
    if (!pre.ok) {
      useSubmitSaveStore.setState({ view: null, failure: knownFailure(pre.code) })
      return
    }
    if (pre.existing.length) {
      useSubmitSaveStore.setState({ conflict: pre.existing })
      return
    }
  }
  const documentId = useDocumentStore.getState().documentId
  const files: SubmitSavedFile[] = []
  let k = 0
  for (const [i, c] of s.canvases.entries()) {
    if (c.skipped) continue
    k += 1
    useSubmitSaveStore.setState({ current: k })
    const doc = liveDoc(c.id)
    const name = outputName(bases[i], v.format)
    if (!doc) {
      files.push({ canvasId: c.id, name, status: 'failed', manifest: null, mm: null })
      continue
    }
    const built = buildExportRequest({
      scope: 'canvas',
      formats: [v.format],
      filename: bases[i],
      ppi: v.ppi,
      overwrite,
      documentId,
      ...captureExportSources(doc),
    })
    let job: ExportJob | null = null
    try {
      const started = await submissionCheckExportStart(folder, built.request, cmyk)
      if (!live()) {
        // 停止时作业已经起了：把它取消掉，不让它在背后写完
        if ('job_id' in started) void cancelExport(started.job_id).catch(() => undefined)
        return
      }
      if ('ok' in started && started.ok === false) {
        useSubmitSaveStore.setState({ view: null, failure: knownFailure(started.code) })
        return
      }
      const waited = await waitJob((started as ExportJob).job_id, seq)
      if (waited === 'lost') {
        // 问不到作业状态：文件可能照样写成了，这时写一份「没导出」的报告就是说错话。停下说一句，让用户再保存一次
        if (live()) useSubmitSaveStore.setState({ view: null, failure: 'failed' })
        return
      }
      job = waited
    } catch {
      job = null
      if (!live()) return
    }
    if (!live()) return
    if (job?.status === 'conflict') {
      const names = (job as ExportJob & { conflicts?: string[] }).conflicts
      useSubmitSaveStore.setState({ conflict: names?.length ? names : [name], files })
      return
    }
    const output = job?.outputs?.find((o) => o.format === v.format)
    files.push(savedFileOf(c.id, job?.status === 'done' || job?.status === 'partial' ? output : undefined, name))
    useSubmitSaveStore.setState({ files: [...files] })
  }
  // 量：导出服务已在每个作业里核验过（manifest），这一步只是把结果对上
  useSubmitSaveStore.setState({ step: 'measure' })
  const saved = new Map(files.map((f) => [f.canvasId, f]))
  // 已保存页与核对报告读同一份判过的行
  judgeSavedSizes(files)
  judgeSavedColors(files)
  useSubmitSaveStore.setState({ step: 'report' })
  const report = currentReport(saved)
  let reportName: string | null = null
  if (report) {
    const doc = await reportDoc(report)
    if (!live()) return
    const res = await submissionCheckReport({ folder, filename: reportBase, overwrite, report: doc }).catch(
      () => ({ ok: false as const, code: 'report_failed' }),
    )
    if (!live()) return
    if (res.ok) reportName = res.name
    else if (res.code === 'conflict') {
      useSubmitSaveStore.setState({ conflict: [outputName(reportBase, 'pdf')], files })
      return
    }
  }
  useSubmitSaveStore.setState({ view: 'saved', files, reportName })
}

/** 撞名时选「替换」：从头再写一遍（已写过的同名文件一起换成这次的） */
export function replaceAndSave(): Promise<void> {
  const folder = useSubmitSaveStore.getState().folder
  if (!folder) return Promise.resolve()
  return saveSubmission(folder, 'replace')
}

/** 「停止」/ 撞名时「换个文件夹」：取消正在跑的作业，回到结果页 */
export function stopSaving(): void {
  judgeSavedSizes(null)
  judgeSavedColors(null)
  useSubmitSaveStore.setState((x) => ({ seq: x.seq + 1, view: null, conflict: null }))
}

/**
 * 「保存到文件夹…」：桌面版弹系统的选文件夹对话框，选了就开始存（取消什么都不做）；
 * 浏览器 / 远程引擎回 `'browse'`，由对话框挂目录浏览器（服务器不一定和浏览器在同一台机器上）。
 */
export async function chooseFolderAndSave(): Promise<'browse' | 'picked' | 'cancelled'> {
  if (!isDesktop()) return 'browse'
  const dir = await pickDirectory(st('save.pickTitle'))
  if (!dir) return 'cancelled'
  void saveSubmission(dir)
  return 'picked'
}
