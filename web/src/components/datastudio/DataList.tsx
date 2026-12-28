import { Fragment, useCallback, useMemo, useRef, useState, type CSSProperties, type FocusEvent, type KeyboardEvent, type MouseEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Check, OctagonAlert, File, FileExclamationPoint, Folder, Layers2, LayoutGrid } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Spinner } from '@/components/ui/Spinner'
import { listRowClass, rowMetaClass } from '@/components/ui/listRow'
import { MiddleEllipsis } from '@/components/ui/MiddleEllipsis'
import { TreeBranch } from '@/components/ui/TreeBranch'
import { TreeChevron, TreeIcon } from '@/components/ui/TreeRow'
import { isTreeNavKey, treeKeyAction } from '@/components/ui/treeKeys'
import { cn } from '@/lib/utils'
import { sameTable, tableKey, withOverview, type DataFileRow, type DataRow, type RowStatus, type TableRef } from '@/lib/dataFigure'
import { DATA_LINK_MOUNT, type AiDataOverview } from '@/lib/api'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { MenuItem, PointMenu } from '@/components/ui/Menu'
import { DataBatchMenu } from './DataBatchMenu'
import { useSelectionPanelShown } from './DataSelectionPanel'
import { useFormatMessage } from '@/i18n/react'
import type { UiMessage } from '@/i18n'

/**
 * 一次选多份（ADR 0178 多选一节）：⌘ / Ctrl + 点加进 / 移出，Shift + 点选一段（按当前可见的可选行顺序），任何时候都能用；
 * ⌘ / Ctrl + 空格切换，Esc 清掉；「多选」多选态下普通单击 / Enter / 空格也是加选 / 取消；选了 ≥ 2 份在最后点的那一行旁弹出 `DataBatchMenu`。
 * 已选的行是白底浮起的卡片（`bg-surface` + 细描边，字重 medium），行尾行数换成对勾；行数任何时候都在。
 * 能点开出图的行（状态是 `table` 或 `unsure` 即「没认准」，含 xlsx 的工作表行）能进多选，读不了 / 没读的行 ⌘ / Shift 点没有反应。
 * 开画之后行尾说这一份此刻的进度：等着（灰字）/ 转圈 / 已画（普通行）/ 没画出来（深一档的字 + 小感叹号，原因放 title；
 * 普通行，单击 = 开它的临时标签，单份流程自己会说清楚为什么）；状态按 `tableKey` 给，清单重读不丢。
 */
export interface DataListMulti {
  selected: ReadonlySet<string>
  /** 多选态（「选多份」按下）：普通单击 = 加选 / 取消、不开临时标签 */
  pickMode?: boolean
  /** 整批进行中：这一批自己的行（等着 / 在画 / 已画）不再响应加选 / 取消（点行 = 开它的临时标签看候选），别的行照常能选，等这一批画完 */
  running?: boolean
  rowStates: Record<string, { state: 'queued' | 'running' | 'done' | 'failed'; reason?: UiMessage | null }>
  onToggle: (ref: TableRef) => void
  /** Shift + 点：选一段（`visible` = 此刻可见的可选行，按画面顺序） */
  onRange: (ref: TableRef, visible: TableRef[]) => void
  onClear: () => void
}

/** 子文件夹默认展开的数据文件总数上限：总数少于它全展开，多了只展开顶层（上百个文件时不一屏铺满） */
export const AUTO_EXPAND_BELOW = 30
/**
 * 底部淡出带（px）：`solid` = 完全隐去的高度（AI 小图标 28px + 离底 16px 再留 4px；胶囊 36px + 16px 再留 4px），
 * `ramp` = 往上渐变的高度，`pad` = 清单底部内边距（= 两者之和，滚到底最后一行整行在带上方）。没有图标 / 胶囊时不加淡出带，只留底部内边距。
 */
const FADE = { icon: { solid: 48, ramp: 28, pad: 80 }, pill: { solid: 56, ramp: 28, pad: 88 } } as const
const FADE_NONE = { solid: 0, ramp: 0, pad: 12 } as const
/** 展开时只给前若干个子项做错峰淡入（几百行也不卡） */
const STAGGER_MAX = 8

type Node =
  | { kind: 'dir'; key: string; name: string; depth: number; children: Node[]; count: number }
  | { kind: 'file'; key: string; depth: number; file: DataFileRow }

const baseName = (p: string): string => p.slice(p.lastIndexOf('/') + 1)

/** 路径清单 → 目录树：根目录的文件直接在顶层，目录各一个文件夹节点（嵌套按路径）；同层文件夹在前 */
function buildTree(rows: DataFileRow[]): Node[] {
  const root: Node = { kind: 'dir', key: '', name: '', depth: -1, children: [], count: 0 }
  for (const f of rows) {
    const parts = f.path.split('/')
    let cur = root
    for (let i = 0; i < parts.length - 1; i++) {
      const key = parts.slice(0, i + 1).join('/')
      let next = cur.children.find((c): c is Extract<Node, { kind: 'dir' }> => c.kind === 'dir' && c.key === key)
      if (!next) {
        next = { kind: 'dir', key, name: parts[i]!, depth: i, children: [], count: 0 }
        cur.children.push(next)
      }
      next.count += 1
      cur = next
    }
    cur.children.push({ kind: 'file', key: f.path, depth: parts.length - 1, file: f })
  }
  const order = (n: Node[]) => {
    n.sort((a, b) => (a.kind === b.kind ? 0 : a.kind === 'dir' ? -1 : 1))
    for (const c of n) if (c.kind === 'dir') order(c.children)
  }
  order(root.children)
  return root.children
}

/**
 * 左列「数据」：一棵文件树（`role="tree"`）。文件夹行 = 箭头 + 文件夹图标 + 名字 + 行尾里面有几个数据文件，点整行展开 / 收起；
 * xlsx 与文件夹同一套展开交互（子项是工作表，行尾是它的行数）。文件行单行：类型图标 + 名字，行尾灰字写次要信息
 * （`32 行` / `待确认` / `无法读取` / `未读取`，完整信息进 title）。悬停 = 浅灰底，选中 = 更实的底（`listRowClass`）。
 * 键盘：↑ ↓ 走行、→ 展开、← 收起 / 回父、Enter / 空格 打开；展开 / 收起是高度过渡 + 子项错峰淡入（`TreeBranch` + `animate-rise-in`，
 * 减少动态效果时全局兜底直接切换）。行状态全由后端的清单给。**不把文件名放进 data-\***（诊断轨迹会记 data 属性）。
 */
export function DataList({
  rows,
  selected,
  overviews,
  onSelect,
  onFocusRow,
  onConfirm,
  multi,
  floatInset,
}: {
  /** 清单左下角有悬浮的 AI 小图标（`icon`）或居中的连接胶囊（`pill`）：清单靠底的那一带用渐变淡出、图标 / 胶囊那一带完全隐去，
   * 底部内边距按淡出带算，滚到底最后一行仍整行露在淡出带上方；没有（false / 不给）时不淡出 */
  floatInset?: 'icon' | 'pill' | false
  rows: DataFileRow[]
  selected: TableRef | null
  /** 用户改过表头行后，这一行说重读后的行数（键 = 路径） */
  overviews: Record<string, AiDataOverview | undefined>
  /** `keep`：⌘ / Shift / ⌘+空格点在不能选的行上带来的（只看一眼它的说明，别清掉已有的多选） */
  onSelect: (ref: TableRef, keep?: boolean) => void
  /** 键盘移到某个文件行（↑↓ / Tab）：卡片开着时预览跟着换（像访达的快速查看） */
  onFocusRow?: (ref: TableRef) => void
  /** 在已经选中的文件行上按 Enter：= 卡片的主按钮；返回 true 表示处理了 */
  onConfirm?: (ref: TableRef) => boolean
  /** 多选（不给 = 没有这个功能，行为与单选时逐字相同） */
  multi?: DataListMulti
}) {
  const { t } = useTranslation('ai')
  const fm = useFormatMessage()
  const linkName = useDataFigureStore((s) => s.link?.name ?? null)
  const tree = useMemo(() => buildTree(rows), [rows])
  /** 纯平铺（没有文件夹也没有工作簿）：文件行不留树形箭头的空占位，图标左沿与标题文字左沿对齐 */
  const flat = useMemo(() => tree.every((n) => n.kind === 'file' && !n.file.workbook), [tree])
  /** 用户点过的展开态；没点过的按默认规则 */
  const [toggled, setToggled] = useState<Record<string, boolean>>({})
  /** 用户展开 / 收起过的（只有它们的子项做错峰淡入：首屏默认展开的不演一遍） */
  const [animated, setAnimated] = useState<ReadonlySet<string>>(new Set())
  const nav = useRef<HTMLUListElement>(null)
  const wrap = useRef<HTMLDivElement>(null)
  /** 行元素登记（键 = `tableKey`，只在内存里）：多选浮层贴着最后点的那一行 */
  const rowEls = useRef(new Map<string, HTMLElement>())
  const regRow = (ref: TableRef) => (el: HTMLElement | null) => {
    const k = tableKey(ref)
    if (el) rowEls.current.set(k, el)
    else rowEls.current.delete(k)
  }
  /** 指针按下到抬起之间：这期间行拿到焦点是点击带来的，不算「键盘走到这一行」（Shift / ⌘ 点不能顺手把临时标签换成被点的那一行） */
  const pointing = useRef(false)
  const startPointing = () => {
    pointing.current = true
    // 抬起挂在窗口上听：按住拖到清单外面再松手，清单自己收不到，标记会一直留着、之后方向键走行不再换预览
    const off = new AbortController()
    const end = (e: Event) => {
      if (e.type === 'blur' && e.target !== window) return // 捕获阶段也会收到页内元素的失焦，只认整个窗口失焦
      off.abort()
      setTimeout(() => (pointing.current = false), 0) // 等这一下带来的 click / focus 先走完
    }
    for (const type of ['pointerup', 'pointercancel', 'blur']) window.addEventListener(type, end, { capture: true, signal: off.signal })
  }
  const rowElOf = useCallback((k: string) => rowEls.current.get(k), [])
  /**
   * 右键菜单关掉时焦点还回那一行：这不是「键盘走到这一行」，不换预览（否则「加入选择」之后标签页跳到被右键的那份）。
   * 焦点是菜单卸载后才还回来的，`relatedTarget` 常常已经是 null，所以关菜单时立一个一次性的标记：紧接着的那一次聚焦吃掉它。
   */
  const menuReturn = useRef(false)
  const fromRowMenu = (e: FocusEvent) => {
    if ((e.relatedTarget as Element | null)?.closest?.('[data-studio-row-menu]')) return true
    if (!menuReturn.current) return false
    menuReturn.current = false
    return true
  }
  const closeCtx = () => {
    menuReturn.current = true
    setTimeout(() => (menuReturn.current = false), 500) // 焦点没有回到行上（点到了别处）：标记不留到下一次
    setCtx(null)
  }
  /** 右键（或 ⇧F10 / ContextMenu 键）在哪一行、贴着哪一点开出菜单 */
  const [ctx, setCtx] = useState<{ row: DataRow; at: { x: number; y: number } } | null>(null)
  /** 文件夹行的右键菜单（只有「全部加入选择」一项，m5） */
  const [dirCtx, setDirCtx] = useState<{ node: Extract<Node, { kind: 'dir' }>; at: { x: number; y: number } } | null>(null)
  // 右栏正显示「已选 N 个文件」：浮动小清单不再重复那一组按钮（作图中 / 有失败时照旧由它报进度、给重试）
  const selectionPanel = useSelectionPanelShown()
  const openCtx = (e: MouseEvent, r: DataRow) => {
    e.preventDefault()
    setCtx({ row: r, at: { x: e.clientX, y: e.clientY } })
  }
  const openDirCtx = (e: MouseEvent, node: Extract<Node, { kind: 'dir' }>) => {
    e.preventDefault()
    setDirCtx({ node, at: { x: e.clientX, y: e.clientY } })
  }
  /** 键盘开菜单：贴着这一行的左下角 */
  const ctxKey = (e: KeyboardEvent<HTMLElement>, r: DataRow): boolean => {
    if (e.target !== e.currentTarget || !((e.key === 'F10' && e.shiftKey) || e.key === 'ContextMenu')) return false
    e.preventDefault()
    const b = e.currentTarget.getBoundingClientRect()
    setCtx({ row: r, at: { x: b.left + 24, y: b.bottom } })
    return true
  }

  const isOpen = (n: Node): boolean => {
    const key = n.kind === 'dir' ? `d:${n.key}` : `f:${n.key}`
    if (key in toggled) return toggled[key]!
    if (n.kind === 'dir') return n.depth === 0 || rows.length < AUTO_EXPAND_BELOW
    return false
  }
  const toggle = (key: string, now: boolean) => {
    setToggled((s) => ({ ...s, [key]: !now }))
    setAnimated((s) => new Set(s).add(key))
  }

  const statusOf = (r: DataRow): RowStatus => withOverview(r, overviews[r.ref.path])
  const meta = (s: RowStatus): { text: string; title: string } => {
    switch (s.kind) {
      case 'table':
        return { text: t('dataFigureV2.list.rows', { rows: s.rows }), title: t('dataFigureV2.list.fileMeta', { rows: s.rows, columns: s.columns }) }
      case 'unsure':
        return { text: t('dataFigureV2.list.unsure'), title: t('dataFigureV2.list.unsureTitle') }
      case 'blocks':
        return { text: t('dataFigureV2.list.blocks', { count: s.count }), title: t(s.file ? 'dataFigureV2.blocks.leadFile' : 'dataFigureV2.blocks.lead', { count: s.count }) }
      case 'select':
        return { text: t('dataFigureV2.list.select'), title: t('dataFigureV2.region.lead') }
      case 'unreadable':
        return { text: t('dataFigureV2.list.unreadable'), title: t('dataFigureV2.list.unreadable') }
      default:
        return { text: t('dataFigureV2.list.unread'), title: t('dataFigureV2.list.unread') }
    }
  }
  const iconOf = (s: RowStatus) => (s.kind === 'unreadable' ? FileExclamationPoint : s.kind === 'table' ? LayoutGrid : File)

  /** 此刻可见的可选行（展开着的文件夹 / 工作簿里、状态是 `table` / `unsure` 的），按画面顺序——Shift+点选一段按它 */
  const visibleTables = (): TableRef[] => {
    const out: TableRef[] = []
    const walk = (nodes: Node[]) => {
      for (const n of nodes) {
        if (n.kind === 'dir') {
          if (isOpen(n)) walk(n.children)
        } else if (n.file.workbook) {
          if (isOpen(n)) for (const sh of n.file.rows) if (canPick(statusOf(sh))) out.push(sh.ref)
        } else {
          const only = n.file.rows[0]
          if (only && canPick(statusOf(only))) out.push(only.ref)
        }
      }
    }
    walk(tree)
    return out
  }
  /** 能点开出图的行：认准的表，或「没认准」（点开能出备选图）；读不了 / 没读的不能选 */
  const canPick = (s: RowStatus) => s.kind === 'table' || s.kind === 'unsure'
  const isTable = (r: DataRow) => canPick(statusOf(r))
  const stateOf = (r: DataRow) => multi?.rowStates[tableKey(r.ref)]?.state
  /** 进行中这一批自己的行：不能点选（点它 = 开它的临时标签），也不是静默没反应 */
  const locked = (r: DataRow) => !!multi?.running && ['queued', 'running', 'done'].includes(stateOf(r) ?? '')
  /** 此刻这一行点一下是加选 / 取消：多选态、可选行、不是这一批自己的行、不是没画成的那几行（它们的出路是开临时标签） */
  const pickable = (r: DataRow) => !!multi?.pickMode && !locked(r) && isTable(r) && stateOf(r) !== 'failed'
  /** 普通激活（单击 / Enter / 空格）：多选态下可选的表行 = 加选 / 取消、不开临时标签；其余照旧（再点已选中的行 = 确认） */
  const activate = (r: DataRow, on: boolean, keep = false) => {
    if (pickable(r)) multi!.onToggle(r.ref)
    else if (!(on && onConfirm?.(r.ref))) (keep ? onSelect(r.ref, true) : onSelect(r.ref))
  }
  /**
   * 加选一份（⌘ / Ctrl 点、⌘ / Ctrl + 空格、右键「加入选择」同一条规矩）：还没有多选、又开着另一份可选的数据时，
   * 把开着的那份一起带上——「开着 a、再点 b」就是「这两份一起」（维护者 2026-12-14）。已在选择里的行照旧是移出。
   */
  const pickWithOpen = (r: DataRow) => {
    if (!multi) return
    if (!multi.selected.has(tableKey(r.ref)) && multi.selected.size === 0 && selected && !sameTable(selected, r.ref)) {
      const open = rows.flatMap((f) => f.rows).find((x) => sameTable(x.ref, selected))
      if (open && isTable(open) && !locked(open)) multi.onToggle(open.ref)
    }
    multi.onToggle(r.ref)
  }
  /** 点一行：⌘ / Ctrl / Shift 是多选（不可选的行没有反应；整批进行中也没有），其余是原来的单击；
   * 点的时候不让浏览器顺手选中文字（Shift + 点会拉出一片蓝底） */
  const clickRow = (e: MouseEvent, r: DataRow) => {
    if (multi && (e.metaKey || e.ctrlKey || e.shiftKey)) {
      if (e.shiftKey) window.getSelection()?.removeAllRanges()
      // 点在不能选的行（读不了 / 没读）上：当普通单击，由单份流程说清它为什么画不了；不悄悄没反应
      if (!isTable(r) || locked(r)) return activate(r, false, true)
      if (e.shiftKey && !(e.metaKey || e.ctrlKey)) multi.onRange(r.ref, visibleTables())
      else pickWithOpen(r)
      return
    }
    activate(r, false)
  }
  /** 这一行此刻是「已选的卡片」：在选择里，且不是已画 / 没画成的（它们回到普通行） */
  const isCard = (r: DataRow) => {
    const st = stateOf(r)
    return !!multi?.selected.has(tableKey(r.ref)) && st !== 'done' && st !== 'failed'
  }
  /** 行尾：这一份的出图进度 > 已选的对勾 > 灰字（行数 / 没认准 / 读不了） */
  const metaCell = (r: DataRow, text: string, on: boolean) => {
    const rs = multi?.rowStates[tableKey(r.ref)]
    const cls = cn(rowMetaClass(on), 'shrink-0 pr-1')
    if (rs?.state === 'queued')
      return (
        <span className={cls} data-studio-row-state="queued">
          {t('dataFigureV2.batch.queued')}
        </span>
      )
    if (rs?.state === 'running')
      return (
        <span className={cn(cls, 'flex items-center justify-end')} data-studio-row-state="running">
          <Spinner size={ICON_SIZE.xs} className="shrink-0" />
        </span>
      )
    if (rs?.state === 'done')
      return (
        <span className={cls} data-studio-row-state="done">
          {t('dataFigureV2.batch.done')}
        </span>
      )
    if (rs?.state === 'failed')
      return (
        <span
          className="flex shrink-0 items-center gap-1 pr-1 text-xs font-normal text-ink-2"
          data-studio-row-state="failed"
          title={rs.reason ? fm(rs.reason) : undefined}
        >
          <OctagonAlert size={ICON_SIZE.sm} aria-hidden />
          {t('dataFigureV2.batch.failed')}
        </span>
      )
    if (isCard(r))
      return (
        <span className={cn(cls, 'flex items-center text-ink-2')} data-studio-row-state="picked">
          <Check size={ICON_SIZE.xs} aria-hidden />
        </span>
      )
    return <span className={cls}>{text}</span>
  }

  /** 键盘：从 DOM 取当前可见行（收起中的子树 inert 不算）的层级与展开态，交给 `treeKeyAction`（图层树 / 元素树同一份） */
  const onKeyDown = (e: KeyboardEvent<HTMLElement>, activate: (keep?: boolean) => void, toggleSelf?: (open: boolean) => void, pick?: () => void) => {
    if (e.target !== e.currentTarget) return
    // ⌘ / Ctrl + 空格：把这一行加进 / 移出多选（只有表行传了 `pick`）
    if (e.key === ' ' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault()
      // 不能选的行（读不了 / 没读）：当普通激活，单份流程说清原因
      if (pick) pick()
      else activate(true)
      return
    }
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      activate()
      return
    }
    if (!isTreeNavKey(e.key)) return
    const els = [...(nav.current?.querySelectorAll<HTMLElement>('[data-studio-nav]') ?? [])].filter((el) => !el.closest('[inert]'))
    const model = els.map((el) => ({
      level: Number(el.dataset.studioLevel),
      expanded: el.dataset.studioExpanded === undefined ? undefined : el.dataset.studioExpanded === 'true',
    }))
    const action = treeKeyAction(e.key, model, els.indexOf(e.currentTarget))
    if (!action) return
    e.preventDefault()
    if (action.type === 'focus') els[action.index]?.focus()
    else toggleSelf?.(action.type === 'collapse' ? true : false)
  }

  const rowShell = (selectedRow: boolean, card = false) =>
    cn(
      listRowClass({ size: 'sm', selected: selectedRow }),
      'mx-2 gap-1 pr-0.5',
      // 已选 = 白底浮起的卡片（与素材抽屉里的激活项同一种语言）：surface 底 + 细描边，字重 medium；相邻两行之间仍是原来的行间距
      card && 'bg-surface font-medium inset-ring inset-ring-border hover:bg-surface',
    )

  /** 子项错峰：前 STAGGER_MAX 个按序延后，之后一起；只在用户刚展开 / 收起的那一枝上 */
  const stagger = (parentKey: string, i: number) =>
    animated.has(parentKey)
      ? { className: 'animate-rise-in', style: { animationDelay: `calc(var(--duration-exit) * ${Math.min(i, STAGGER_MAX)})`, animationFillMode: 'backwards' } as const }
      : { className: undefined, style: undefined }

  let firstTabbable = true
  const tabIndexFor = (isSel: boolean) => {
    // 漫游 tabindex：选中的行是停靠点，没有选中的就是第一行
    if (selected ? isSel : firstTabbable) {
      firstTabbable = false
      return 0
    }
    return -1
  }

  /**
   * 数据行的右键菜单：打开 / 加入选择 / 移出选择（与 ⌘ 点同一套多选）。
   * 「加入选择」在还没有多选、又开着另一份可选的数据时，把开着的那份一起带上——右键第二份就是「这两份一起」，
   * 与 DataBatchMenu 的「已选 N 个」直接接上。不能选的行（读不了 / 没读 / 这一批自己的行）两项都置灰。
   */
  const rowMenu = (r: DataRow, at: { x: number; y: number }) => {
    const inSel = !!multi?.selected.has(tableKey(r.ref))
    const canAdd = !!multi && isTable(r) && !locked(r) && !inSel
    const add = () => pickWithOpen(r)
    return (
      <PointMenu open onOpenChange={(o) => !o && closeCtx()} at={at} ariaLabel={t('dataFigureV2.list.menu.label')} width={144} data-studio-row-menu>
        <MenuItem data-studio-row-menu-open onSelect={() => onSelect(r.ref, true)}>
          {t('dataFigureV2.list.menu.open')}
        </MenuItem>
        {multi && (
          <>
            <MenuItem data-studio-row-menu-add disabled={!canAdd} onSelect={add}>
              {t('dataFigureV2.list.menu.add')}
            </MenuItem>
            <MenuItem data-studio-row-menu-remove disabled={!inSel || locked(r)} onSelect={() => multi.onToggle(r.ref)}>
              {t('dataFigureV2.list.menu.remove')}
            </MenuItem>
          </>
        )}
      </PointMenu>
    )
  }

  /** 一个文件夹（含子文件夹，不论展开与否）里还能加进选择的行：能出图（`canPick`，与点选同一条）、不是这一批自己的行、还没在选择里 */
  const addableIn = (n: Node): DataRow[] => {
    if (n.kind === 'dir') return n.children.flatMap(addableIn)
    return n.file.rows.filter((r) => isTable(r) && !locked(r) && !multi?.selected.has(tableKey(r.ref)))
  }
  /** 全部加入选择：与逐行「加入选择」同一套多选；选择还是空的、又开着文件夹外一份可选的数据时，开着的那份一起带上 */
  const addAllIn = (node: Extract<Node, { kind: 'dir' }>) => {
    if (!multi) return
    const rowsToAdd = addableIn(node)
    if (!rowsToAdd.length) return
    if (multi.selected.size === 0 && selected && !rowsToAdd.some((r) => sameTable(r.ref, selected))) {
      const open = rows.flatMap((f) => f.rows).find((x) => sameTable(x.ref, selected))
      if (open && isTable(open) && !locked(open)) multi.onToggle(open.ref)
    }
    for (const r of rowsToAdd) multi.onToggle(r.ref)
  }
  const dirMenu = (node: Extract<Node, { kind: 'dir' }>, at: { x: number; y: number }) => (
    <PointMenu open onOpenChange={(o) => !o && setDirCtx(null)} at={at} ariaLabel={t('dataFigureV2.list.menu.label')} width={144} data-studio-dir-menu>
      <MenuItem data-studio-dir-menu-add-all disabled={addableIn(node).length === 0} onSelect={() => addAllIn(node)}>
        {t('dataFigureV2.list.menu.addAll')}
      </MenuItem>
    </PointMenu>
  )

  const renderNode = (n: Node, parentKey: string, i: number): React.ReactNode => {
    const st = stagger(parentKey, i)
    if (n.kind === 'dir') {
      const open = isOpen(n)
      const key = `d:${n.key}`
      // 关联的外部数据文件夹在清单里是虚拟的 `@data` 目录：界面写它真实的文件夹名
      const label = n.key === DATA_LINK_MOUNT && linkName ? linkName : n.name
      return (
        <Fragment key={key}>
            <li
              role="treeitem"
              aria-expanded={open}
              aria-level={n.depth + 1}
              tabIndex={tabIndexFor(false)}
              data-studio-folder
              data-studio-nav
              data-studio-level={n.depth}
              data-studio-expanded={open}
              title={label}
              onClick={() => toggle(key, open)}
              onContextMenu={multi ? (e) => openDirCtx(e, n) : undefined}
              onKeyDown={(e) => onKeyDown(e, () => toggle(key, open), (o) => toggle(key, o))}
              className={cn(rowShell(false), st.className)}
              style={{ paddingLeft: 8 + n.depth * 12, ...st.style }}
            >
              <TreeChevron expanded={open} />
              <TreeIcon icon={Folder} />
              <MiddleEllipsis text={label} title={false} className="flex-1 text-ink" />
              <span data-tree-count className={cn(rowMetaClass(), 'ml-auto shrink-0 pr-1')}>{n.count}</span>
            </li>
          <TreeBranch open={open}>
            {n.children.map((c, ci) => renderNode(c, key, ci))}
          </TreeBranch>
        </Fragment>
      )
    }
    const f = n.file
    const key = `f:${n.key}`
    if (f.workbook) {
      const open = isOpen(n)
      const pad = { paddingLeft: 8 + n.depth * 12 }
      return (
        <Fragment key={key}>
            <li
              role="treeitem"
              aria-expanded={f.rows.length > 0 ? open : undefined}
              aria-level={n.depth + 1}
              tabIndex={tabIndexFor(false)}
              data-studio-file
              data-studio-nav
              data-studio-level={n.depth}
              data-studio-expanded={f.rows.length > 0 ? open : undefined}
              data-kind="workbook"
              title={baseName(f.path)}
              onClick={() => (f.rows.length > 0 ? toggle(key, open) : onSelect({ path: f.path, sheet: null }))}
              onKeyDown={(e) =>
                onKeyDown(e, () => (f.rows.length > 0 ? toggle(key, open) : onSelect({ path: f.path, sheet: null })), (o) => f.rows.length > 0 && toggle(key, o))
              }
              className={cn(rowShell(false), st.className)}
              style={{ ...pad, ...st.style }}
            >
              <TreeChevron expanded={f.rows.length > 0 ? open : undefined} />
              <TreeIcon icon={Layers2} />
              <MiddleEllipsis text={baseName(f.path)} tail={8} className="min-w-0 flex-1" />
              <span className={cn(rowMetaClass(), 'shrink-0 pr-1')}>{f.unread ? t('dataFigureV2.list.unread') : t('dataFigureV2.list.sheets', { count: f.rows.length })}</span>
            </li>
          {f.rows.length > 0 && (
            <TreeBranch open={open}>
              {f.rows.map((sh, si) => {
                const s = statusOf(sh)
                const on = sameTable(selected, sh.ref)
                const m = meta(s)
                const sst = stagger(key, si)
                return (
                  <li
                    key={sh.ref.sheet}
                    ref={regRow(sh.ref)}
                    role="treeitem"
                    aria-level={n.depth + 2}
                    aria-selected={on || isCard(sh)}
                    tabIndex={tabIndexFor(on)}
                    data-studio-sheet
                    data-sheet={sh.ref.sheet}
                    data-studio-nav
                    data-studio-level={n.depth + 1}
                    data-kind={s.kind}
                    title={`${sh.ref.sheet} · ${m.title}`}
                    onClick={(e) => clickRow(e, sh)}
                    onFocus={(e) => e.target === e.currentTarget && !pointing.current && !fromRowMenu(e) && onFocusRow?.(sh.ref)}
                    onContextMenu={(e) => openCtx(e, sh)}
                    onKeyDown={(e) => ctxKey(e, sh) || onKeyDown(e, (k) => activate(sh, on, k), undefined, multi && canPick(s) && !locked(sh) ? () => pickWithOpen(sh) : undefined)}
                    className={cn(rowShell(on, isCard(sh)), sst.className)}
                    style={{ paddingLeft: 8 + (n.depth + 1) * 12, ...sst.style }}
                  >
                    <TreeChevron />
                    <TreeIcon icon={LayoutGrid} />
                    <span className="min-w-0 flex-1 truncate">{sh.ref.sheet}</span>
                    {metaCell(sh, m.text, on)}
                  </li>
                )
              })}
            </TreeBranch>
          )}
        </Fragment>
      )
    }
    const only = f.rows[0]!
    const s = statusOf(only)
    const on = sameTable(selected, only.ref)
    const m = meta(s)
    return (
      <li
        key={key}
        ref={regRow(only.ref)}
        role="treeitem"
        aria-level={n.depth + 1}
        aria-selected={on || isCard(only)}
        tabIndex={tabIndexFor(on)}
        data-studio-file
        data-studio-nav
        data-studio-level={n.depth}
        data-kind={s.kind}
        title={`${baseName(f.path)} · ${m.title}`}
        onClick={(e) => clickRow(e, only)}
        onFocus={(e) => e.target === e.currentTarget && !pointing.current && !fromRowMenu(e) && onFocusRow?.(only.ref)}
        onContextMenu={(e) => openCtx(e, only)}
        onKeyDown={(e) => ctxKey(e, only) || onKeyDown(e, (k) => activate(only, on, k), undefined, multi && canPick(s) && !locked(only) ? () => pickWithOpen(only) : undefined)}
        className={cn(rowShell(on, isCard(only)), st.className)}
        style={{ paddingLeft: flat ? 4 : 8 + n.depth * 12, ...st.style }}
      >
        {!flat && <TreeChevron />}
        <TreeIcon icon={iconOf(s)} />
        <MiddleEllipsis text={baseName(f.path)} tail={8} className={cn('min-w-0 flex-1', s.kind === 'unreadable' && 'text-ink-3')} />
        {metaCell(only, m.text, on)}
      </li>
    )
  }

  // 底部淡出：清单靠底的那一带用 mask 渐变隐去（浅 / 深色都只看 alpha），图标 / 胶囊所在的那一带完全隐去；
  // 内边距 = 淡出带高度，滚到底最后一行整行在淡出带上方；方向键聚焦的行也不落进淡出带（scroll-padding）
  const fade = floatInset ? FADE[floatInset] : FADE_NONE
  const listStyle = {
    paddingBottom: fade.pad,
    scrollPaddingBottom: fade.pad,
    '--fade-solid': `${fade.solid}px`,
    '--fade-end': `${fade.solid + fade.ramp}px`,
  } as CSSProperties

  return (
    <div ref={wrap} className="relative flex min-h-0 flex-1 flex-col">
    <ul
      ref={nav}
      role="tree"
      aria-multiselectable={multi ? true : undefined}
      aria-label={t('dataFigureV2.list.heading')}
      style={listStyle}
      onPointerDownCapture={startPointing}
      onKeyDown={(e) => {
        // Tab：有多选浮层时，从清单走到浮层里的第一项（浮层在抽屉外侧、挂在 body 上，不在清单之后的自然 Tab 顺序里）
        if (e.key === 'Tab' && !e.shiftKey && (e.target as HTMLElement).hasAttribute('data-studio-nav')) {
          const first = document.querySelector<HTMLButtonElement>('[data-studio-batch-menu] button:not(:disabled)')
          if (first) {
            e.preventDefault()
            first.focus()
            return
          }
        }
        // Esc 清掉多选
        // （有多选时这一下 Esc 归它：别再冒到临时标签的「Esc 关标签」）
        if (multi && e.key === 'Escape' && !e.defaultPrevented && (multi.selected.size > 0 || multi.pickMode)) {
          e.preventDefault()
          multi.onClear()
        }
      }}
      className={cn(
        'flex min-h-0 flex-1 select-none flex-col gap-0.5 overflow-y-auto',
        // 淡出：只看 alpha（#000 = 不透明），浅色 / 深色都成立；`--fade-end` 之上不透明、`--fade-solid` 之下完全透明
        floatInset && '[mask-image:linear-gradient(to_bottom,#000_calc(100%-var(--fade-end)),transparent_calc(100%-var(--fade-solid)))]',
      )}
    >
      {tree.map((n, i) => renderNode(n, '', i))}
    </ul>
    {multi && <DataBatchMenu wrapRef={wrap} scrollRef={nav} rowEl={rowElOf} bottomInset={fade.solid > 0 ? fade.solid + 4 : 0} hidden={!!ctx || selectionPanel} />}
    {ctx && rowMenu(ctx.row, ctx.at)}
    {dirCtx && dirMenu(dirCtx.node, dirCtx.at)}
    </div>
  )
}
