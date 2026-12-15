import { rejectArtifactRenders, renderKey } from '@/store/renderStore'
import { artifactRequestFields, artifactKeySuffix, artifactValidationIssue, ArtifactValidationError, subjectOf, hasRealEdits, type AdoptionGuard } from '@/lib/artifactValidation'
import type { PanelObject, PanelOverride } from '@/types/document'
import { chartRequestIdentity } from '@/lib/chartSource'
import { figureOriginIdentity, sameFigureOrigin, validFigureOrigin } from '@/lib/figureSnapshot'
import type { PreviewOwner } from '@/lib/previewOwner'
/**
 * 「按 overrides 出一张缩略图」的可复用 hook（issue #131）。
 *
 * 布局版本时间线以前对面板一律用 `panelSrc(fileId, …)`——那是**磁盘上的素材**，
 * 不含任何图内修改。于是两个版本之间图内文字位置、字号、图例、axes 布局完全
 * 不同，缩略图却一模一样：用户点了恢复、画面确实变了，可时间线上看不出差别，
 * 只能得出「恢复失败」的结论。
 *
 * 这里走 `POST /api/engine/preview_png`（按 patches 出图、状态中立），并且：
 *   - 按变体键缓存 blob URL，同一版本反复展开只发一次；
 *   - 缓存**有界**（上限 CACHE_MAX）。淘汰时等仍在显示的图片卸载再释放 blob；
 *   - 组件卸载 / 变体切换时 abort 在途请求；
 *   - 失败时返回空地址并把 `approximate` 置位。版本列表若回退磁盘图，必须
 *     标明「图内修改预览不可用」。导出预览不借用原图；
 *   - 只在 `enabled` 时发请求：版本列表里每一条都预渲染的话，一次展开对话框
 *     就是几十次 matplotlib 往返。
 */
import { useEffect, useState } from 'react'
import { EngineError, enginePreviewPng, enginePreviewPngSnapshot, fetchLayoutPreviewPng, type EnginePngOptions, type ExportRequest, type Manifest } from '@/lib/api'
import { engineTransport } from '@/lib/engineTransport'
import { usePreviewOwner } from './usePreviewOwner'

/** 缓存上限：一次对话框里用户来回比对的版本数远小于它 */
const CACHE_MAX = 24

/** 按写入顺序保留最近的变体。页签和整版预览可以同时显示同一张图。 */
const cache = new Map<string, string>()
const readers = new Map<string, number>()
let cacheEpoch = 0

// worker 重建后 rev 会重用。按本轮 manifest 的引用区分实际绘制，不把整份清单留在位图缓存里。
const draws = new WeakMap<Manifest, number>()
let nextDraw = 0
function drawKey(draw: Manifest | null | undefined): string {
  if (draw === undefined) return '' // 时间线等只按相应版本的输入取图
  if (draw === null) return '\0pending'
  if (!draws.has(draw)) draws.set(draw, ++nextDraw)
  return '\0draw:' + draws.get(draw)
}

/**
 * 缓存键**必须带项目与素材版本**。
 *
 * `fileId` 是项目内的相对路径：两个项目里同名同 overrides 的图完全可能是两张
 * 不同的图，只按 (fileId, overrides, bucket) 缓存的话，在项目 A 看过某个版本
 * 之后切到项目 B，会直接命中 A 的 blob 并把**别人的图**当成这一版的预览显示
 * 出来，而且一次请求都不发。素材本身被改过（mtime 变了）同理。
 */
const keyOf = (owner: string, fileId: string, overrides: unknown[], bucket: number, rev: number) =>
  `${owner} ${rev} ${bucket} ${fileId} ${JSON.stringify(overrides)}`

/** 淘汰缓存不代表浏览器已经解码图片。最后一个使用者离开时，再回收已淘汰或不缓存的地址。 */
function retain(key: string, url: string) {
  if (!url.startsWith('blob:')) return
  readers.set(url, (readers.get(url) ?? 0) + 1)
  return () => {
    const count = readers.get(url)
    if (!count) return // 切换项目时已统一释放
    if (count > 1) readers.set(url, count - 1)
    else {
      readers.delete(url)
      if (cache.get(key) !== url) URL.revokeObjectURL(url)
    }
  }
}

function remember(key: string, url: string) {
  const previous = cache.get(key)
  if (previous && previous !== url && previous.startsWith('blob:') && !readers.has(previous)) URL.revokeObjectURL(previous)
  cache.set(key, url)
  while (cache.size > CACHE_MAX) {
    const oldest = cache.keys().next().value as string | undefined
    if (oldest == null) break
    const dead = cache.get(oldest)
    cache.delete(oldest)
    if (dead?.startsWith('blob:') && !readers.has(dead)) URL.revokeObjectURL(dead)
  }
}

/** HTTP 成功但图片解码失败。重试不能复用坏地址，仍在看的组件卸载时再回收它。 */
export function discardFailedVariant(url: string) {
  let removed = false
  for (const [key, saved] of cache) {
    if (saved !== url) continue
    cache.delete(key)
    removed = true
  }
  if (removed && url.startsWith('blob:') && !readers.has(url)) URL.revokeObjectURL(url)
}

/** 换项目 / 测试隔离：整表释放 */
export function clearVariantPngCache(): void {
  for (const url of new Set([...cache.values(), ...readers.keys()])) {
    if (url.startsWith('blob:')) URL.revokeObjectURL(url)
  }
  readers.clear()
  cache.clear()
  cacheEpoch++
}

export interface VariantPng {
  /** 出好的图；等待或失败时为空。调用方需区分无需出图和图像不可用。 */
  url: string | null
  /** 正在出图 */
  loading: boolean
  /**
   * 这一版的图内修改**没能渲染出来**（引擎不可达 / 脚本报错 / 素材没脚本）。
   * 调用方必须把它显示出来——「近似预览」比一张骗人的原图诚实。
   */
  approximate: boolean
}

/**
 * 这一版要不要出引擎图：没有 override、或来源驱动面板零编辑（只有结构性 FRAME）都不出，
 * 磁盘原像素就是对的（ADR 0139 §五.1）。调用方据此判断「还在出图」——这条路径
 * 永远拿不到 url，不能当成没出好。
 */
export function variantNeedsRender(overrides: unknown[], artifactValidation?: AdoptionGuard | null, showsRedraw = false): boolean {
  // 仅有 FRAME 时，用户也可以明确选择「用脚本重画」（与 isSourceBackedZeroEdit 同一语义）。
  if (artifactValidation && 'policy' in artifactValidation && !showsRedraw) return hasRealEdits(overrides as PanelOverride[])
  return overrides.length > 0
}

export function useVariantPng(
  fileId: string,
  overrides: unknown[],
  bucket: number,
  enabled: boolean,
  /** 素材版本（mtime）：磁盘上那份被改过时旧缩略图必须作废 */
  rev = 0,
  artifactValidation?: AdoptionGuard | null,
  options?: Pick<EnginePngOptions, 'chart' | 'chart_source' | 'render_profile' | 'figure_origin'>
    & Pick<PanelObject, 'showsRedraw'> & { draw?: Manifest | null; transparentCanvas?: ExportRequest['canvas'] },
  captured?: PreviewOwner,
): VariantPng {
  const current = usePreviewOwner()
  const owner = captured ?? current
  const { showsRedraw, draw, transparentCanvas, ...source } = options ?? {}
  const origin = source.figure_origin
  const active = enabled && owner.still()
  // 画布版本尚未确认时可以按此刻的输入取图，但不能跨次复用。受保护的 PNG 每次都要校验。
  // 磁盘原件能否重画去底色还取决于当前脚本和数据，不能复用上一次的核对结果。
  const cacheable = !transparentCanvas && artifactValidation === undefined && draw !== null
  // 透明预览由导出器按固定长边出图，缩放舞台不应再次执行脚本。
  const key = keyOf(owner.key, fileId, overrides, transparentCanvas ? 0 : bucket, rev) + artifactKeySuffix(artifactValidation)
    + (chartRequestIdentity(source.chart, source.chart_source, source.render_profile) ?? '')
    + (origin !== undefined ? figureOriginIdentity(origin) : '')
    + (showsRedraw ? '\0redraw' : '')
    + (transparentCanvas ? '\0transparent:' + JSON.stringify(transparentCanvas) : '')
    + drawKey(draw)
  const [state, setState] = useState<VariantPng & { key: string }>(() => ({
    key,
    url: cacheable ? cache.get(key) ?? null : null,
    loading: false,
    approximate: false,
  }))

  useEffect(() => {
    if (!active) {
      setState({ key, url: null, loading: false, approximate: false })
      return
    }
    const subject = { ...subjectOf(fileId, overrides as PanelOverride[], artifactValidation), showsRedraw }
    const issue = artifactValidationIssue(subject)
    if (issue || (source.chart_source !== undefined && !source.chart)) {
      setState({ key, url: null, loading: false, approximate: true })
      return
    }
    // 没有 override 的面板与磁盘图一模一样，白跑一次引擎没有意义
    // 来源驱动面板零编辑（只有结构性 FRAME）显示磁盘原像素，同样不出引擎图（ADR 0139 §五.1）
    if (!transparentCanvas && origin === undefined && !source.chart && !variantNeedsRender(overrides, artifactValidation, showsRedraw)) {
      setState({ key, url: null, loading: false, approximate: false })
      return
    }
    const hit = cacheable ? cache.get(key) : undefined
    if (hit) {
      setState({ key, url: hit, loading: false, approximate: false })
      return retain(key, hit)
    }
    const ctrl = new AbortController()
    let release: (() => void) | undefined
    let live = true
    const epoch = cacheEpoch
    setState({ key, url: null, loading: true, approximate: false })
    const transport = engineTransport()
    async function pairedPreview() {
      // 历史编辑输入必须随请求走，即使上面的新增修改为空。归档标识也参与缓存键。
      if (origin !== undefined && (!validFigureOrigin(origin, fileId) || source.chart || source.chart_source !== undefined)) {
        throw new ArtifactValidationError('unsupported_render_state')
      }
      if (!transport) return (await enginePreviewPngSnapshot(fileId, overrides, bucket, ctrl.signal, source, owner.pj)).url
      if (!transport.previewPngSnapshot ||
        (origin !== undefined && !transport.supportsFigureOriginRender) ||
        (source.chart && !transport.supportsChartRender) ||
        (source.chart_source !== undefined && !transport.supportsChartSourceRender)) {
        throw new ArtifactValidationError('unsupported_render_state')
      }
      const frame = await transport.previewPngSnapshot(
        fileId, overrides, bucket, ctrl.signal,
        structuredClone(source.chart), structuredClone(source.chart_source), structuredClone(origin), source.render_profile,
      )
      if (!frame.manifest || (source.chart && !frame.chartRevision) || !sameFigureOrigin(origin, frame.figureOrigin)) {
        if (frame.url.startsWith('blob:')) URL.revokeObjectURL(frame.url)
        throw new ArtifactValidationError('unsupported_render_state')
      }
      return frame.url
    }
    const pending = transparentCanvas
      ? fetchLayoutPreviewPng(transparentCanvas, ctrl.signal, { background: 'transparent', pj: owner.pj })
          .then(blob => URL.createObjectURL(blob))
      : origin !== undefined || source.chart
      ? pairedPreview()
      : artifactValidation
      ? transport ? Promise.reject(new ArtifactValidationError('unsupported_render_state'))
        : enginePreviewPngSnapshot(fileId, overrides, bucket, ctrl.signal, artifactRequestFields(subject), owner.pj).then(s=>s.url)
      : transport
      ? transport.previewPngUrl(fileId, overrides, bucket, ctrl.signal)
      : enginePreviewPng(fileId, overrides, bucket, ctrl.signal, {}, owner.pj).then((b) =>
          URL.createObjectURL(b),
        )
    void pending
      .then((url) => {
        if (!live || epoch !== cacheEpoch || !owner.still()) { if (url.startsWith('blob:')) URL.revokeObjectURL(url); return }
        if (cacheable) remember(key, url)
        release = retain(key, url)
        setState({ key, url, loading: false, approximate: false })
      })
      .catch((error) => {
        if (!live || epoch !== cacheEpoch || !owner.still()) return
        if (artifactValidation &&
            (error instanceof ArtifactValidationError || (error instanceof EngineError && error.code === 'artifact_source_unavailable'))) {
          rejectArtifactRenders(fileId, artifactValidation, error, renderKey(fileId, overrides, artifactValidation))
        }
        setState({ key, url: null, loading: false, approximate: true })
      })
    return () => {
      live = false
      ctrl.abort()
      release?.()
    }
    // overrides 的内容变化由 key 表达（数组引用每次都是新的）
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, active])

  if (!active) return { url: null, loading: false, approximate: false }
  return state.key !== key
    ? { url: null, loading: true, approximate: true } : state
}
