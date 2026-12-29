/**
 * 拖 / 粘贴文件进画布：每一样东西按类型接住（ADR 0176）。
 *
 * 图片（PNG / JPG / TIFF / PDF / SVG）的路径是「字节上传 → 后端按内容验证并复制进项目文件夹 → 成为素材 → 放到落点」，
 * 复用素材扫描（`assetStore.load`）与 `addPanelToCanvas`（恢复门的 `deferUserEntry` 因此自动生效），不另造对象模型。
 * 桌面壳与浏览器走同一条：`DataTransfer.files` 里有名字与字节（壳的原生拖放处理是关掉的，`disable_drag_drop_handler`）。
 *
 * 任何失败出口只落三种结局（产品负责人 2026-11-10）：静默做完并说一句；一句话 + 一个主按钮直接完成用户原来想做的事；
 * 真做不了就「发送问题反馈」。本模块不出现纯文字报错，也没有「请去某处做某事」。
 */
import { formatMessage, literal, msg, type UiMessage } from '@/i18n'
import { ApiError, backendCodeMsg, backendErrorMsg, importAsset, originLayerReason, originRefusalHint, type ImportedAsset } from '@/lib/api'
import { ellipsizeName } from '@/lib/middleEllipsis'
import { originEnabled } from '@/lib/originSwitch'
import type { CanvasDropPlace } from '@/lib/canvasScriptDrop'
import { checkpointChartUpgrade } from '@/lib/chartUpgrade'
import { SCHEMA_PROJECT } from '@/types/document'
import { foreignLanguageOf } from '@/lib/foreignScript'
import { isNotebookName, isScriptName } from '@/lib/scriptImport'
import { useAssetStore } from '@/store/assetStore'
import { finishActiveGesture, runDiscreteAction } from '@/store/gestureCoordinator'
import { useDiagSendStore } from '@/store/diagSendStore'
import { chooseOriginPage, originPreviewSlice } from '@/store/originPagePicker'
import { showOriginPageReference } from '@/store/originPageReference'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { deferUserEntry, takeDeferredEntryOutcome } from '@/store/documentRestore'
import { captureDocumentRevision, useDocumentStore } from '@/store/documentStore'
import { askConfirm, useUiStore, type StatusAction } from '@/store/uiStore'
import { addPanelToCanvas, openFastEdit } from '@/store/workspace'

/** 一个文件在画布上该怎么接 */
export type IntakeKind =
  /** 素材扫描认的图片（PNG / JPG / TIFF / PDF / SVG）：上传、成为素材、放上画布 */
  | 'asset'
  | 'script'
  /** Jupyter 笔记本（`.ipynb`，ADR 0179）：抽成同名 `.py` 再运行 */
  | 'notebook'
  /** R / MATLAB 脚本：打开所在项目并提议「生成可编辑版本」 */
  | 'foreign'
  /** 项目包（`.tavotto` / `.magplot` / zip）：走顶栏「导入项目包」同一条流程 */
  | 'package'
  /** 别的图片格式（WebP / GIF / BMP…）：素材扫描不认，如实说清 */
  | 'otherImage'
  | 'other'

/** 素材扫描认的图片后缀（与后端 `assetimport.EXTENSIONS` / `project_refresh` 同一份，`canvasFileIntake.test.ts` 钉住） */
export const ASSET_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.tif', '.tiff', '.pdf', '.svg'] as const
const ASSET_MIMES = new Set(['image/png', 'image/jpeg', 'image/tiff', 'image/svg+xml', 'application/pdf'])
const PACKAGE_EXTENSIONS = ['.tavotto', '.magplot', '.zip'] as const
/**
 * 空项目画布「选择文件…」收哪些：只列靠**字节**就能走完导入链路的（图片上传、笔记本由后端抽成 .py、项目包）。
 * `.py` / R / MATLAB 要知道它在哪个文件夹才能运行，页面的文件选择框给不出路径，不列。
 */
export const PICKABLE_ACCEPT = [...ASSET_EXTENSIONS, '.ipynb', ...PACKAGE_EXTENSIONS].join(',')
const OTHER_IMAGE_EXTENSIONS = ['.webp', '.gif', '.bmp', '.heic', '.heif', '.avif', '.ico', '.jfif']

const extOf = (name: string) => {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot).toLowerCase() : ''
}

export function intakeKindOf(file: { name: string; type?: string }): IntakeKind {
  const ext = extOf(file.name)
  if (ext === '.opju' && originEnabled()) return 'asset'
  if ((ASSET_EXTENSIONS as readonly string[]).includes(ext)) return 'asset'
  if (isScriptName(file.name)) return 'script'
  if (isNotebookName(file.name)) return 'notebook'
  if (foreignLanguageOf(file.name)) return 'foreign'
  if ((PACKAGE_EXTENSIONS as readonly string[]).includes(ext)) return 'package'
  if (OTHER_IMAGE_EXTENSIONS.includes(ext)) return 'otherImage'
  // 没有认得的后缀（剪贴板截图、网页拖下来的图）：看媒体类型
  const mime = (file.type ?? '').toLowerCase()
  if (ASSET_MIMES.has(mime)) return 'asset'
  if (mime.startsWith('image/')) return 'otherImage'
  return 'other'
}

/**
 * 被拖进来的**文件夹**里，名字以 `.tavotto` 结尾的那些（ADR 0211 第二期：项目里的排版是 `tavottofile/<名>.tavotto/` 目录）。
 * `intakeKindOf` 只看扩展名，会把这种文件夹当成项目包去导入、再报一个看不懂的失败；调用方先用它剔掉。
 * 必须在 drop 事件里同步调（事件返回后 `DataTransfer` 读不到）。
 */
export function layoutFolderNames(items: DropItems | undefined): Set<string> {
  const out = new Set<string>()
  for (const item of Array.from(items ?? [])) {
    if (item.kind !== 'file') continue
    const entry = item.webkitGetAsEntry?.()
    if (entry?.isDirectory && extOf(entry.name) === '.tavotto') out.add(entry.name)
  }
  return out
}
type DropItems = NonNullable<import('./scriptImport').DropData['items']>

export interface IntakePlan {
  assets: File[]
  scripts: File[]
  notebooks: File[]
  foreign: File[]
  packages: File[]
  /** 接不住的：别的图片格式 / 数据文件 / 未知 */
  unsupported: { name: string; image: boolean }[]
}

export function planIntake(files: readonly File[]): IntakePlan {
  const plan: IntakePlan = { assets: [], scripts: [], notebooks: [], foreign: [], packages: [], unsupported: [] }
  for (const f of files) {
    switch (intakeKindOf(f)) {
      case 'asset':
        plan.assets.push(f)
        break
      case 'script':
        plan.scripts.push(f)
        break
      case 'notebook':
        plan.notebooks.push(f)
        break
      case 'foreign':
        plan.foreign.push(f)
        break
      case 'package':
        plan.packages.push(f)
        break
      case 'otherImage':
        plan.unsupported.push({ name: f.name, image: true })
        break
      default:
        plan.unsupported.push({ name: f.name, image: false })
    }
  }
  return plan
}

/* ----------------------------- 说话的两个出口 ----------------------------- */

/**
 * 「发送问题反馈」作为 toast 的主按钮：本机备包的对话框（`diagSendStore`），不发送。
 * 引擎说此入口关着（`capability === null`，用户 / 部署关掉了）时不给按钮——那是用户自己关的，不是我们漏了。
 */
export function feedbackAction(): StatusAction | undefined {
  if (useDiagSendStore.getState().capability === null) return undefined
  return {
    label: msg('settings.diagnostics.send.cardButton', undefined, 'dialogs'),
    run: () => useDiagSendStore.getState().setOpen(true),
  }
}

/** 带动作的拖放提示归这个主人：「不在当前项目里 · 打开它所在的项目」说的是当时那个项目，切走后由 projectStore 撤掉 */
export const CANVAS_DROP_OWNER = 'canvas.drop'

export const sayDrop = (key: string, values: Record<string, unknown>, tone: 'done' | 'error', action?: StatusAction) =>
  useUiStore.getState().setStatus(msg(`canvasDrop.${key}`, values, 'workspace'), tone, action ? { action, owner: CANVAS_DROP_OWNER } : undefined)

/** 接不住的：一句话 + 「发送问题反馈」 */
export interface IntakeProblem {
  name: string
  /** 后端 / 网络说的原因（已是描述符）；没有 = 类型本身接不住 */
  reason?: UiMessage
  image?: boolean
  action?: StatusAction
  /** 后端的英文原因：主句里不露出，收在「详情」里 */
  detail?: string
  /** 单个文件没放进去时放在提示第二行的那句（要读得全，不截断） */
  hint?: UiMessage
}

const combined = (first: UiMessage, next: UiMessage) =>
  msg('canvasDrop.combinedNotices', { first, next }, 'workspace')

const detailsAction = (name: string, detail: string, sentence?: UiMessage): StatusAction => ({
  label: msg('notice.details', undefined, 'common'),
  run: () => void askConfirm({
    title: literal(name),
    body: sentence ?? literal(detail),
    note: sentence ? literal(detail) : undefined,
    confirmLabel: msg('actions.copy', undefined, 'common'),
    cancelLabel: msg('actions.close', undefined, 'common'),
  }).then((copy) => {
    if (copy) void navigator.clipboard.writeText(sentence ? `${formatMessage(sentence)}\n${detail}` : detail)
  }),
})

/** 长文件名中间省略（中日韩按两格算）：第一行最多两行高 */
const shortName = (name: string) =>
  ellipsizeName(name, (s) => [...s].reduce((w, c) => w + (c > '\u2e7f' ? 2 : 1), 0), 40)

/** 保留失败操作的主按钮，也别漏掉同批已放上画布的图页警告。 */
export function reportProblems(problems: readonly IntakeProblem[], notice?: UiMessage): boolean {
  if (!problems.length) return false
  const [p] = problems
  const many = problems.length > 1
  const oldOrigin = originEnabled() && !many && !p.reason && extOf(p.name) === '.opj'
  const error = many
    ? msg('canvasDrop.importFailedMany', { count: problems.length }, 'workspace')
    : p.reason
      ? msg('canvasDrop.importFailed', p.hint
        ? { name: shortName(p.name), reason: literal('') }
        : { name: p.name, reason: p.reason }, 'workspace')
      : msg(
          oldOrigin ? 'canvasDrop.unsupportedOpj' : p.image ? 'canvasDrop.unsupportedImage' : 'canvasDrop.unsupportedType',
          { name: p.name },
          'workspace',
        )
  // 旧版 Origin 工程用户自己就能转，不必引去发反馈
  const first = oldOrigin ? undefined : (!many && p.reason && p.action) || feedbackAction()
  const details = !many && p.detail ? detailsAction(p.name, p.detail, p.hint && p.reason) : undefined
  const action = first ?? details
  useUiStore.getState().setStatus(notice ? combined(error, notice) : error, 'error',
    action
      ? { action, ...(first && details && { secondaryAction: details }), ...(!many && p.hint && { subline: p.hint }) }
      : undefined)
  return true
}

/* ------------------------------ 图片上传并放置 ------------------------------ */

// In display order. Saved histogram counts are complete, so they have no omission code.
const originNotices = [
  ['axis_break', 'axisBreaks', 'originAxisBreaks'],
  ['calendar_ticks', 'numericDateAxes', 'originNumericDateAxes'],
  ['stored_box_statistics', 'storedBoxStatistics', 'originStoredBoxStatistics'],
  [null, 'storedHistogramCounts', 'originStoredHistogramCounts'],
  ['native_range_controls', 'nativeRangeControls', 'originRangeControls'],
  ['reference_lines', 'missingReferenceLines', 'originReferenceLines'],
  ['reference_lines_unread', 'unreadReferenceLines', 'originReferenceLinesUnread'],
  ['centroid_symbol', 'centroidSymbols', 'originCentroidSymbol'],
  ['stack_labels', 'stackLabels', 'originStackLabels'],
  ['unresolved_caption', 'unresolvedCaptions', 'originUnresolvedCaptions'],
  ['text_appearance', 'approximateTextStyles', 'originTextAppearance'],
  ['unresolved_table', 'unresolvedTables', 'originUnresolvedTables'],
  ['table_appearance', 'approximateTableStyles', 'originTableAppearance'],
  ['caption_defaults', 'captionDefaults', 'originCaptionDefaults'],
  ['box_layout', 'approximateBoxLayouts', 'originBoxLayout'],
  ['bar_width', 'estimatedBarWidths', 'originEstimatedBarWidth'],
  ['bar_map_appearance', 'approximateBarMaps', 'originBarMapAppearance'],
  ['axis_format', 'axisFormatDefaults', 'originAxisFormatDefaults'],
  ['raster_display', 'rasterDisplays', 'originRasterDisplays'],
  ['surface_appearance', 'surfaceAppearances', 'originSurfaceAppearances'],
  ['drawing_overlay', 'drawingOverlays', 'originDrawingOverlays'],
  ['symbol_appearance', 'simplifiedSymbols', 'originSymbolAppearance'],
  ['plot_order', 'plotOrders', 'originPlotOrder'],
  ['density_estimate', 'densityEstimates', 'originDensityEstimate'],
  ['colorbar_style', 'colorbarStyleDefaults', 'originColorbarStyleDefaults'],
] as const

type OriginNotices = Partial<Record<(typeof originNotices)[number][1], string[]>>

export interface PlaceResult extends OriginNotices {
  /** 放上画布（或排进恢复门队列）的素材名 */
  placed: string[]
  problems: IntakeProblem[]
  /** 只打开了一层的图页，按没打开的层数归组。 */
  hiddenLayers?: Record<number, string[]>
  /** 中途换了项目：这一批作废，什么都不说（A 项目的响应绝不落进 B） */
  aborted: boolean
}

export const reasonOf = (e: unknown): UiMessage =>
  e instanceof ApiError || (e instanceof Error && e.message) ? backendErrorMsg(e) : literal(String(e))

type IntakeAsset = { name: string; asset: ImportedAsset; separateCanvas?: boolean }

async function importWithOriginSelection(file: File, name: string, project: string, moved: () => boolean, problems: IntakeProblem[]) {
  let digest: string | undefined
  const epoch = captureProjectEpoch()
  function recordFailure(error: unknown, displayName: string, selectedPage?: string) {
    const params = error instanceof ApiError && error.body.code === 'origin_import_unsupported' ? error.body.params : undefined
    const { page, preview, detail: stored } = (params ?? {}) as Record<string, unknown>
    const png = typeof page === 'string' && (!selectedPage || page === selectedPage) ? originPreviewSlice(file, preview) : null
    const action = png ? {
      label: msg('topbar.viewOriginThumbnail', undefined, 'workspace'),
      run: () => {
        if (epoch.still() && !moved()) showOriginPageReference({ kind: 'thumbnail', name: `${name} · ${page}`, png })
      },
    } : undefined
    const detail = typeof stored === 'string' ? stored : undefined
    const hint = params ? originRefusalHint(params as Record<string, unknown>) : undefined
    problems.push({ name: displayName, reason: reasonOf(error), ...(action && { action }), ...(detail && { detail }), ...(hint && { hint }) })
  }
  async function open(page?: string, layer?: number) {
    if (digest) {
      try {
        return await importAsset({ originSha256: digest }, name, project, page, layer)
      } catch (error) {
        if (moved() || !(error instanceof ApiError) || error.body.code !== 'origin_import_source_unavailable') throw error
        digest = undefined
      }
    }
    return importAsset(file, name, project, page, layer)
  }

  async function openPage(pageName?: string) {
    try {
      return await open(pageName)
    } catch (error) {
      if (moved() || !(error instanceof ApiError) || error.body.code !== 'origin_layer_required') throw error
      const { page, layers, total } = (error.body.params ?? {}) as Record<string, unknown>
      if (typeof page !== 'string' || (pageName && page !== pageName) ||
        typeof total !== 'number' || !Number.isSafeInteger(total) || total < 2 ||
        !Array.isArray(layers) || !layers.length || !layers.every(n => Number.isSafeInteger(n) && n >= 1 && n <= total)) throw error
      const [layer] = await chooseOriginPage(page, layers.map(String), file, undefined, {
        total,
        missing: total - layers.length,
        reason: originLayerReason(error.body.params as Record<string, unknown>),
      })
      if (moved() || !layer) return null
      return open(page, Number(layer))
    }
  }

  let selected: string[]
  try {
    const asset = await openPage()
    return asset ? [{ name: file.name, asset }] : []
  } catch (error) {
    if (moved()) throw error
    if (!(error instanceof ApiError) || error.body.code !== 'origin_page_required') {
      recordFailure(error, file.name)
      return []
    }
    const { pages, previews } = (error.body.params ?? {}) as Record<string, unknown>
    if (!Array.isArray(pages) || !pages.every((p): p is string => typeof p === 'string')) throw error
    selected = await chooseOriginPage(name, pages, file, previews)
  }
  const imported: IntakeAsset[] = []
  for (const page of selected) {
    if (moved()) break
    const displayName = selected.length === 1 ? file.name : `${file.name} · ${page}`
    try {
      const asset = await openPage(page)
      if (asset) {
        imported.push({ name: displayName, asset, separateCanvas: selected.length > 1 })
        digest = asset.imported_chart?.origin_source?.sha256
      }
    } catch (error) {
      recordFailure(error, displayName, page)
    }
  }
  return imported
}

/**
 * 逐个上传 → 重扫一次素材清单 → 依次放上画布。
 * 第一张放在落点（按页面毫米坐标，仍在发起时的那张画布上才用），其余交给常规摆放（避让已有对象，自然错开）。
 * 落点的画布变了（上传期间切了标签）就不带点：按旧画布的页面算的坐标放到别的画布上会落在页外。
 * `canvasId`：这批文件**只许**放进这张画布（粘贴 SVG 的图片回退：发起时的那张）；上传 / 重扫 / 实际放置前核对，
 * 画布换了整批作废（`aborted`），不放进现在的画布（Codex 线程 4656678194）。不传 = 放进放置那一刻的当前画布。
 */
export async function importAndPlace(
  files: readonly File[],
  opts: { place?: CanvasDropPlace | null; nameOf?: (f: File, i: number) => string; canvasId?: string } = {},
): Promise<PlaceResult> {
  const epoch = captureProjectEpoch()
  const pj = epoch.pj
  /** 项目换了，或（指定了画布时）画布换了：这一批作废 */
  const moved = () => !epoch.still() || (opts.canvasId !== undefined && useDocumentStore.getState().activeCanvasId !== opts.canvasId)
  const problems: IntakeProblem[] = []
  // 没有项目就没有项目文件夹可放（浏览器 playground / MCP 画布里没有这个后端）：每个文件各说一句原因，不白发请求
  if (pj === null)
    return { placed: [], problems: files.map((f) => ({ name: f.name, reason: msg('canvasDrop.noProjectFolder', undefined, 'workspace') })), aborted: false }
  const imported: IntakeAsset[] = []
  for (const [i, file] of files.entries()) {
    const name = opts.nameOf?.(file, i) ?? file.name
    try {
      imported.push(...await importWithOriginSelection(file, name, pj, moved, problems))
    } catch (e) {
      if (moved()) return { placed: [], problems: [], aborted: true }
      problems.push({ name: file.name, reason: reasonOf(e) })
    }
    if (moved()) return { placed: [], problems: [], aborted: true }
  }
  if (!imported.length) return { placed: [], problems, aborted: false }

  // `force`：在途的那份清单可能在这次导入之前就读完了目录
  await useAssetStore.getState().load({ force: true })
  if (moved()) return { placed: [], problems: [], aborted: true }

  // 备份的是恢复后的整份排版。整批共用一个升级节点，先于任何面板或新画布。
  let currentRevision = () => true
  let backupError: UiMessage | undefined
  let queued = false
  if (imported.some(({ asset }) => asset.imported_chart)) {
    const enter = () => {
      if (moved()) return
      finishActiveGesture()
      currentRevision = captureDocumentRevision()
    }
    const entry = deferUserEntry(enter)
    if (entry === 'run') enter()
    else {
      queued = true
      if (entry !== 'deferred' || await takeDeferredEntryOutcome() !== 'ran')
        return { placed: [], problems: [], aborted: true }
    }
    if (moved() || !currentRevision()) return { placed: [], problems: [], aborted: true }
    const project = useDocumentStore.getState().buildProject()
    if (project.schema === SCHEMA_PROJECT) {
      try {
        await checkpointChartUpgrade(project)
      } catch (e) {
        backupError = reasonOf(e)
      }
      if (moved() || !currentRevision()) return { placed: [], problems: [], aborted: true }
    }
  }
  const sameCanvas = !queued && opts.place && useDocumentStore.getState().activeCanvasId === opts.place.canvasId
  const at = sameCanvas ? opts.place?.at : undefined
  const placed: string[] = []
  const notices: OriginNotices = {}
  const hiddenLayers: Record<number, string[]> = {}
  // 上传 / 重扫是异步的，回来时用户可能正在别的手势里：放置是离散动作，先收手势再放（`runDiscreteAction`，
  // 不看焦点的 `app` 档），否则 `commit` 会并进那次事务——取消拖动连图一起回滚、一次撤销撤掉两件事
  let late = false
  runDiscreteAction('app', null, () => {
    // 真正提交前再核一次（收手势 / 恢复门可能让这一刻晚于上面的检查）
    if (moved() || !currentRevision()) {
      late = true
      return
    }
    const pages: ImportedAsset[] = []
    let drop = at
    for (const { name, asset, separateCanvas } of imported) {
      if (asset.imported_chart && backupError) {
        problems.push({ name, reason: backupError })
        continue
      }
      const info = useAssetStore.getState().byId[asset.id]
      if (!info) {
        // 后端落盘后核过它在素材清单里；这里仍对不上（清单取失败 / 被别处删了）：如实算没成，别静默
        problems.push({ name, reason: backendCodeMsg('asset_import_not_visible', {}, '') })
        continue
      }
      if (separateCanvas) {
        pages.push(asset)
      } else {
        const panel = asset.imported_chart ? { ...info, imported_chart: asset.imported_chart } : info
        addPanelToCanvas(panel, drop?.x, drop?.y)
        drop = undefined
      }
      placed.push(asset.name)
      const chart = asset.imported_chart
      if (chart) {
        if (chart.hidden_layers) (hiddenLayers[chart.hidden_layers] ??= []).push(name)
        for (const [omission, field] of originNotices) {
          const applies = omission ? chart.omissions.includes(omission)
            : chart.origin_source && chart.chart.model.series.some(
              ({ sample_histogram: spec }) => spec && 'cache' in spec && spec.cache,
            )
          if (applies) (notices[field] ??= []).push(name)
        }
      }
    }
    if (pages.length) {
      // Keep the entire page selection in one restore entry. Other dropped files stay on the drop canvas.
      const openTabs = () => {
        if (moved()) return
        for (const page of pages) openFastEdit(page.id, { importedChart: page.imported_chart })
      }
      if (deferUserEntry(openTabs) === 'run') openTabs()
    }
  })
  if (late) return { placed: [], problems: [], aborted: true }
  return {
    placed, problems, aborted: false,
    ...(Object.keys(hiddenLayers).length ? { hiddenLayers } : {}),
    ...notices,
  }
}

/** 放成了的那一句（只在没有问题时说；问题带主按钮，说问题） */
export function reportPlaced(placed: readonly string[]): void {
  if (placed.length === 1) sayDrop('placedOne', { name: placed[0] }, 'done')
  else if (placed.length > 1) sayDrop('placedMany', { count: placed.length }, 'done')
}

/** 一批图的结局统一说一次：有问题说问题（带按钮），否则说放进了几张 */
export function reportImageResult(res: PlaceResult, extra: readonly IntakeProblem[] = []): void {
  if (res.aborted) return
  let notice: UiMessage | undefined
  // 少画了图层排在最前：其余提示说的是画出来的那部分。
  for (const [count, files] of Object.entries(res.hiddenLayers ?? {})) {
    const next = msg('canvasDrop.originHiddenLayers', { names: files.join(', '), count: Number(count) }, 'workspace')
    notice = notice ? combined(notice, next) : next
  }
  for (const [, field, key] of originNotices) {
    const files = res[field]
    if (!files?.length) continue
    const next = msg(`canvasDrop.${key}`, { names: files.join(', ') }, 'workspace')
    notice = notice ? combined(notice, next) : next
  }
  if (reportProblems([...res.problems, ...extra], notice)) return
  if (notice) {
    // 要用户核对的提示不配 ✓
    useUiStore.getState().setStatus(notice, 'info')
    return
  }
  reportPlaced(res.placed)
}

/* ------------------------------- 剪贴板图片 ------------------------------- */

const pad = (n: number) => String(n).padStart(2, '0')

/** 剪贴板里图片的文件名：`pasted-20261110-213455.png`（扩展名按媒体类型，认不出就 .png） */
export function pastedImageName(file: { name: string; type?: string }, now: Date = new Date(), index = 0): string {
  // 真有名字的（从文件管理器复制的文件）沿用；截图工具给的 `image.png` / 空名字是占位，自己起
  if (file.name && !/^image(\.\w+)?$/i.test(file.name)) return file.name
  const ext = { 'image/jpeg': '.jpg', 'image/tiff': '.tif', 'image/svg+xml': '.svg', 'application/pdf': '.pdf' }[
    (file.type ?? '').toLowerCase() as string
  ] ?? '.png'
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`
  return `pasted-${stamp}${index ? `-${index + 1}` : ''}${ext}`
}

/** 剪贴板里**能放上画布的**文件（图片 / PDF / SVG）；别的文件、文字不归这里 */
export function pastedAssetFiles(data: Pick<DataTransfer, 'files' | 'items'> | null | undefined): File[] {
  if (!data) return []
  const out: File[] = []
  for (const f of Array.from(data.files ?? [])) if (intakeKindOf(f) === 'asset') out.push(f)
  if (out.length) return out
  // 个别宿主只在 items 里给（`getAsFile`）
  for (const item of Array.from(data.items ?? [])) {
    if (item.kind !== 'file') continue
    const f = item.getAsFile()
    if (f && intakeKindOf(f) === 'asset') out.push(f)
  }
  return out
}

/** 粘贴：同一条导入路径，落点交给常规摆放（对象粘贴也没有鼠标落点：原位错开 / 避让） */
export async function intakePastedImages(files: readonly File[]): Promise<void> {
  const now = new Date()
  const res = await importAndPlace(files, { nameOf: (f, i) => pastedImageName(f, now, i) })
  reportImageResult(res)
}
