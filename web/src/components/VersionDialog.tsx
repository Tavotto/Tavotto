import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Bookmark, ChevronDown, Copy, Eye, Minus, Pencil, Plus, RotateCcw, Trash2 } from '@/components/ui/icons'
import { FIELD_BOX, FIELD_FOCUS } from '@/components/ui/fieldBox'
import { ICON_SIZE } from '@/components/ui/Icon'
import { RetryImg } from '@/components/ui/RetryImg'
import { Spinner } from '@/components/ui/Spinner'
import {
  backendErrorText,
  deleteVersion,
  duplicateVersion,
  fetchTimeline,
  fetchVersionDoc,
  panelSrc,
  updateVersion,
  VERSION_NAME_MAX,
  versionThumbUrl,
  type LayoutVersionMeta,
  type TimelineBudget,
} from '@/lib/api'
import { modKey, cn, ALT, combo, MOD } from '@/lib/utils'
import { currentProjectId } from '@/lib/session'
import {
  afterAwait,
  askTimelineConfirm,
  currentTimelineCtx,
  timelineCtxKey,
} from '@/lib/timelineContext'
import { resolveRestoreTarget } from '@/lib/versionTarget'
import {
  comparableEarlier,
  versionDisplayName,
  versionSummary,
  versionSummaryText,
} from '@/lib/versionSummary'
import { groupTimeline, versionKind, type TimelineGroup } from '@/lib/timelineGroups'
import { saveNamedNode, takeCheckpoint, takeProjectCheckpoint } from '@/lib/timelineCheckpoint'
import { isProjectVersion, projectVersionFromMeta, versionCanvasDoc, type VersionDocument } from '@/lib/versionDoc'
import { formatMessage, msg, t as translate } from '@/i18n'
import type { UiMessage } from '@/i18n/message'
import { formatDate, formatTime } from '@/i18n/format'
import { closeTimeline, restoreLayoutVersion } from '@/store/actions'
import { useAssetStore } from '@/store/assetStore'
import { useDocumentStore, writesBlocked } from '@/store/documentStore'
import { finishActiveGesture } from '@/store/gestureCoordinator'
import { useTimelineStore } from '@/store/timelineStore'
import { useInFlight } from '@/hooks/useInFlight'
import { useVariantPng, variantNeedsRender } from '@/hooks/useVariantPng'
import { MM_PER_PT, pickBucket } from '@/lib/units'
import {
  documentDigest,
  recordDiagnosticEvent,
  versionHash,
} from '@/diagnostics'
import { useUiStore } from '@/store/uiStore'
import type { FigureDocument, PanelObject } from '@/types/document'
import { canvasToDoc, objectLabel } from '@/types/document'
import {
  CanvasThumb,
  THUMB_OBJECT_LIMIT,
  THUMB_TEXT_CHARS,
} from './CanvasThumb'
import { TimelineScrubber } from './TimelineScrubber'
import { CropFrame, thumbDisplayBox, VersionThumbImage } from './versionThumbCrop'
import { contentBox, unionBox } from '@/lib/versionThumbBox'
import { Card } from './ui/Card'
import { Notice } from './ui/Notice'
import { RowMenu } from './ui/RowMenu'
import { useRowMenu } from './ui/useRowMenu'
import { Button, IconButton } from './ui/Button'
import { EmptyState } from './ui/EmptyState'
import { TextInput } from './ui/Input'
import { Menu, MenuItem, MenuRadioGroup, MenuRadioItem, MenuSeparator } from './ui/Menu'
import { Dialog } from './ui/Dialog'
import { focusOrigin } from './ui/focusOrigin'
import { Segmented } from './ui/Segmented'
import { Popover } from './ui/Popover'
import { Tip } from './ui/Tooltip'
import { isAdoptedPanel, adoptionGuardOf } from '@/lib/artifactValidation'
import { feedbackAction } from '@/lib/canvasFileIntake'

/**
 * 排版时间线（ADR 0101）—— 右侧抽屉形态，画布保持可见；点一个节点打开**模态**
 * 预览对话框（`TimelinePreviewDialog`）看那一刻，「恢复到这里」才真的写。
 *
 * 与两套已有机制的边界：
 * - 本机自动保存（localStorage）：浏览器里的工作副本，无版本概念 —— 保留不动。
 * - 「写回原始文件」历史（baked_overrides）：作用于单张图的源文件 —— 完全无关。
 * 这里的节点是**整份排版**的服务器快照；恢复只改排版内容（可撤销），
 * 不触碰 figures 里的任何文件。
 */
/** 本抽屉的文案在 dialogs:versions.* 下 */
const vd = (key: string, values?: Record<string, unknown>) =>
  translate(`versions.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/** 范围下拉两档的说法：按「这张图 / 这个排版 / 这张画布」分 */
const SCOPE_CURRENT = { figure: 'scopeFigure', layout: 'scopeLayout', canvas: 'scopeCanvas' } as const
const SCOPE_ALL = { figure: 'scopeAllFigures', layout: 'scopeAllFigures', canvas: 'scopeAll' } as const

export function TimelinePanel() {
  useTranslation(['dialogs', 'common'])
  // 挂载 = 页签亮着（`Inspector` 只在「时间线」页签下渲染它；ADR 0101 2026-10-21 修订）
  const docId = useDocumentStore((s) => s.documentId)
  // 版本行第三行「来自画布 X」只在它能区分什么的时候才说（左栏审计 L21）
  const canvases = useDocumentStore((s) => s.canvases)
  const activeCanvasId = useDocumentStore((s) => s.activeCanvasId)
  const rev = useTimelineStore((s) => s.rev)
  const gen = useTimelineStore((s) => s.gen)
  const preview = useTimelineStore((s) => s.preview)
  // 命名输入是否展开：抽屉里「给现在存个名字…」点开才展开，抽屉关闭复位
  // （⌥⌘S / 命令面板走顶部小框 `NamedNodeQuickBox`，与这里无关）
  const [naming, setNaming] = useState(false)

  /**
   * 本地列表、预算与错误都**记着自己属于哪个上下文**（项目代际 + 排版 id，Codex #679）：
   * 抽屉开着直接换项目 / 换排版时，旧上下文的列表当场不再显示（显示「正在读取」），
   * 而不是等新列表回来才换——新请求慢或失败的话，B 下面会一直挂着 A 的时间线，行操作
   * 还会带着 B 的排版 id 去动 A 的节点。同一上下文里重取失败才保留旧列表。
   * 按上下文记账而不是在 effect 里清空：清空晚一帧，那一帧里旧列表照样能被点到。
   * await 之后改本地状态一律经 `afterAwait`（清单在 `lib/timelineContext.ts`）。
   */
  const ctx = timelineCtxKey(gen, docId)
  const [list, setList] = useState<{
    ctx: string
    versions: LayoutVersionMeta[]
    budget: TimelineBudget | null
  } | null>(null)
  /**
   * 错误分两槽（Codex #679）：**读列表**的错误（`reload`）与**做操作**的错误（行操作、
   * 存为命名节点、取预览正文）。只有一槽的时候，操作失败之后照常刷新列表，刷新成功的
   * `setError(null)` 当场把「命名节点已满」之类的话清掉，用户什么都看不见。现在刷新只管
   * 读列表那一槽；操作那一槽只由下一次操作的成败改写。
   *
   * 两槽都记在**发出它的那一次渲染**的上下文名下，而且**只有那个上下文还是此刻的才写**：
   * A 的旧完成写进来会把 B 的真实错误换成 A 的、或清成 null（同为 Codex #679）。
   */
  const [loadFailure, setLoadFailure] = useState<{ ctx: string; text: string } | null>(null)
  const [actionFailure, setActionFailure] = useState<{ ctx: string; text: string } | null>(null)
  // 第三槽：**取预览正文**的错误（Codex #679）。记进操作槽的话，A 取失败、B 预览成功之后
  // 关掉 B，抽屉里还挂着 A 的旧错；它只由下一次预览请求改写（发起即清）
  const [previewFailure, setPreviewFailure] = useState<{ ctx: string; text: string } | null>(null)
  const loaded = list?.ctx === ctx
  const versions = useMemo(() => (loaded ? list.versions : []), [loaded, list])
  const budget = loaded ? list.budget : null
  const loadError = loadFailure?.ctx === ctx ? loadFailure.text : null
  const actionError = actionFailure?.ctx === ctx ? actionFailure.text : null
  const previewError = previewFailure?.ctx === ctx ? previewFailure.text : null
  const setPreviewError = useCallback(
    (text: string | null) => {
      afterAwait(ctx)(() => setPreviewFailure(text == null ? null : { ctx, text }))
    },
    [ctx],
  )
  const setLoadError = useCallback(
    (text: string | null) => {
      afterAwait(ctx)(() => setLoadFailure(text == null ? null : { ctx, text }))
    },
    [ctx],
  )
  const setError = useCallback(
    (text: string | null) => {
      afterAwait(ctx)(() => setActionFailure(text == null ? null : { ctx, text }))
    },
    [ctx],
  )
  // 「全部 / 命名」两个视图（用户 2026-09-27 反馈：命名节点要有自己的视图）
  const [filter, setFilter] = useState<'all' | 'named'>('all')
  // 「这张画布 / 全部画布」：每张画布各有自己的时间线（打开一张图 = 它自己的画布，ADR 0028），
  // 来回编辑不同脚本的图时彼此不混。归属只认节点自己记的 `canvasId`（R-03）；多于一张画布才分
  const [scope, setScope] = useState<'current' | 'all'>('current')
  // 恢复把当前这张图换掉了：切到「全部图」，刚存下的「恢复前」（被换掉的那张）就在眼前
  const revealAll = useTimelineStore((s) => s.revealAll)
  const seenReveal = useRef(revealAll)
  useEffect(() => {
    if (revealAll === seenReveal.current) return
    seenReveal.current = revealAll
    setScope('all')
  }, [revealAll])
  // 用户正在编辑的输入按上下文记账（Codex #679）：换了项目 / 排版，旧排版的草稿与
  // 改名框当场不再显示——提交发生在切换之后，`afterAwait` 管不到，而交上去的名字会在
  // 新排版里建出一个名不副实的命名节点。在 render 里按 ctx 派生，不等晚一帧的 effect
  const [renamingState, setRenamingState] = useState<{ ctx: string; id: string } | null>(null)
  const renaming = renamingState?.ctx === ctx ? renamingState.id : null
  const setRenaming = useCallback(
    (id: string | null) => setRenamingState(id == null ? null : { ctx, id }),
    [ctx],
  )
  const [draft, setDraft] = useState<{ ctx: string; text: string } | null>(null)
  const saveName = draft?.ctx === ctx ? draft.text : ''
  const setSaveName = useCallback((text: string) => setDraft({ ctx, text }), [ctx])
  // busy 同样记着是哪个上下文忙：A 的保存还在飞时换到 B，B 不该被「忙」锁住
  const [busyCtx, setBusyCtx] = useState<string | null>(null)
  // 恢复在飞（两个入口共用的那把锁，见 `restoreUnderLock`）时抽屉同样关不掉
  const restoringHere = useTimelineStore((s) => s.restoring) === ctx
  const busy = busyCtx === ctx
  const locked = busy || restoringHere
  const submitOnce = useInFlight()
  const asideRef = useRef<HTMLElement>(null)
  const nameRef = useRef<HTMLInputElement>(null)
  const restoreFocus = useRef<HTMLElement | null>(null)
  const previewing = preview?.docId === docId ? preview.meta.id : null
  const multiCanvas = canvases.length > 1
  // 「当前这张图」：画布上恰好一张图（单图编辑），或排版里正在图内编辑的那一张。
  // 「打开」另一个脚本的图 = 另一张画布（ADR 0028），但同一张画布上先后放过几张图的项目里，
  // 只按画布分不开——节点自己带的 `figures`（读时派生的面板 fileId 列表）才分得开
  const docObjects = useDocumentStore((s) => s.doc.objects)
  const elementPanelId = useUiStore((s) => s.elementPanelId)
  const currentFigure = useMemo(() => {
    const panels = docObjects.filter((o): o is PanelObject => o.type === 'panel')
    if (panels.length === 1) return panels[0].fileId
    return panels.find((p) => p.id === elementPanelId)?.fileId ?? null
  }, [docObjects, elementPanelId])
  // 排版（画布上几张图、没在哪一张里编辑）：「这个排版」= 和它有共同图的排版版本，单图编辑的版本归「全部图」
  // （beta 0.19.3b3 反馈：排版打开时范围下拉不见了，单图的版本和排版的混在一起）
  const layoutFigures = useMemo(() => {
    if (currentFigure != null) return null
    const ids = [...new Set(docObjects.filter((o): o is PanelObject => o.type === 'panel').map((o) => o.fileId))]
    return ids.length > 1 ? ids : null
  }, [docObjects, currentFigure])
  const inScope = useCallback(
    (v: LayoutVersionMeta) =>
      currentFigure != null
        ? !!v.figures?.includes(currentFigure)
        : !!layoutFigures && (v.figures?.length ?? 0) > 1 && v.figures!.some((f) => layoutFigures.includes(f)),
    [currentFigure, layoutFigures],
  )
  // 只在确实有分得出去的版本时出现；没有开关时一律不过滤
  const figureScope =
    (currentFigure != null || layoutFigures != null) && versions.some((v) => !!v.figures?.length && !inScope(v))
  const scopeKind: 'figure' | 'layout' | 'canvas' | null = figureScope
    ? currentFigure != null
      ? 'figure'
      : 'layout'
    : multiCanvas
      ? 'canvas'
      : null
  const scopeActive = scopeKind !== null && scope === 'current'
  // 单击行 = 在该行旁弹出对比小卡片（那一刻 vs 当前，一句话 + 一个主按钮「恢复到这里」）。
  // 卡片只读：不开模态、不占预览槽，所以双击的第二下仍落在这一行上（双击改名，Codex #679）。
  // 卡片按上下文记账（换了排版 / 项目就不认）
  const [card, setCard] = useState<{ ctx: string; id: string } | null>(null)
  const selected = previewing ?? (card?.ctx === ctx ? card.id : null)

  /**
   * 列表的请求序号（Codex #679 P2）：拍一个节点会 bump 两次（节点建好、缩略图挂上），
   * 关键时刻连着来还会更多，几次重取常常交叠。**只认最新那一次**，且发请求那一刻的
   * 排版与项目仍是此刻的——晚到的旧响应不许把新节点或它的缩略图盖回去，A 项目的
   * 响应也不许落进 B（web/AGENTS.md「会在项目之间存活的 store 都有项目代际」）。
   */
  const reloadSeq = useRef(0)
  const reload = useCallback(async () => {
    // 旧上下文的闭包（行操作做完才调的 onChanged）不发请求、也不占序号——占了的话
    // 新上下文那一次在飞的重取会被它判成过期，新列表就永远不来
    if (currentTimelineCtx() !== ctx) return
    const seq = ++reloadSeq.current
    const pj = currentProjectId()
    const after = afterAwait(ctx)
    // 序号挡交叠的重取；上下文挡「换了项目 / 排版才回来」；pj 是项目代际的明文守卫
    const fresh = () => after(() => seq === reloadSeq.current && pj === currentProjectId()) === true
    try {
      // 草图随列表一次带回来：没有位图缩略图的旧节点靠它，而列表端点为了数
      // 对象数本来就已经把整份文件解析过一遍了。尺寸取值来自缩略图组件自己。
      const res = await fetchTimeline(docId, {
        objects: THUMB_OBJECT_LIMIT,
        textChars: THUMB_TEXT_CHARS,
      })
      if (!fresh()) return
      // 最新在上。照今天的规则本不会记下的重复条（内容没变的打开 / 关闭 / 恢复前，后端标 `unchanged`）
      // 不显示：它和上一条一模一样，上一条就在列表里（用户 2026-10-31）；数据不删
      setList({
        ctx,
        versions: res.versions.filter((v) => !v.unchanged).reverse(),
        budget: res.budget ?? null,
      })
      setLoadError(null) // 只清读列表那一槽：操作的错误不因为刷新成功而消失
    } catch (e) {
      // 旧请求的失败同样不落地：它说的是一份已经过期的列表
      if (fresh()) setLoadError(backendErrorText(e))
    }
  }, [ctx, docId, setLoadError])

  useEffect(() => {
    setSaveName('')
    setRenaming(null)
    // 打开时记住触发点，关闭后把焦点还回去（从命令面板打开时是面板的打开者，见 `focusOrigin`）
    restoreFocus.current = focusOrigin()
    // 焦点交进面板（2026-10-07 设计审计 §10.2：此前打开后焦点还留在顶栏，Tab 要走一圈才进来）。
    // 落在面板本身：读屏念出「排版时间线」，下一下 Tab 进第一个控件；Esc 在面板上才收得到。
    // 用户是点页签进来的就不抢：焦点留在页签上，方向键还能继续换页
    const id = requestAnimationFrame(() => {
      if (document.activeElement?.closest('[data-inspector-tab]')) return
      asideRef.current?.focus({ preventScroll: true })
    })
    return () => {
      cancelAnimationFrame(id)
      // 抽屉关了，命名输入跟着收起：下次打开是「给现在存个名字…」按钮，不是一直开着的输入框
      setNaming(false)
      // 抽屉关了，预览跟着退出：没有抽屉的只读大图没有出口
      // 例外：恢复在飞时预览对话框就是那把锁（`busy`），页签被切走 / 右栏被收起 / 选中对象自动切回
      // 属性页都不能把它清掉（Codex #1268 P1）；对话框挂在 App 层（`TimelinePreviewDialog`），不随面板卸载
      if (!useTimelineStore.getState().restoring) useTimelineStore.getState().setPreview(null)
      // 只在焦点没有去别处时还：用户点了别的页签 / 控件，焦点已经在那儿，不能抢回触发点
      const a = document.activeElement
      if (!a || a === document.body || asideRef.current?.contains(a)) restoreFocus.current?.focus?.()
    }
  }, [])

  // 命名输入展开就把焦点交给它；落在别处的话，关闭钮的气泡
  // 会一直挂在抽屉头上
  useEffect(() => {
    if (!naming) return
    const id = requestAnimationFrame(() => nameRef.current?.focus())
    return () => cancelAnimationFrame(id)
  }, [naming])

  // 打开、换排版 / 换项目、节点有变（新拍 / 改名 / 删除 / 挂上缩略图）时重取
  useEffect(() => {
    void reload()
  }, [reload, rev])

  // 换了上下文：别的排版的预览一并作废（列表、草稿、改名框按上下文记账，见上）
  useEffect(() => {
    const tl = useTimelineStore.getState()
    if (tl.preview && tl.preview.docId !== docId) tl.setPreview(null)
  }, [ctx, docId])

  const openPreview = useCallback(
    (meta: LayoutVersionMeta, doc?: VersionDocument) => {
      const tl = useTimelineStore.getState()
      // 不重设卡片：从卡片点「放大查看」时调用方刚把它关掉，这里再 set 会让它在关模态后重现
      setPreviewError(null) // 新的一次预览：上一次取正文的失败作废
      tl.setPreview({ docId, meta, doc: doc ?? null })
      // 卡片已经取回了正文：直接放大，不再取第二遍
      if (doc) return
      // 期间换了节点 / 退出了预览：这份正文作废，它的失败也一样。换上下文不必另判：
      // 换项目 `clear()`、换排版那个 effect 都会清掉预览，`current()` 已经是假
      const current = () => {
        const cur = useTimelineStore.getState().preview
        return cur?.docId === docId && cur.meta.id === meta.id
      }
      fetchVersionDoc(docId, meta.id)
        .then((v) => {
          if (current()) useTimelineStore.getState().setPreview({ docId, meta, doc: v.doc })
        })
        .catch((e) => {
          if (current()) setPreviewError(backendErrorText(e))
        })
    },
    [ctx, docId, setPreviewError],
  )

  const saveNamed = async () => {
    const name = saveName.trim()
    if (!name) {
      nameRef.current?.focus()
      return
    }
    const at = ctx
    // 在途时回车 / 再点一次都不再发（`useInFlight`：同步标记，与顶栏浮层同一份）
    await submitOnce(at, async () => {
      const after = afterAwait(at)
      setBusyCtx(at)
      try {
        await saveNamedNode(name)
        // 换走之后才回来：名字框里已经是 B 的名字了，不清
        after(() => {
          setSaveName('')
          setNaming(false)
        })
        setError(null)
      } catch (e) {
        // 错误按上下文记账（`setError` 记的是这次渲染的上下文），换走之后不显示
        setError(backendErrorText(e))
      } finally {
        // 只摘掉**自己**挂上的忙标记（不碰 B 的任何状态）；不摘的话 A → B → A 回来时
        // A 会一直显示在忙
        setBusyCtx((c) => (c === at ? null : c))
      }
    })
  }

  /**
   * 选中行上的「恢复到这里」：取这一版的正文再走同一个 `restoreUnderLock`（与预览对话框
   * 同一把锁、同一个 `restoreNode`）。锁在**取正文之前**就挂上（Codex #831 P1）：否则
   * A 的正文还在路上时再点 B，两次都会走到恢复、都会写。正文取不回来就按预览失败那一槽说。
   * 没写进去（取消、「恢复前」存不下来、取正文期间文档变了、正文取不回来）就把为这次恢复
   * 打开的预览收回去，回到点之前的样子；被锁拒掉（已有一次在飞）什么都不动。
   */
  const restoreFromRow = async (meta: LayoutVersionMeta) => {
    setPreviewError(null)
    const closeOurs = () => {
      const cur = useTimelineStore.getState().preview
      if (cur?.docId === docId && cur.meta.id === meta.id) useTimelineStore.getState().setPreview(null)
    }
    // 先问、问完再上锁开预览（beta 0.19.3b3 反馈：锁用的模态预览先开、确认框叠在上面，两层弹窗卡住）。
    // 确认框本身是模态的，问的那段画布改不了；已有一次在飞就不问。
    // 节点正文是整份项目时问的必须是「换整份项目」，不是「盖当前画布」——措辞与后果都不同。
    if (useTimelineStore.getState().restoring === ctx) return
    // 判据只有一条：schema 2 = 单画布，3 / 4 = 整份项目。可读节点的元数据由后端
    // 按正文补齐，所以这里与 `restoreNode` 的正文判据一致；只有正文本身读不出来
    // 时才不知道——那种节点在取正文那一步就会明确失败，入口仍按旧行为先问画布，
    // 不打开模态预览、不提前取正文。
    const projectNode = projectVersionFromMeta(meta) ?? false
    const ok = projectNode ? await confirmProjectRestore() : await confirmRestoreTarget(meta)
    if (!afterAwait(ctx)(() => ok)) return
    try {
      const done = await restoreUnderLock(
        ctx,
        docId,
        meta,
        async () => (await fetchVersionDoc(docId, meta.id)).doc,
        { confirmed: true, projectConfirmed: projectNode },
      )
      if (done === null) return
      if (!done) closeOurs()
    } catch (e) {
      // 正文取不回来：取正文期间开着的那张「加载中」模态预览也收回去（锁由 `restoreUnderLock` 摘）
      closeOurs()
      setPreviewError(backendErrorText(e))
    }
  }

  const scoped = useMemo(
    () =>
      !scopeActive
        ? versions
        : scopeKind === 'canvas'
          ? versions.filter((v) => v.canvasId === activeCanvasId)
          : versions.filter(inScope),
    [scopeActive, scopeKind, inScope, versions, activeCanvasId],
  )
  const groups = useMemo(
    () => groupTimeline(scoped, { namedOnly: filter === 'named', now: Date.now() }),
    [scoped, filter],
  )
  // 竖线条与列表是同一组节点：列表新的在上，竖线条左旧右新
  const strip = useMemo(() => groups.flatMap((g) => g.items).reverse(), [groups])
  const summaryOf = useCallback(
    (v: LayoutVersionMeta) =>
      versionSummaryText(versionSummary(v, comparableEarlier(versions, versions.indexOf(v))))
        .map(formatMessage)
        .join(' · '),
    [versions],
  )
  // 竖线条划过的那一版：列表滚到那一行并淡淡标出来；只是看，不开卡片、不取正文
  const listRef = useRef<HTMLDivElement>(null)
  const [peekId, setPeekId] = useState<string | null>(null)
  const revealRow = useCallback((id: string) => {
    const row = listRef.current?.querySelector(`[data-timeline-node="${CSS.escape(id)}"]`)
    row?.scrollIntoView({ block: 'nearest' })
  }, [])
  const onScrubPeek = useCallback(
    (id: string | null) => {
      setPeekId(id)
      if (id) revealRow(id)
    },
    [revealRow],
  )
  const onScrubPick = useCallback(
    (id: string) => {
      setPeekId(null)
      revealRow(id)
      setCard({ ctx, id })
    },
    [ctx, revealRow],
  )

  /** 列表到了、而且一个版本都没有：命名入口交给空态 */
  const blank = loaded && versions.length === 0
  return (
    <section
      ref={asideRef}
      aria-label={vd('drawerLabel')}
      tabIndex={-1}
      data-timeline-panel
      onKeyDown={(e) => {
        if (e.key === 'Escape' && !locked) {
          e.stopPropagation()
          // 逐层退出：先退预览，再收起时间线页签（回属性页）
          if (useTimelineStore.getState().preview) useTimelineStore.getState().setPreview(null)
          else closeTimeline()
        }
      }}
      className="flex min-h-0 flex-1 flex-col outline-none"
    >
      {/* 一个版本都没有时，命名入口就在下面空态的按钮上，这里不再摆第二份 */}
      {(naming || !blank) && <div className="flex shrink-0 items-center gap-1.5 px-3 pb-1.5 pt-2">
        {naming ? (
          <>
            <TextInput
              ref={nameRef}
              value={saveName}
              data-timeline-name-input
              maxLength={VERSION_NAME_MAX}
              aria-label={vd('versionName')}
              title={vd('nameHint')}
              onChange={(e) => setSaveName(e.target.value)}
              onKeyDown={(e) => {
                e.stopPropagation()
                if (e.key === 'Enter') void saveNamed()
                // Esc 收起输入（不关抽屉）；在途时不收，名字不丢
                if (e.key === 'Escape' && !busy) {
                  setSaveName('')
                  setNaming(false)
                }
              }}
              placeholder={vd('namePlaceholder')}
              className="min-w-0 flex-1"
            />
            <Button
              variant="secondary"
              size="sm"
              loading={busy}
              disabled={!saveName.trim()}
              data-timeline-save-named
              // 不把 promise 交给按钮：按钮自己的忙态会跟着 A 的请求挂到 B 上
              onClick={() => void saveNamed()}
            >
              <Bookmark size={ICON_SIZE.sm} />
              {vd('save')}
            </Button>
          </>
        ) : (
          <>
            <Tip label={vd('nameNow')} shortcut={combo(ALT, MOD, 'S')}>
              <Button
                variant="secondary"
                size="sm"
                className="min-w-0 flex-1 justify-start text-ink-2 hover:text-ink"
                data-timeline-name-open
                onClick={() => setNaming(true)}
              >
                <Bookmark size={ICON_SIZE.sm} className="text-ink-3" />
                <span className="truncate">{vd('nameNow')}</span>
              </Button>
            </Tip>
            {!scopeKind && (scoped.length > 0 || filter === 'named') && (
              <Button
                variant="ghost"
                size="sm"
                active={filter === 'named'}
                aria-pressed={filter === 'named'}
                data-timeline-filter={filter}
                onClick={() => setFilter((f) => (f === 'named' ? 'all' : 'named'))}
              >
                <Bookmark size={ICON_SIZE.sm} filled={filter === 'named'} />
                {vd('filterNamed')}
              </Button>
            )}
          </>
        )}
      </div>}
      {scopeKind && (
        <div className="flex shrink-0 items-center gap-1.5 px-3 pb-1">
          {scopeKind && (
            <Menu
              align="start"
              width={160}
              trigger={
                <Button variant="ghost" size="sm" data-timeline-scope={scope}>
                  {vd(scope === 'current' ? SCOPE_CURRENT[scopeKind] : SCOPE_ALL[scopeKind])}
                  <ChevronDown size={ICON_SIZE.xs} className="text-ink-3" />
                </Button>
              }
            >
              <MenuRadioGroup value={scope} onValueChange={(v) => setScope(v === 'all' ? 'all' : 'current')}>
                <MenuRadioItem value="current" data-timeline-scope-option="current">
                  {vd(SCOPE_CURRENT[scopeKind])}
                </MenuRadioItem>
                <MenuRadioItem value="all" data-timeline-scope-option="all">
                  {vd(SCOPE_ALL[scopeKind])}
                </MenuRadioItem>
              </MenuRadioGroup>
            </Menu>
          )}
          <span className="flex-1" />
          {/* 当前范围里一个版本都没有时没什么可筛的：不出现 */}
          {(scoped.length > 0 || filter === 'named') && (
            <Button
              variant="ghost"
              size="sm"
              active={filter === 'named'}
              aria-pressed={filter === 'named'}
              data-timeline-filter={filter}
              onClick={() => setFilter((f) => (f === 'named' ? 'all' : 'named'))}
            >
              <Bookmark size={ICON_SIZE.sm} filled={filter === 'named'} />
              {vd('filterNamed')}
            </Button>
          )}
        </div>
      )}
      {loaded && strip.length > 1 && (
        <TimelineScrubber
          docId={docId}
          versions={strip}
          selectedId={selected}
          summaryOf={summaryOf}
          onPeek={onScrubPeek}
          onPick={onScrubPick}
        />
      )}
      {budget?.namedOver && (
        // 命名节点超出字节上限：**不删**，照实说，请用户自己删（ADR 0101）
        <Notice tone="warn" role="alert" data-timeline-budget className="mx-3 mb-2">
          {vd('budgetOver', {
            used: ((budget.namedBytes ?? 0) / 1048576).toFixed(1),
            limit: Math.round(budget.limit / 1048576),
          })}
        </Notice>
      )}
      {/* 错误紧贴筛选器下面（2026-10-07 设计审计 §10.2）：此前在列表最末尾，列表一长就在视口外 */}
      {(actionError || previewError || loadError) && (
        <Notice tone="danger" data-timeline-error className="mx-3 mb-2">
          {actionError && <p data-timeline-error-kind="action">{actionError}</p>}
          {previewError && <p data-timeline-error-kind="preview">{previewError}</p>}
          {loadError && <p data-timeline-error-kind="load">{loadError}</p>}
        </Notice>
      )}

      <div ref={listRef} className="min-h-0 flex-1 overflow-y-auto">
        {!loaded ? (
          // 这个上下文的列表还没到（或第一次就失败了：错误在下面）——不是「没有节点」
          !loadError && (
            <p data-timeline-loading className="text-shimmer p-6 text-center text-ink-3">
              {vd('loadingList')}
            </p>
          )
        ) : versions.length === 0 ? (
          <EmptyState
            art="versions"
            title={vd('emptyTitle')}
            action={naming ? undefined : { label: vd('nameNow'), onClick: () => setNaming(true), data: { 'data-timeline-name-open': '' } }}
          />
        ) : scoped.length === 0 ? (
          <EmptyState
            art="versions"
            title={vd(scopeKind === 'figure' ? 'noneHereFigure' : scopeKind === 'layout' ? 'noneHereLayout' : 'noneHere')}
            hint={scopeKind === 'canvas' ? vd('noneHereHint', { n: versions.length }) : undefined}
          />
        ) : groups.length === 0 ? (
          <EmptyState art="versions" title={vd('noNamed')} />
        ) : (
          <div aria-label={vd('listLabel')} role="list" data-timeline-list>
            {groups.map((g) => (
              <TimelineDay key={g.key} group={g}>
                {g.items.map((v) => (
                  <TimelineRow
                    key={v.id}
                    docId={docId}
                    meta={v}
                    all={versions}
                    selected={v.id === selected}
                    peeking={v.id === peekId}
                    cardOpen={card?.ctx === ctx && card.id === v.id}
                    onCardOpenChange={(on) =>
                      setCard((c) => (on ? { ctx, id: v.id } : c?.ctx === ctx && c.id === v.id ? null : c))
                    }
                    renaming={renaming === v.id}
                    // 只看这张画布时「来自画布 X」是废话；看全部（或只有一张画布但节点来自别处）才说
                    showCanvas={scopeActive ? false : canvases.length > 1 || v.canvasId !== activeCanvasId}
                    onEnlarge={(doc) => openPreview(v, doc)}
                    onRestore={() => restoreFromRow(v)}
                    onRename={(on) => setRenaming(on ? v.id : null)}
                    onChanged={async () => {
                      await reload()
                    }}
                    onError={setError}
                    ctx={ctx}
                  />
                ))}
              </TimelineDay>
            ))}
          </div>
        )}
      </div>
    </section>
  )
}

/** 一天一组：今天 / 昨天 / 具体日期 */
function TimelineDay({ group, children }: { group: TimelineGroup; children: React.ReactNode }) {
  const label =
    group.day.kind === 'today'
      ? vd('today')
      : group.day.kind === 'yesterday'
        ? vd('yesterday')
        : formatDate(group.day.ts)
  return (
    <section role="listitem" data-timeline-day={group.key}>
      <h3 className="type-section sticky top-0 z-sticky bg-surface px-3 pb-1 pt-3">{label}</h3>
      <ul aria-label={label}>{children}</ul>
    </section>
  )
}

/** 节点的类型标记：一律灰字，不垫底色；命名节点名字前已有书签，词只留给读屏；关键时刻写是什么时刻 */
function KindMark({ meta }: { meta: LayoutVersionMeta }) {
  const kind = versionKind(meta)
  if (kind === 'named') {
    return (
      <span className="sr-only" data-timeline-kind="named">
        {vd('kind.named')}
      </span>
    )
  }
  if (kind === 'moment' && meta.moment) {
    return (
      <span className="shrink-0 type-meta" data-timeline-kind="moment" data-timeline-moment={meta.moment}>
        {vd(`moment.${meta.moment}`)}
      </span>
    )
  }
  return (
    <span className="shrink-0 type-meta" data-timeline-kind={kind}>
      {vd(`kind.${kind}`)}
    </span>
  )
}

function RowThumb({ docId, meta }: { docId: string; meta: LayoutVersionMeta }) {
  // 位图缩略图 = 拍节点那一刻带 overrides 的样子；旧节点 / 拍图失败的退回草图
  // （画的是当前磁盘素材，回答「哪一版」）；连草图都画不出来留同尺寸占位
  if (meta.thumb) {
    // 对准页面上有内容的那块（单图编辑没有「页面」，图偏在页面一角也该居中看，见 `contentBox`）
    const page = meta.sketch?.page ?? meta.page
    const box = page ? thumbDisplayBox(meta, page) : null
    if (page && box) {
      return (
        <CropFrame page={page} box={box} width={56} height={40} className="rounded-xs bg-paper shadow-thumb">
          {() => (
            <VersionThumbImage docId={docId} meta={meta} page={page} data-timeline-thumb />
          )}
        </CropFrame>
      )
    }
    return (
      <img
        src={versionThumbUrl(docId, meta)}
        alt=""
        data-timeline-thumb
        className="h-10 w-14 shrink-0 rounded-xs bg-paper object-contain shadow-thumb"
      />
    )
  }
  if (meta.sketch) return <CanvasThumb page={meta.sketch.page} objects={meta.sketch.objects} />
  return (
    <span
      aria-hidden
      className="h-10 w-14 shrink-0 rounded-xs border border-dashed border-border"
    />
  )
}

function TimelineRow({
  docId,
  meta: v,
  all,
  selected,
  peeking = false,
  renaming,
  showCanvas,
  cardOpen,
  onCardOpenChange,
  onEnlarge,
  onRestore,
  onRename,
  onChanged,
  onError,
  ctx,
  children,
}: {
  docId: string
  meta: LayoutVersionMeta
  all: LayoutVersionMeta[]
  selected: boolean
  /** 竖线条正划过这一版（只是看）：与悬停同一档底色 */
  peeking?: boolean
  renaming: boolean
  showCanvas: boolean
  /** 对比小卡片开着：单击行弹出，Esc / 点外面 / 取消收起 */
  cardOpen: boolean
  onCardOpenChange: (on: boolean) => void
  /** 卡片角上的「放大查看」：带着卡片已取回的正文打开模态预览（缩放 / 差异列表） */
  onEnlarge: (doc: VersionDocument) => void
  /** 卡片上的「恢复到这里」（同一个 `restoreNode`） */
  onRestore: () => Promise<void>
  onRename: (on: boolean) => void
  onChanged: () => Promise<void>
  onError: (e: string | null) => void
  /** 这一行属于哪个上下文（项目代际 + 排版 id）：不是此刻的就一个请求都不发、一个状态都不改 */
  ctx: string
  children?: React.ReactNode
}) {
  const named = versionKind(v) === 'named'
  const [draft, setDraft] = useState(named ? v.name : '')
  useEffect(() => {
    if (renaming) setDraft(named ? v.name : '')
  }, [renaming, named, v.name])

  const commitName = async () => {
    const name = draft.trim()
    onRename(false)
    const after = afterAwait(ctx)
    // 失焦也可能发生在换了上下文之后（改名框随旧列表卸载）：那就不发
    if (!name || (named && name === v.name) || !after(() => true)) return
    try {
      await updateVersion(docId, v.id, { name })
      onError(null)
    } catch (e) {
      onError(backendErrorText(e))
    }
    await onChanged() // 旧上下文的 `reload` 自己不发请求
  }

  const act = (fn: () => Promise<unknown>) => async () => {
    try {
      await fn()
      onError(null)
    } catch (e) {
      onError(backendErrorText(e))
    }
    await onChanged() // 旧上下文的 `reload` 自己不发请求
  }

  const remove = async () => {
    const after = afterAwait(ctx)
    const ok = await askTimelineConfirm({
      title: msg('versions.deleteTitle', { name: versionDisplayName(v) || formatTime(v.ts) }, 'dialogs'),
      body: msg('versions.deleteBody', undefined, 'dialogs'),
      confirmLabel: msg('actions.delete', undefined, 'common'),
      danger: true,
    })
    // 确认框开着的时候也可能换了项目 / 排版：那就什么都不做
    if (!after(() => ok)) return
    if (selected) useTimelineStore.getState().setPreview(null)
    await act(() => deleteVersion(docId, v.id))()
  }

  const index = all.indexOf(v)
  // 一行的动作只有一颗 ⋯（2026-10-07 设计审计 §10.2：此前「预览」「改名」两颗图标 + ⋯，三个入口说的是同一张清单）。
  // ⋯ / 右键 / ⇧F10 是同一份菜单（`RowMenu`）；点行本身弹出对比小卡片（预览 + 恢复到这里）
  const menu = useRowMenu()
  // 这个上下文有一次恢复在飞（哪一行发起的都算）：所有行的「恢复到这里」一起禁用
  const restoreLocked = useTimelineStore((s) => s.restoring) === ctx
  const renamingFromMenu = useRef(false)
  return (
    <li className="group/node" data-timeline-node={v.id} data-timeline-named={named || undefined}>
      <div
        {...menu.rowProps}
        className={cn(
          'group flex items-center gap-1 rounded-md pr-1.5',
          selected ? 'bg-selected' : peeking ? 'bg-surface-hover' : 'hover:bg-surface-hover',
        )}
      >
        <Popover
          open={cardOpen && !renaming}
          onOpenChange={onCardOpenChange}
          side="left"
          align="start"
          width={CARD_W}
          ariaLabel={vd('compareLabel')}
          trigger={
            <button
              type="button"
              // 双击改名：单击只选中、不开模态，所以双击的第二下仍落在这一行上
              onDoubleClick={(e) => {
                e.preventDefault()
                onCardOpenChange(false)
                onRename(true)
              }}
              aria-expanded={cardOpen}
              data-timeline-row
              className="flex min-w-0 flex-1 items-center gap-2.5 rounded-md py-1.5 pl-3 text-left outline-none focus-visible:focus-ring"
            >
              <RowThumb docId={docId} meta={v} />
              <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                <span className="flex items-center gap-1.5">
                  <span className={cn('shrink-0 text-sm tabular-nums text-ink', selected && 'font-medium')}>
                    {formatTime(v.ts)}
                  </span>
                  {named && <Bookmark size={ICON_SIZE.sm} filled className="shrink-0 text-accent" aria-hidden />}
                  {/* 自动节点的名字由后端按时间生成，与这里的时间重复，所以只显示
                      **用户起的**名字（`versionDisplayName`）；命名节点的名字加重 */}
                    {!renaming && (
                      <span
                        className={cn(
                          'min-w-0 flex-1 truncate text-sm',
                          named ? 'font-medium text-ink' : 'text-ink-2',
                        )}
                        data-timeline-name
                      >
                        {versionDisplayName(v)}
                      </span>
                    )}
                    {renaming && <span className="flex-1" />}
                  </span>
                  <span className="text-xs text-ink-3">
                    {versionSummaryText(versionSummary(v, comparableEarlier(all, index)))
                      .map(formatMessage)
                      .join(' · ')}
                  </span>
                  {/* 这一版拍的是哪张画布（R-03）。旧节点没有这个字段，**照实说「不知道」**，
                      不猜成当前画布（左栏审计 L21）。 */}
                  {showCanvas && (
                    <span className="truncate type-meta">
                      {v.canvasId
                        ? vd('fromCanvas', { name: v.canvasName || v.canvasId })
                        : vd('fromUnknownCanvas')}
                    </span>
                  )}
                </span>
                <KindMark meta={v} />
              </button>
          }
        >
          <CompareCard
            docId={docId}
            meta={v}
            summary={versionSummaryText(versionSummary(v, comparableEarlier(all, index)))
              .map(formatMessage)
              .join(' · ')}
            locked={restoreLocked}
            onRestore={() => {
              onCardOpenChange(false)
              return onRestore()
            }}
            onEnlarge={(doc) => {
              onCardOpenChange(false)
              onEnlarge(doc)
            }}
            onCancel={() => onCardOpenChange(false)}
          />
        </Popover>
        <RowMenu
          state={menu}
          label={vd('more')}
          data-timeline-more
          // 从菜单进改名：关菜单时不把焦点还给 ⋯（那一下就是改名框的 blur——框一出现就按「没改」提交收起了）
          onCloseAutoFocus={(e) => {
            if (!renamingFromMenu.current) return
            renamingFromMenu.current = false
            e.preventDefault()
          }}
        >
          <MenuItem
            icon={Pencil}
            data-timeline-rename-button
            onSelect={() => {
              // 两件事都要：等菜单卸掉再展开（菜单开着时它的焦点圈会把改名框的焦点拽回去），
              // 并且关菜单时不把焦点还给 ⋯（见上面的 onCloseAutoFocus）
              renamingFromMenu.current = true
              window.setTimeout(() => onRename(true), 0)
            }}
          >
            {vd(named ? 'rename' : 'name')}
          </MenuItem>
          {named && (
            <MenuItem icon={Bookmark} onSelect={act(() => updateVersion(docId, v.id, { named: false }))}>
              {vd('unname')}
            </MenuItem>
          )}
          <MenuItem icon={Copy} onSelect={act(() => duplicateVersion(docId, v.id))}>
            {vd('duplicate')}
          </MenuItem>
          <MenuSeparator />
          <MenuItem icon={Trash2} danger data-timeline-delete onSelect={() => void remove()}>
            {vd('delete')}
          </MenuItem>
        </RowMenu>
      </div>
      {renaming && (
        <div className="px-3 pb-1.5">
          <input
            autoFocus
            value={draft}
            aria-label={vd('versionName')}
            placeholder={vd('namePlaceholder')}
            data-timeline-rename
            maxLength={VERSION_NAME_MAX}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={() => void commitName()}
            onKeyDown={(e) => {
              e.stopPropagation()
              if (e.key === 'Enter') (e.target as HTMLInputElement).blur()
              if (e.key === 'Escape') {
                setDraft(named ? v.name : '')
                onRename(false)
              }
            }}
            // 行内改名框是「可编辑框」那一副（fieldBox，左栏审计 L31）
            className={cn('h-7 w-full px-1.5 outline-none', FIELD_BOX, FIELD_FOCUS)}
          />
        </div>
      )}
      {children}
    </li>
  )
}

/* ------------------------------ 对比小卡片 -------------------------------- */

const CARD_W = 340
/** 每一格预览的最大高度（px）：竖版页面不把卡片撑出屏幕 */
const CARD_FRAME_MAX_H = 190

/** 每个文档按自己的长宽比在 (maxW, maxH) 盒内 contain；极端长宽比也不撑出盒子（不设最小宽） */
export function cardFrameWidth(page: { w: number; h: number }, maxW: number, maxH: number): number {
  if (!(page.w > 0) || !(page.h > 0)) return maxW
  return Math.min(maxW, (maxH * page.w) / page.h)
}

/**
 * 点时间线一行弹出的小卡片：左「那一刻」右「现在」并排，一句话（这一版比上一版变了什么），
 * 一个主按钮「恢复到这里」+ 取消。只读——唯一会写的是「恢复到这里」，走的仍是
 * `restoreFromRow` → `restoreUnderLock`（同一把锁、同一个 `restoreNode`）。
 * 正文在卡片挂上时才取（Popover 内容只在打开时挂载），关掉就丢。
 */
function CompareCard({
  docId,
  meta,
  summary,
  locked,
  onRestore,
  onEnlarge,
  onCancel,
}: {
  docId: string
  meta: LayoutVersionMeta
  summary: string
  locked: boolean
  onRestore: () => Promise<void>
  onEnlarge: (doc: VersionDocument) => void
  onCancel: () => void
}) {
  const currentDoc = useCurrentDocFor(meta)
  const [doc, setDoc] = useState<VersionDocument | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [approximate, setApproximate] = useState(false)
  const [restoring, setRestoring] = useState(false)
  // 「那一刻」按 overrides 的图还没出好：先垫拍节点时存好的缩略图，出好了再揭开
  // （出好之前 `SnapshotPanel` 画的是磁盘素材，不是这一版的样子）
  const [momentPending, setMomentPending] = useState(true)
  const hasThumb = !!meta.thumb || !!meta.sketch
  useEffect(() => {
    let live = true
    fetchVersionDoc(docId, meta.id)
      .then((v) => live && setDoc(v.doc))
      .catch((e) => live && setFailed(backendErrorText(e)))
    return () => {
      live = false
    }
  }, [docId, meta.id])
  // 卡片也只看节点记录的那一张画布；项目正文取不出记录画布就明确失败（不拿第一张顶）
  const momentDoc = useMemo(() => (doc ? versionCanvasDoc(doc, meta) : null), [doc, meta])
  const unresolved = !!doc && !momentDoc
  // 浮层 p-2 + 灰底 p-2 + 两格间距
  const half = (CARD_W - 16 - 16 - 12) / 2
  // 两格都对准内容。页面一样大时用**同一个框**（两边内容的并集），位置变了要看得出来；
  // 页面尺寸变过就各裁各的，各按自己的比例（Codex #1349）
  const momentPage = momentDoc?.page ?? meta.sketch?.page ?? meta.page ?? currentDoc.page
  const momentObjects = momentDoc?.objects ?? meta.sketch?.objects
  const momentBox = momentObjects ? contentBox(momentPage, momentObjects) : null
  const currentBox = contentBox(currentDoc.page, currentDoc.objects)
  const samePage = momentPage.w === currentDoc.page.w && momentPage.h === currentDoc.page.h
  const shared = samePage ? unionBox(momentBox, currentBox) : null
  const frame = (d: FigureDocument | null, caption: string, which: 'moment' | 'current') => {
    const page = which === 'moment' ? momentPage : currentDoc.page
    const cropBox = samePage ? shared : which === 'moment' ? momentBox : currentBox
    const b = cropBox ?? page
    const width = cardFrameWidth(b, half, CARD_FRAME_MAX_H)
    const placeholder = which === 'moment' && hasThumb && (!d || momentPending)
    return (
      <figure className="flex flex-col items-center gap-1" style={{ width: half }} data-timeline-card-frame={which}>
        <div className="relative" style={{ width }} data-timeline-card-box>
          <CropFrame
            page={page}
            box={cropBox}
            width={width}
            height={(width * b.h) / b.w}
            className="rounded-xs border border-border"
          >
            {(pageWidth) => (
              <>
                {d ? (
                  <LayoutSnapshot
                    doc={d}
                    renderOverrides
                    displayWidth={pageWidth}
                    onApproximate={which === 'moment' ? setApproximate : undefined}
                    onPending={which === 'moment' ? setMomentPending : undefined}
                  />
                ) : (
                  <span className="block size-full bg-paper" />
                )}
                {placeholder && (
                  <span className="absolute inset-0 block bg-paper" data-timeline-card-placeholder>
                    {meta.thumb ? (
                      <VersionThumbImage docId={docId} meta={meta} page={momentPage} />
                    ) : (
                      meta.sketch && (
                        <CanvasThumb page={meta.sketch.page} objects={meta.sketch.objects} className="size-full" />
                      )
                    )}
                  </span>
                )}
              </>
            )}
          </CropFrame>
          {placeholder && <Spinner size={ICON_SIZE.xs} className="absolute bottom-1 right-1 text-ink-3" />}
        </div>
        <figcaption className="type-caption">{caption}</figcaption>
      </figure>
    )
  }
  return (
    <div className="flex flex-col gap-2" data-timeline-card={meta.id}>
      <div className="relative flex min-h-24 items-start justify-between gap-3 rounded-md bg-canvas p-2">
        {failed || unresolved ? (
          <p className="p-2 text-sm text-danger" data-timeline-card-error>
            {failed ?? vd('previewCanvasMissing')}
          </p>
        ) : doc || hasThumb ? (
          <>
            {frame(momentDoc, vd('sideMoment'), 'moment')}
            {frame(currentDoc, vd('sideCurrent'), 'current')}
          </>
        ) : (
          <p className="text-shimmer w-full p-4 text-center text-ink-3" data-timeline-card-loading>
            {vd('loadingSnapshot')}
          </p>
        )}
        <IconButton
          iconSize="sm"
          label={vd('enlarge')}
          data-timeline-card-enlarge
          className="absolute right-1 top-1"
          disabled={!doc || unresolved}
          onClick={() => {
            if (doc && momentDoc) onEnlarge(doc)
          }}
        >
          <Eye size={ICON_SIZE.sm} className="text-ink-2" />
        </IconButton>
      </div>
      {approximate && <p className="type-caption">{vd('previewApproximate')}</p>}
      {summary && (
        <p className="text-sm text-ink-2" data-timeline-card-summary>
          {summary}
        </p>
      )}
      <div className="flex items-center justify-end gap-2">
        <Button size="sm" onClick={onCancel} data-timeline-card-cancel>
          {translate('actions.cancel', { ns: 'common' })}
        </Button>
        <Button
          variant="primary"
          size="sm"
          loading={restoring}
          disabled={locked || !!failed || unresolved}
          data-timeline-card-restore
          onClick={async () => {
            setRestoring(true)
            try {
              await onRestore()
            } finally {
              setRestoring(false)
            }
          }}
        >
          <RotateCcw size={ICON_SIZE.sm} />
          {vd('restore')}
        </Button>
      </div>
    </div>
  )
}

/**
 * 恢复落点的四条岔路（R-03）。返回 false = 用户取消，一个字节都不写。
 *
 * 判据本身在 `lib/versionTarget.ts`；这里只负责"每一条该说什么话"。
 * 会覆盖当前画布的那两条（原画布已删除 / 节点没有画布身份）措辞最重，
 * 因为它们是唯一会盖掉**别的画布**内容的路径。
 */
async function confirmRestoreTarget(meta: LayoutVersionMeta): Promise<boolean> {
  const s = useDocumentStore.getState()
  // 当前画布的名字取活文档的（`canvases` 里那一条要等下次切画布才同步改名）
  const here = s.doc.name
  const target = resolveRestoreTarget(meta, s)
  // 单图编辑没有「画布」这回事（beta 0.19.3b3 反馈）：此刻画布上只有一张图、这一版也只有一张图时按「图」说
  const current = soleFigure(s.doc)
  const verFigures = meta.figures ?? []
  const verFigure = verFigures.length === 1 ? figureLabel(verFigures[0]) : null
  if (target.kind === 'same') {
    // 恢复会让画布上的图变了（换了、多了、少了——含单图编辑 ↔ 排版）：先说一声。
    // 只比「哪几张图」，不比图内修改：同一组图的旧版本照旧直接恢复（beta 0.19.3b3 反馈：
    // 原先只在「一张换一张」时问，一张变四张的排版直接闪过去、右栏也跟着变了样）
    const now = figuresOf(s.doc)
    if (verFigures.length && !sameFigures(now, verFigures)) {
      const undo = modKey('Z')
      const ask = (title: UiMessage, body: UiMessage) =>
        askTimelineConfirm({ title, body, confirmLabel: msg('actions.continue', undefined, 'common') })
      if (verFigures.length > 1) {
        const names = verFigures.slice(0, 3).map(figureLabel).join('、')
        return ask(
          msg('versions.restoreLayoutTitle', { n: verFigures.length }, 'dialogs'),
          msg(
            verFigures.length > 3 ? 'versions.restoreLayoutBodyMore' : 'versions.restoreLayoutBody',
            { n: verFigures.length, names, undo },
            'dialogs',
          ),
        )
      }
      if (current) {
        return ask(
          msg('versions.restoreReplaceFigureTitle', { name: verFigure }, 'dialogs'),
          msg('versions.restoreReplaceFigureBody', { to: objectLabel(current), undo }, 'dialogs'),
        )
      }
      return ask(
        msg('versions.restoreReplaceFigureTitle', { name: verFigure }, 'dialogs'),
        msg('versions.restoreReplaceFiguresBody', { m: now.length, undo }, 'dialogs'),
      )
    }
    return true
  }
  if (target.kind === 'other' && current && verFigure) {
    return askTimelineConfirm({
      title: msg('versions.restoreOtherFigureTitle', { name: verFigure }, 'dialogs'),
      body: msg('versions.restoreOtherFigureBody', { from: verFigure, to: objectLabel(current) }, 'dialogs'),
      confirmLabel: msg('actions.continue', undefined, 'common'),
    })
  }
  if (target.kind === 'other') {
    return askTimelineConfirm({
      title: msg('versions.restoreOtherCanvasTitle', { name: target.name }, 'dialogs'),
      body: msg(
        'versions.restoreOtherCanvasBody',
        { from: target.name, to: here },
        'dialogs',
      ),
      confirmLabel: msg('actions.continue', undefined, 'common'),
    })
  }
  return askTimelineConfirm({
    title: msg(
      target.kind === 'missing'
        ? 'versions.restoreMissingCanvasTitle'
        : 'versions.restoreUnknownCanvasTitle',
      undefined,
      'dialogs',
    ),
    body:
      target.kind === 'missing'
        ? msg('versions.restoreMissingCanvasBody', { from: target.from, to: here }, 'dialogs')
        : msg('versions.restoreUnknownCanvasBody', { to: here }, 'dialogs'),
    confirmLabel: msg('actions.continue', undefined, 'common'),
    danger: true,
  })
}

/**
 * 整份项目节点（schema 3 / 4）的恢复确认。与 `confirmRestoreTarget` 分开：
 * 项目节点换的是**所有画布**，不是「切到某张画布再写入」，措辞必须说清后果。
 */
function confirmProjectRestore(): Promise<boolean> {
  return askTimelineConfirm({
    title: msg('versions.restoreProjectTitle', undefined, 'dialogs'),
    body: msg('versions.restoreProjectBody', undefined, 'dialogs'),
    confirmLabel: msg('actions.continue', undefined, 'common'),
  })
}

/**
 * 恢复到一个节点（ADR 0101）。抽屉里的按钮与预览横幅上的按钮**共用这一份**。
 *
 * 1. 先收掉还开着的连续编辑（否则这次 commit 会被并进上一条历史，一次撤销同时
 *    吐出「刚才那笔编辑」和「整份恢复」；issue #131）；
 * 2. **schema 2**：落点由节点自己的画布身份决定（R-03），要切画布先切；
 *    **schema 3 / 4**：节点正文是整份项目，不切画布，`switchDocument` 换进同一个排版；
 * 3. **先把当前状态存成「恢复前」关键时刻节点**——存不下来就不恢复：那个节点是
 *    恢复这件事本身能被撤销的保证（ADR 0101），没有它的恢复就是一次覆盖。
 *    项目节点备份的也必须是**整份项目**（`takeProjectCheckpoint`），否则别的画布
 *    会落在恢复后的样子、回不去；
 * 4. schema 2 一次 `commit`（`restoreLayoutVersion`）写入，⌘Z 一步退回；schema 3 / 4
 *    换整份项目，撤销栈随之清空，退回靠「恢复前」节点。
 *
 * 返回 true = 写进去了。
 */
export async function restoreNode(
  meta: LayoutVersionMeta,
  versionDoc: VersionDocument,
  /**
   * 调用方已经问过了（行 / 卡片入口在上锁开预览**之前**问，见 `restoreFromRow`）。
   * `projectConfirmed` = 问的是「整份项目」那一句，而不是「盖当前画布」。
   */
  opts?: { confirmed?: boolean; projectConfirmed?: boolean },
): Promise<boolean> {
  if (writesBlocked()) return false
  const projectNode = isProjectVersion(versionDoc)
  finishActiveGesture()
  // 确认框与「恢复前」节点之间都可能换了项目 / 排版：那时再写，A 的节点会被写进 B
  const after = afterAwait()
  // 项目节点记录的画布取不出来：预览画不出这一版，恢复也不猜（一张都不写）。
  // schema 2 没有「取哪张画布」这一步，行为不变。
  if (projectNode && !versionCanvasDoc(versionDoc, meta)) {
    // 节点正文与它记录的画布对不上属于数据坏了，重试恢复只会再失败一次：真做不了 →「发送问题反馈」
    after(() =>
      useUiStore
        .getState()
        .setStatus(msg('versions.previewCanvasMissing', undefined, 'dialogs'), 'error', {
          action: feedbackAction(),
        }),
    )
    return false
  }
  const confirmed = projectNode
    ? opts?.projectConfirmed || (await confirmProjectRestore())
    : opts?.confirmed || (await confirmRestoreTarget(meta))
  if (!after(() => confirmed) || writesBlocked()) return false
  // schema 2：原画布还在 → 切过去再写（「恢复前」拍的因此是**即将被覆盖的那张**）；
  // 已删除 / 没有身份 → 用户刚点头同意写进当前画布。
  // schema 3 / 4：目标由正文自己的 activeCanvasId 决定，不按节点记的 canvasId 猜。
  const target = projectNode ? null : resolveRestoreTarget(meta, useDocumentStore.getState())
  if (target?.kind === 'other') useDocumentStore.getState().switchCanvas(target.canvasId)
  // 写进的是被覆盖的这张画布：它上面的图换了（不是切去别的画布），「恢复前」就属于被换掉的那张图。
  // 整份项目节点不按单张画布算：恢复前后的激活画布都可能不是同一张。
  const figuresBefore =
    projectNode || target?.kind === 'other' ? null : figuresOf(useDocumentStore.getState().doc)
  const hashBefore = documentDigest(useDocumentStore.getState().doc)
  recordDiagnosticEvent({
    type: 'layout_version.restore.request',
    version: versionHash(meta.id),
    document_hash: hashBefore,
    past_count: useDocumentStore.getState().past.length,
    future_count: useDocumentStore.getState().future.length,
  })
  try {
    if (projectNode) {
      await takeProjectCheckpoint({
        auto: true,
        moment: 'before_restore',
        name: vd('beforeRestore', { time: formatTime(Date.now()) }),
        programName: true,
        allowEmpty: true,
      })
    } else {
      await takeCheckpoint({
        auto: true,
        moment: 'before_restore',
        name: vd('beforeRestore', { time: formatTime(Date.now()) }),
        programName: true,
        allowEmpty: true,
      })
    }
  } catch (e) {
    after(() =>
      useUiStore
        .getState()
        .setStatus(msg('versions.restoreFailed', { error: backendErrorText(e) }, 'dialogs'), 'error'),
    )
    return false
  }
  // 「恢复前」节点已经存下了（服务端事实，留着）；上下文换了就不写
  if (!after(() => true) || writesBlocked()) return false
  const label = versionDisplayName(meta) || formatTime(meta.ts)
  // 面板 overrides 的身份原样恢复，不按此刻的 manifest 重抄（ADR 0083）
  const restored = await restoreLayoutVersion(
    msg('versions.restoreHistory', { name: label }, 'dialogs'),
    versionDoc,
  )
  if (!restored) {
    const saveState = useDocumentStore.getState().saveState
    // 已安装但落盘失败：writer 已给出保存/冲突出口，不把它改说成节点正文损坏。
    if (saveState === 'save_error' || saveState === 'conflict') return false
    // schema 3 / 4 读不出来 / 换文档被取消：一个字节都没写，不能说「已恢复」
    // 项目正文读不出来同样不是重试能好的：真做不了 →「发送问题反馈」
    after(() =>
      useUiStore
        .getState()
        .setStatus(msg('versions.restoreProjectInvalid', undefined, 'dialogs'), 'error', {
          action: feedbackAction(),
        }),
    )
    return false
  }
  if (!after(() => true) || writesBlocked()) return false
  recordDiagnosticEvent({
    type: 'layout_version.restore.complete',
    version: versionHash(meta.id),
    document_hash_before: hashBefore,
    document_hash_after: documentDigest(useDocumentStore.getState().doc),
    auto_backup_created: true,
    past_count: useDocumentStore.getState().past.length,
    future_count: useDocumentStore.getState().future.length,
  })
  useTimelineStore.getState().setPreview(null)
  if (!projectNode && figuresBefore && !sameFigures(figuresBefore, figuresOf(useDocumentStore.getState().doc))) {
    useTimelineStore.setState((st) => ({ revealAll: st.revealAll + 1 }))
  }
  useUiStore
    .getState()
    .setStatus(
      projectNode
        ? msg('versions.restoredProject', { name: label }, 'dialogs')
        : msg('versions.restored', { name: label, undo: modKey('Z') }, 'dialogs'),
      'done',
    )
  return true
}

/**
 * 画布上有哪几张图（面板的 fileId，去重、保持顺序）。与后端 `_version_figures` 同一把尺子：
 * 隐藏的图也算在场（单图编辑 / 排版的模式判据同样计入）。
 */
function figuresOf(doc: FigureDocument): string[] {
  return [...new Set(doc.objects.filter((o): o is PanelObject => o.type === 'panel').map((o) => o.fileId))]
}

function sameFigures(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((x) => b.includes(x))
}

/** 画布上只有一张图时就是它（单图编辑）；否则 null */
function soleFigure(doc: FigureDocument): PanelObject | null {
  const panels = doc.objects.filter((o): o is PanelObject => o.type === 'panel')
  return panels.length === 1 ? panels[0] : null
}

/**
 * 版本里记的图（`figures` 是 fileId）显示成什么：与画布上的图同一个说法（去目录、去扩展名）。
 * 运行脚本出来的图是 `runtime:<脚本>#<图名>`，说的是 `#` 后面那个图名。
 */
function figureLabel(fileId: string): string {
  const id = fileId.startsWith('runtime:') && fileId.includes('#') ? fileId.slice(fileId.lastIndexOf('#') + 1) : fileId
  return id.split('/').pop()?.replace(/\.[^.]+$/, '') || id
}

/**
 * 两个恢复入口（预览对话框页脚、抽屉选中行内联条）**唯一**的调用口（Codex #831 P1）：
 * 在任何 await（取正文、`restoreNode`）之前挂上 `timelineStore.restoring`，并让模态预览对话框
 * 对着这一版开着——它以 `busy` 开着就是这把锁：遮罩挡住画布（没法趁「恢复前」节点还在存
 * 时再编辑，晚到的恢复也就不会盖掉新编辑）、×/Esc/点外面关不掉，抽屉也关不掉。
 * 内联入口原来只把行上那颗按钮转圈，画布照常可改。`restoreNode` 照旧先收掉在途手势。
 *
 * 这个上下文已经有一次恢复在飞（含还在取正文的那段）→ 拒绝，返回 null、什么都不动；锁按
 * `beginRestore` 发的凭据摘，先结束的一次摘不掉后来者的锁。`doc` 可以是取正文的函数：
 * 取回来时换了项目 / 排版就不恢复（同样返回 null）。返回 true = 写进去了。
 *
 * 取正文那段（Codex #831 P1）：模态预览在 **await 之前**就以「加载中」（`doc: null`）对着
 * 这一版开起来——锁挂上的同时遮罩就挡住画布，不是等正文回来才挡（只锁抽屉时画布照常可改，
 * 那段时间的编辑不换上下文，晚到的 `restoreNode` 会把它整份盖掉）。再兜一层：开工时记下
 * 编辑历史的标记（`editMark`），正文回来时变了（有编辑 / 撤销 / 重做 / 手势收尾 / 换画布
 * 落了地）就放弃这次恢复：不写、不打「恢复前」节点，返回 false。
 */
/**
 * 文档的「编辑修订」：用户能落进文档的每一笔（commit / 撤销 / 重做 / 事务累积 / 换画布）都
 * 会换掉其中某个引用；派生同步（`applyDerivedUpdate`）不进 `past` / `future`，不算编辑。
 */
function editMark() {
  const s = useDocumentStore.getState()
  return [s.past, s.future, s.txn, s.activeCanvasId] as const
}

function sameEditMark(a: ReturnType<typeof editMark>, b: ReturnType<typeof editMark>): boolean {
  return a.every((x, i) => x === b[i])
}

async function restoreUnderLock(
  ctx: string,
  docId: string,
  meta: LayoutVersionMeta,
  doc: VersionDocument | (() => Promise<VersionDocument>),
  opts?: { confirmed?: boolean; projectConfirmed?: boolean },
): Promise<boolean | null> {
  const token = useTimelineStore.getState().beginRestore(ctx)
  if (token === null) return null
  try {
    let body: VersionDocument
    if (typeof doc === 'function') {
      const mark = editMark()
      const open = useTimelineStore.getState().preview
      if (!(open?.docId === docId && open.meta.id === meta.id)) {
        useTimelineStore.getState().setPreview({ docId, meta, doc: null })
      }
      body = await doc()
      // 换了项目 / 排版才取回来：这次恢复作废，旧上下文的什么都不动
      if (!afterAwait(ctx)(() => true)) return null
      // 取正文期间文档被改过：那笔编辑比这次恢复新，不盖掉它
      if (!sameEditMark(mark, editMark())) {
        useUiStore.getState().setStatus(msg('versions.restoreAbortedEdited', undefined, 'dialogs'), 'error')
        return false
      }
    } else body = doc
    const tl = useTimelineStore.getState()
    const cur = tl.preview
    if (!(cur?.docId === docId && cur.meta.id === meta.id && cur.doc)) {
      tl.setPreview({ docId, meta, doc: body })
    }
    return await restoreNode(meta, body, opts)
  } finally {
    useTimelineStore.getState().endRestore(token)
  }
}

/* ------------------------------- 与当前的差异 ------------------------------- */

/**
 * 「这一刻与现在比变了什么」。「现在」指的是**这个节点所属画布**的当前内容，不是
 * 恰好激活的那张：拿激活画布去和另一张画布的节点做 diff，差异栏里全是无中生有的
 * 「新增 12 个对象」（R-03）。
 */
function useCurrentDocFor(meta: LayoutVersionMeta): FigureDocument {
  const activeDoc = useDocumentStore((s) => s.doc)
  const canvases = useDocumentStore((s) => s.canvases)
  const activeCanvasId = useDocumentStore((s) => s.activeCanvasId)
  return useMemo(() => {
    if (!meta.canvasId || meta.canvasId === activeCanvasId) return activeDoc
    const c = canvases.find((x) => x.id === meta.canvasId)
    return c ? canvasToDoc(c) : activeDoc
  }, [meta.canvasId, activeCanvasId, activeDoc, canvases])
}

function NodeDiff({ versionDoc, currentDoc }: { versionDoc: FigureDocument; currentDoc: FigureDocument }) {
  const diff = useMemo(() => diffDocs(versionDoc, currentDoc), [versionDoc, currentDoc])
  if (diff.length === 0) return <p className="type-caption">{vd('noDiff')}</p>
  return (
    <>
    <h3 className="type-section pb-1.5">{vd('diffTitle')}</h3>
    <ul data-timeline-diff>
      {diff.map((d, i) => (
        <li key={i} className="flex items-start gap-1.5 py-0.5 text-sm text-ink-2">
          <span
            className={cn(
              'mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full',
              // 「新增」是语义色 ok，不是 accent（宪法第一节；左栏审计 L33）
              d.kind === 'add' && 'bg-ok',
              d.kind === 'remove' && 'bg-danger',
              d.kind !== 'add' && d.kind !== 'remove' && 'bg-ink-faint',
            )}
          />
          <span>{d.text}</span>
        </li>
      ))}
    </ul>
    </>
  )
}

/* ------------------------------- 预览对话框 --------------------------------- */

type PreviewView = 'moment' | 'side' | 'overlay'
const ZOOM_STEPS = [0.5, 0.75, 1, 1.5, 2, 3]

/**
 * 节点预览对话框（ADR 0101；用户 2026-09-27 反馈后从「盖在画布上」改成模态对话框）。
 *
 * 盖在画布上的只读层让人分不清「我是不是在改真东西」；模态对话框把这件事说死：
 * 画布在遮罩后面一动不动，对话框里的一切都是只读的，唯一会写的是「恢复到这里」。
 *
 * - 左边是那一刻的排版大图（面板按那一刻自己的 overrides 出图），可以缩放 / 适配；
 *   「与当前对比」两种：并排（那一刻 | 当前）与叠加（底图 = 那一刻，描边 = 当前）。
 * - 右边是差异列表。
 * - 默认焦点在「关闭」上：回车不会误触恢复。
 * - 恢复在飞时整个对话框锁住（`busy`：右上角关闭 / Esc / 点外面都不关）：「恢复前」
 *   节点还没存完就让人关掉回去编辑，晚到的恢复会把这些新编辑整份盖掉（Codex #679）。
 *   忙按上下文记账：A 的恢复还在飞时换到 B，B 的预览不该被锁住。
 */
export function TimelinePreviewDialog() {
  useTranslation(['dialogs', 'common'])
  const preview = useTimelineStore((s) => s.preview)
  const docId = useDocumentStore((s) => s.documentId)
  const gen = useTimelineStore((s) => s.gen)
  const ctx = timelineCtxKey(gen, docId)
  const active = preview && preview.docId === docId ? preview : null
  // 锁在 timelineStore 里，抽屉内联条的恢复也挂这同一把（`restoreUnderLock`）
  const restoring = useTimelineStore((s) => s.restoring) === ctx
  const close = () => useTimelineStore.getState().setPreview(null)
  const restore = async (meta: LayoutVersionMeta, doc: VersionDocument) => {
    await restoreUnderLock(ctx, docId, meta, doc)
  }
  return (
    <Dialog
      busy={restoring}
      // 默认焦点落在对话框容器上（Dialog 的默认）：回车什么都不触发，不会误触恢复。
      // 页脚不再另摆一颗「关闭」——右上角 × 与 Esc 就是关闭（2026-10-07 设计审计 §10.2：两个关闭重复）
      open={!!active}
      onOpenChange={(v) => {
        if (!v) close()
      }}
      title={active ? previewTitle(active.meta) : ''}
      anchor="timeline-preview"
      chrome="shell"
      // 宽度走 CSS（窗口缩放时跟着变），不在打开那一刻按 innerWidth 算死一个像素数
      width="min(1200px, 80vw)"
      height="80vh"
    >
      {active && (
        <PreviewBody
          meta={active.meta}
          doc={active.doc}
          restoring={restoring}
          onRestore={restore}
        />
      )}
    </Dialog>
  )
}

function previewTitle(meta: LayoutVersionMeta): string {
  const name = versionDisplayName(meta)
  const time = `${formatDate(meta.ts)} ${formatTime(meta.ts)}`
  return vd('previewTitle', { time, name: name ?? '' }).trim()
}

function PreviewBody({
  meta,
  doc,
  restoring,
  onRestore,
}: {
  meta: LayoutVersionMeta
  doc: VersionDocument | null
  /** 恢复在飞：状态在外层对话框上（它要据此锁住关闭），这里只管按钮 */
  restoring: boolean
  onRestore: (meta: LayoutVersionMeta, doc: VersionDocument) => Promise<void>
}) {
  const currentDoc = useCurrentDocFor(meta)
  const [view, setView] = useState<PreviewView>('moment')
  const [zoom, setZoom] = useState<number | 'fit'>('fit')
  const [approximate, setApproximate] = useState(false)
  const stageRef = useRef<HTMLDivElement>(null)
  const [stage, setStage] = useState({ w: 0, h: 0 })

  useLayoutEffect(() => {
    const el = stageRef.current
    if (!el) return
    const measure = () => setStage({ w: el.clientWidth, h: el.clientHeight })
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // 预览只画**节点记录的那一张画布**：schema 2 原样，schema 3 / 4 从整份项目正文里取。
  // 取不出（记录画布不在正文里）就明确失败——不拿 activeCanvasId / 第一张顶上。
  const momentDoc = useMemo(() => (doc ? versionCanvasDoc(doc, meta) : null), [doc, meta])
  const unresolved = !!doc && !momentDoc
  const page = momentDoc?.page ?? currentDoc.page
  const panes = view === 'side' ? 2 : 1
  const PAD = 32
  // 适配：整张页面放进舞台（并排时每一格各占一半）；数字档是相对适配的倍数
  const fitPx =
    stage.w > 0 && page.w > 0
      ? Math.max(0.1, Math.min((stage.w - PAD * (panes + 1)) / panes / page.w, (stage.h - PAD * 2 - 20) / page.h))
      : 1
  const factor = zoom === 'fit' ? 1 : zoom
  const width = Math.max(40, page.w * fitPx * factor)
  const stepZoom = (dir: 1 | -1) => {
    const cur = zoom === 'fit' ? 1 : zoom
    const next =
      dir > 0 ? ZOOM_STEPS.find((z) => z > cur + 1e-6) : [...ZOOM_STEPS].reverse().find((z) => z < cur - 1e-6)
    if (next != null) setZoom(next === 1 ? 'fit' : next)
  }

  const restore = () => {
    // 恢复的是整份正文（项目节点要换所有画布）；预览画不出来的那一版一个字节都不写
    if (doc && momentDoc) void onRestore(meta, doc)
  }

  const frame = (d: FigureDocument, caption: string | null, opts?: { outlineOver?: FigureDocument }) => (
    <figure
      className="flex shrink-0 flex-col items-center gap-1.5"
      style={{ width }}
      data-timeline-frame={d === momentDoc ? 'moment' : 'current'}
    >
      <Card appearance="raised" padding="none" className="w-full overflow-hidden rounded-xs">
        <LayoutSnapshot doc={d} renderOverrides displayWidth={width} onApproximate={d === momentDoc ? setApproximate : undefined} />
        {opts?.outlineOver && (
          <div className="absolute inset-0 opacity-55" data-timeline-overlay-current>
            <LayoutSnapshot doc={opts.outlineOver} outline />
          </div>
        )}
      </Card>
      {caption && <figcaption className="type-caption">{caption}</figcaption>}
    </figure>
  )

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-timeline-preview={meta.id}>
      <div className="flex min-h-0 flex-1">
        <div className="flex min-w-0 flex-1 flex-col">
          <div className="flex h-10 shrink-0 items-center gap-2 px-3">
            <Segmented
              value={view}
              onChange={setView}
              ariaLabel={vd('viewLabel')}
              data-timeline-view
              className="w-80"
              items={[
                { value: 'moment', label: vd('viewMoment') },
                { value: 'side', label: vd('viewSide') },
                { value: 'overlay', label: vd('viewOverlay') },
              ]}
            />
            <span className="flex-1" />
            <IconButton iconSize="sm" label={vd('zoomOut')} onClick={() => stepZoom(-1)} disabled={factor <= ZOOM_STEPS[0]}>
              <Minus size={ICON_SIZE.sm} className="text-ink-2" />
            </IconButton>
            <span className="w-11 text-center text-xs tabular-nums text-ink-2" data-timeline-zoom>
              {/* 相对「适配」的倍数：适配 = 100% */}
              {`${Math.round(factor * 100)}%`}
            </span>
            <IconButton
              iconSize="sm"
              label={vd('zoomIn')}
              onClick={() => stepZoom(1)}
              disabled={factor >= ZOOM_STEPS[ZOOM_STEPS.length - 1]}
            >
              <Plus size={ICON_SIZE.sm} className="text-ink-2" />
            </IconButton>
            <Button size="sm" disabled={zoom === 'fit'} onClick={() => setZoom('fit')}>
              {vd('zoomFit')}
            </Button>
          </div>
          <div ref={stageRef} className="min-h-0 flex-1 overflow-auto bg-canvas">
            {unresolved ? (
              <p className="p-6 text-center text-sm text-danger" data-timeline-preview-error>
                {vd('previewCanvasMissing')}
              </p>
            ) : !doc ? (
              <p className="text-shimmer p-6 text-center text-ink-3">{vd('loadingSnapshot')}</p>
            ) : (
              <div className="flex min-h-full min-w-max items-center justify-center gap-8 p-8">
                {view === 'side' ? (
                  <>
                    {frame(momentDoc!, vd('sideMoment'))}
                    {frame(currentDoc, vd('sideCurrent'))}
                  </>
                ) : view === 'overlay' ? (
                  frame(momentDoc!, vd('overlayHint'), { outlineOver: currentDoc })
                ) : (
                  frame(momentDoc!, null)
                )}
              </div>
            )}
          </div>
          {approximate && (
            <p className="type-caption shrink-0 px-3 py-1.5">{vd('previewApproximate')}</p>
          )}
        </div>
        <aside className="w-64 shrink-0 overflow-y-auto border-l border-border px-3 py-2">
          {momentDoc ? <NodeDiff versionDoc={momentDoc} currentDoc={currentDoc} /> : null}
        </aside>
      </div>
      <div data-dialog-footer className="flex shrink-0 items-center justify-end gap-2 border-t border-border px-5 pb-4 pt-3">
        <Button
          variant="primary"
          size="lg"
          loading={restoring}
          disabled={!momentDoc}
          onClick={restore}
          data-timeline-preview-restore
        >
          <RotateCcw size={ICON_SIZE.sm} />
          {vd('restore')}
        </Button>
      </div>
    </div>
  )
}

/* ------------------------------ 布局缩略图 -------------------------------- */

/**
 * 预览里一个面板该取哪一档位图：它在屏幕上的物理像素宽（页面显示宽 × 面板占页宽的比例 × DPR）
 * 向上取 `RENDER_BUCKETS` 一档（与画布 `PanelView` 同一把 `pickBucket`）。
 * 此前这里写死 200，1000+ px 宽的预览就是 5 倍放大的低清位图（beta 0.19.0b1 反馈「特别糊」）。
 */
export function snapshotBucket(panelW: number, pageW: number, displayWidth: number, dpr: number): number {
  if (!(pageW > 0) || !(displayWidth > 0)) return 200
  return pickBucket((panelW / pageW) * displayWidth * dpr)
}

/**
 * 真素材缩略：面板用现成的 /api/render 小档位图片按布局摆进等比页面，
 * 文字/形状画轮廓块。不是像素级导出预览，但位置、比例、内容一目了然。
 */
export function LayoutSnapshot({
  doc,
  outline = false,
  renderOverrides = false,
  onApproximate,
  onPending,
  displayWidth,
}: {
  doc: FigureDocument
  outline?: boolean
  /**
   * 这张页面在屏幕上的 CSS 宽度（px）。面板位图按它 × DPR 选档，文字按它缩放字号：
   * 预览对话框里的页面可以有上千 px 宽，永远取 200 档会是 5 倍放大的糊图。
   * 不给 = 缩略档（200）与固定小字，行为与旧版相同。
   */
  displayWidth?: number
  /**
   * 按面板自己的 overrides 出图（而不是磁盘素材）。**只给用户当前展开的那一份
   * 版本详情用**：版本列表里每一条都渲染的话，一次展开就是几十次 matplotlib
   * 往返（heavy 脚本上是分钟级）。
   */
  renderOverrides?: boolean
  /** 有面板的图内修改渲染不出来 —— 调用方据此标注「近似预览」 */
  onApproximate?: (approximate: boolean) => void
  /** 还有面板按 overrides 的图没出好（`renderOverrides` 时才有意义） */
  onPending?: (pending: boolean) => void
}) {
  const assets = useAssetStore((s) => s.byId)
  const approximatePanels = useRef(new Set<string>())
  const reportApproximate = useCallback((id: string, approximate: boolean) => {
    if (approximate) approximatePanels.current.add(id)
    else approximatePanels.current.delete(id)
    onApproximate?.(approximatePanels.current.size > 0)
  }, [onApproximate])
  const loadingPanels = useRef(new Set<string>())
  const onLoading = useCallback(
    (id: string, loading: boolean) => {
      const set = loadingPanels.current
      const had = set.size > 0
      if (loading) set.add(id)
      else set.delete(id)
      if (had !== set.size > 0) onPending?.(set.size > 0)
    },
    [onPending],
  )
  // 子面板的 effect 先于这里跑：一张要出图的面板都没有时，这里报一次「已就绪」
  useEffect(() => {
    onPending?.(loadingPanels.current.size > 0)
  }, [doc, onPending])
  const { w: pw, h: ph } = doc.page
  return (
    <div
      className={cn(
        'relative w-full overflow-hidden rounded-xs border border-border',
        // 纸上的东西用纸上的墨：没写颜色的文字框继承 paper-ink（界面的 ink 在暗色里是浅色）
        outline ? 'bg-transparent' : 'bg-paper text-paper-ink',
      )}
      style={{ aspectRatio: `${pw} / ${ph}` }}
    >
      {doc.objects
        .filter((o) => !o.hidden)
        .map((o) => {
          const style: React.CSSProperties = {
            left: `${(o.x / pw) * 100}%`,
            top: `${(o.y / ph) * 100}%`,
            width: `${(o.w / pw) * 100}%`,
            height: `${(o.h / ph) * 100}%`,
          }
          if (outline) {
            return (
              <div
                key={o.id}
                className="absolute border border-accent"
                style={style}
                title={objectLabel(o)}
              />
            )
          }
          if (o.type === 'panel') {
            return (
              <SnapshotPanel
                key={o.id}
                panel={o}
                style={style}
                mtime={assets[o.fileId]?.mtime}
                renderOverrides={renderOverrides}
                onApproximate={reportApproximate}
                onLoading={onPending ? onLoading : undefined}
                bucket={
                  displayWidth ? snapshotBucket(o.w, pw, displayWidth, window.devicePixelRatio || 1) : 200
                }
              />
            )
          }
          if (o.type === 'text') {
            return (
              <div
                key={o.id}
                className="absolute overflow-hidden whitespace-pre leading-none"
                style={{
                  ...style,
                  // 页面单位是 mm：字号 pt → mm → 屏幕 px（displayWidth / 页宽）
                  fontSize: displayWidth ? Math.max(2, o.sizePt * MM_PER_PT * (displayWidth / pw)) : 6,
                  color: o.color,
                  fontFamily: 'var(--font-doc)',
                  fontWeight: o.bold ? 700 : undefined,
                  fontStyle: o.italic ? 'italic' : undefined,
                  textAlign: o.align,
                }}
              >
                {o.text}
              </div>
            )
          }
          return <div key={o.id} className="absolute border border-paper-ink/40" style={style} />
        })}
    </div>
  )
}

/**
 * 缩略图里的一个面板。
 *
 * `renderOverrides` 打开时按这一版**自己的 overrides** 出图——这正是布局版本
 * 时间线以前缺的东西：只画磁盘素材的话，两个图内布局完全不同的版本长得一模
 * 一样（issue #131）。出不来就退回磁盘图并把 `approximate` 报上去，由外面
 * 明确标注，绝不无提示地拿原图冒充版本视觉状态。
 */
function SnapshotPanel({
  panel,
  style,
  mtime,
  renderOverrides,
  onApproximate,
  onLoading,
  bucket,
}: {
  panel: PanelObject
  style: React.CSSProperties
  mtime?: number
  renderOverrides: boolean
  onApproximate?: (id: string, approximate: boolean) => void
  /** 这张面板按 overrides 的图还在出（出好之前画的是磁盘素材，不是这一版的样子） */
  onLoading?: (id: string, loading: boolean) => void
  /** 取图档位（RENDER_BUCKETS 之一），见 `snapshotBucket` */
  bucket: number
}) {
  const wantsVariant = renderOverrides && (!!panel.chart || panel.overrides.length > 0 || isAdoptedPanel(panel))
  const variant = useVariantPng(
    panel.fileId,
    panel.overrides,
    bucket,
    wantsVariant,
    mtime ?? 0,
    adoptionGuardOf(panel),
    panel.chart ? { chart: panel.chart, chart_source: panel.chartSource, render_profile: panel.chartFrame?.renderProfile ?? 'native-manifest/1' } : undefined,
  )
  useEffect(() => {
    if (renderOverrides) onApproximate?.(panel.id, variant.approximate || (!!panel.chart && !variant.url))
    return () => onApproximate?.(panel.id, false)
  }, [panel.id, panel.chart, variant.url, variant.approximate, renderOverrides, onApproximate])
  // 「还没出好」从第一帧就算：要出图、既没拿到也没失败（hook 的 loading 晚一帧才置上）
  // 零编辑的来源驱动面板 hook 有意不出图（磁盘原像素即是），不算「还在出」
  const pending = wantsVariant && (!!panel.chart || variantNeedsRender(panel.overrides, adoptionGuardOf(panel))) && !variant.url && !variant.approximate
  useEffect(() => {
    if (!onLoading) return
    onLoading(panel.id, pending)
    return () => onLoading(panel.id, false)
  }, [panel.id, pending, onLoading])

  // panelSrc 可能给不出地址（替代传输里没有 HTTP 服务）：一个都拿不到就不画
  // <img>，绝不留一个空 src 让缩略图挂一个碎图标
  const src = variant.url || panelSrc(panel.fileId, panel.fileKind, bucket, mtime)
  if (!src) return null
  return (
    <RetryImg
      src={src}
      alt=""
      className="absolute object-fill"
      style={{
        ...style,
        transform: panel.rotation ? `rotate(${panel.rotation}deg)` : undefined,
        opacity: panel.opacity,
      }}
    />
  )
}

/* -------------------------------- 差异计算 -------------------------------- */

interface DiffLine {
  kind: 'add' | 'remove' | 'geom' | 'z' | 'vis' | 'page' | 'overrides' | 'other'
  text: string
}

const near = (a: number, b: number, eps = 0.05) => Math.abs(a - b) <= eps

/** 差异描述文案；对象名是用户内容，作为插值原样带过去 */
const df = (key: string, values?: Record<string, unknown>) =>
  translate(`versions.diff.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/**
 * 图内修改的差异摘要。
 *
 * 「override 从 8 条变成 8 条」等于什么都没说（issue #131：用户就是靠时间线
 * 判断恢复有没有生效的）。这里按**类别**数：位置、文字、axes 布局、其他，
 * 外加受影响的元素个数与一份 gid/prop 样本。
 *
 * **只出技术标识，绝不出值**：override 的 value 里可能是用户写的图内文字，
 * 版本对比面板不该把它显示出来。
 */
const POS_PROPS = new Set(['pos_frac', 'loc_frac', 'endpoints_frac', 'position'])
const TEXT_PROPS = new Set([
  'text', 'fontsize', 'fontfamily', 'fontweight', 'fontstyle',
  'ha', 'va', 'rotation', 'linespacing',
])
const AXES_PROPS = new Set(['position', 'size_mm', 'aspect', 'figsize'])

function summarizeOverrideDiff(
  a: readonly { gid: string; prop: string; value: unknown }[],
  b: readonly { gid: string; prop: string; value: unknown }[],
) {
  const key = (o: { gid: string; prop: string }) => `${o.gid}\u0000${o.prop}`
  const mapA = new Map(a.map((o) => [key(o), JSON.stringify(o.value)]))
  const mapB = new Map(b.map((o) => [key(o), JSON.stringify(o.value)]))
  const touched: { gid: string; prop: string }[] = []
  for (const k of new Set([...mapA.keys(), ...mapB.keys()])) {
    if (mapA.get(k) === mapB.get(k)) continue
    const [gid, prop] = k.split('\u0000')
    touched.push({ gid, prop })
  }
  let pos = 0
  let text = 0
  let axes = 0
  let other = 0
  for (const { gid, prop } of touched) {
    // position 同时是 axes 布局与位置类：axes 元素上算 axes 布局
    if (prop === 'position' || AXES_PROPS.has(prop)) axes += 1
    else if (POS_PROPS.has(prop)) pos += 1
    else if (TEXT_PROPS.has(prop)) text += 1
    else other += 1
    void gid
  }
  return {
    elements: new Set(touched.map((o) => o.gid)).size,
    pos,
    text,
    axes,
    other,
    sample: touched.slice(0, 6).map((o) => `${o.gid}.${o.prop}`),
  }
}

/** 对象级差异（a = 版本快照，b = 当前文档），文案面向用户 */
export function diffDocs(a: FigureDocument, b: FigureDocument): DiffLine[] {
  const out: DiffLine[] = []
  const byIdA = new Map(a.objects.map((o) => [o.id, o]))
  const byIdB = new Map(b.objects.map((o) => [o.id, o]))

  if (!near(a.page.w, b.page.w) || !near(a.page.h, b.page.h)) {
    out.push({
      kind: 'page',
      text: df('pageSize', { aw: a.page.w, ah: a.page.h, bw: b.page.w, bh: b.page.h }),
    })
  }
  if ((a.page.bg ?? '#FFFFFF') !== (b.page.bg ?? '#FFFFFF') ||
      !!a.page.transparent !== !!b.page.transparent) {
    out.push({ kind: 'page', text: df('pageBackground') })
  }
  if ((a.page.margin ?? 0) !== (b.page.margin ?? 0)) {
    out.push({ kind: 'page', text: df('pageMargin', { a: a.page.margin ?? 0, b: b.page.margin ?? 0 }) })
  }

  for (const o of a.objects) {
    if (!byIdB.has(o.id)) out.push({ kind: 'remove', text: df('removed', { name: objectLabel(o) }) })
  }
  for (const o of b.objects) {
    if (!byIdA.has(o.id)) out.push({ kind: 'add', text: df('added', { name: objectLabel(o) }) })
  }

  const orderA = a.objects.filter((o) => byIdB.has(o.id)).map((o) => o.id)
  const orderB = b.objects.filter((o) => byIdA.has(o.id)).map((o) => o.id)
  if (orderA.join() !== orderB.join()) {
    out.push({ kind: 'z', text: df('zorder') })
  }

  for (const oa of a.objects) {
    const ob = byIdB.get(oa.id)
    if (!ob) continue
    const name = objectLabel(ob)
    const moved = !near(oa.x, ob.x) || !near(oa.y, ob.y)
    const resized = !near(oa.w, ob.w) || !near(oa.h, ob.h)
    if (moved && resized) out.push({ kind: 'geom', text: df('movedAndResized', { name }) })
    else if (moved) {
      out.push({
        kind: 'geom',
        text: df('moved', {
          name,
          dx: (ob.x - oa.x).toFixed(1),
          dy: (ob.y - oa.y).toFixed(1),
        }),
      })
    } else if (resized) out.push({ kind: 'geom', text: df('resized', { name }) })
    if (!!oa.hidden !== !!ob.hidden) {
      out.push({ kind: 'vis', text: df(ob.hidden ? 'hidden' : 'shown', { name }) })
    }
    if (!!oa.locked !== !!ob.locked) {
      out.push({ kind: 'vis', text: df(ob.locked ? 'locked' : 'unlocked', { name }) })
    }
    if (oa.type === 'panel' && ob.type === 'panel') {
      const ca = JSON.stringify(oa.overrides)
      const cb = JSON.stringify(ob.overrides)
      if (ca !== cb) {
        const sum = summarizeOverrideDiff(oa.overrides, ob.overrides)
        out.push({
          kind: 'overrides',
          text: df('overridesDetail', {
            name,
            elements: sum.elements,
            pos: sum.pos,
            text: sum.text,
            axes: sum.axes,
            other: sum.other,
          }),
        })
        // 具体改了哪几个 gid 的哪几条属性——**只列技术标识，不列值**，
        // 用户图内文字的正文一个字都不进这里
        if (sum.sample.length) {
          out.push({ kind: 'overrides', text: df('overridesSample', { list: sum.sample.join('、') }) })
        }
      }
      if (oa.fileId !== ob.fileId) out.push({ kind: 'other', text: df('assetReplaced', { name }) })
      if (JSON.stringify(oa.crop ?? null) !== JSON.stringify(ob.crop ?? null)) {
        out.push({ kind: 'other', text: df('cropChanged', { name }) })
      }
      if ((oa.rotation ?? 0) !== (ob.rotation ?? 0)) {
        out.push({
          kind: 'other',
          text: df('rotationChanged', { name, from: oa.rotation ?? 0, to: ob.rotation ?? 0 }),
        })
      }
    }
    if (oa.type === 'text' && ob.type === 'text') {
      if (oa.text !== ob.text) out.push({ kind: 'other', text: df('textChanged', { name }) })
      else if (
        oa.sizePt !== ob.sizePt || oa.bold !== ob.bold || oa.color !== ob.color ||
        oa.align !== ob.align || (oa.italic ?? false) !== (ob.italic ?? false)
      ) {
        out.push({ kind: 'other', text: df('textStyleChanged', { name }) })
      }
    }
  }

  if (a.guides.length !== b.guides.length) {
    out.push({ kind: 'other', text: df('guides', { from: a.guides.length, to: b.guides.length }) })
  }
  return out
}
