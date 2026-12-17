import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import {
  ArrowUpRight,
  Braces,
  ChevronDown,
  ChevronUp,
  Circle,
  ClipMask,
  Diamond,
  Eye,
  EyeOff,
  Hexagon,
  Image,
  Layers,
  Lock,
  LockOpen,
  Pencil,
  Shapes,
  Slash,
  PathText,
  Spline,
  Square,
  Star,
  Arc,
  Triangle,
  Type,
} from '@/components/ui/icons'
import { FIELD_BOX, FIELD_FOCUS } from '@/components/ui/fieldBox'
import { ICON_SIZE } from '@/components/ui/Icon'
import { EditableFigureIcon } from '@/components/ui/semanticIcons'
import { ALT, cn, combo, isMac } from '@/lib/utils'
import { dropLineClass, listRowClass } from '@/components/ui/listRow'
import { isTreeNavKey, treeKeyAction } from '@/components/ui/treeKeys'
import { findVisibleRow, TreeBranch } from '@/components/ui/TreeBranch'
import { TreeChevron, TreeIcon, treeIndent } from '@/components/ui/TreeRow'
import { useBoldTrackingLock } from '@/components/ui/useBoldWidthLock'
import { useRenameFocusReturn } from '@/components/ui/useRenameFocusReturn'
import { useFlip } from '@/lib/motion'
import { renameGroup, renameObject, reorderObject, toggleHidden, toggleLocked } from '@/store/actions'
import { useDocumentStore } from '@/store/documentStore'
import { useSelectionStore } from '@/store/selectionStore'
import { isKnownObject, objectLabel, type CanvasObject, type LayoutGroup } from '@/types/document'
import { GROUP_NAME_MAX_CHARS, groupPathOf, layerTree, type LayerNode } from '@/lib/groupTree'
import { layoutKindLabel } from '@/store/actions'
import { glyphKeyOf, LayerGlyph } from './LayerGlyph'
import { Badge } from '../ui/Badge'
import { EmptyState } from '../ui/EmptyState'
import { MenuItem, MenuSeparator } from '../ui/Menu'
import { RowMenu } from '../ui/RowMenu'
import { useRowMenu } from '../ui/useRowMenu'

const ICONS = {
  panel: Image,
  text: Type,
  arrow: ArrowUpRight,
  rect: Square,
  ellipse: Circle,
  line: Slash,
  triangle: Triangle,
  diamond: Diamond,
  polygon: Hexagon,
  brace: Braces,
  star: Star,
  arc: Arc,
  path: Spline,
  pathText: PathText,
} as const

function iconFor(o: CanvasObject) {
  // 不认识的类型 / 形状（更新的构建写进来的）落到通用图标：`ICONS[x]` 为 undefined 时 `<Icon/>` 会让整棵图层树崩掉
  const icon = o.type === 'shape' ? ICONS[o.shape] : ICONS[o.type as keyof typeof ICONS]
  return icon ?? Shapes
}

/** 本组文案在 workspace:layerTree.* 下；布局徽标与 actions 的布局名同源 */
const lt = (key: string, values?: Record<string, unknown>) =>
  translate(`layerTree.${key}`, { ns: 'workspace', ...(values ?? {}) })

/** 显示行：普通对象 / 组标题（组成员挂在标题下，可折叠；嵌套组逐层缩进，ADR 0191） */
type TreeRow =
  | { kind: 'object'; obj: CanvasObject; depth: number; pos: number; size: number; mask: boolean }
  | { kind: 'group'; gid: string; members: CanvasObject[]; depth: number; pos: number; size: number; clip: boolean; name: string }

/** 组节点下的全部对象（任意深度，上 → 下） */
function membersOf(n: LayerNode): CanvasObject[] {
  return n.kind === 'object' ? [n.obj] : n.children.flatMap(membersOf)
}

/**
 * `embedded`（2026-10 审计 A3）：坐在「大纲」里、挂在当前画布那一行下面——不自己滚动（外层滚），
 * 行整体缩进 `baseDepth` 层；
 * 缺省是独立一棵树（`data-tree="layers"` 与键位、拖放全部不变）。
 */
export function LayerTree({
  embedded = false,
  baseDepth = 0,
  onEdge,
}: {
  embedded?: boolean
  baseDepth?: number
  /** 嵌入时树到边界的键：首行 ↑ / 末行 ↓ / 根层行 ← 交给外层（大纲回画布行、去下一张画布） */
  onEdge?: (edge: 'up' | 'down' | 'parent') => void
} = {}) {
  useTranslation('workspace')
  const objects = useDocumentStore((s) => s.doc.objects)
  const layoutGroups = useDocumentStore((s) => s.doc.layoutGroups)
  const selectedIds = useSelectionStore((s) => s.ids)
  const [dropHint, setDropHint] = useState<{ id: string; pos: 'above' | 'below' } | null>(null)
  const [collapsed, setCollapsed] = useState<Record<string, boolean>>({})
  const listRef = useRef<HTMLUListElement>(null)
  // 重排是 drop 那一刻整列换位的（拖动中只有一条落点提示线）；折叠/展开组
  // 也会让下面所有行整体位移。不给动效的话行「啪」地跳，看不出是哪一行动了
  // 展开 / 折叠一个组时，组成员的 grid 高度过渡（`TreeBranch`）已经在负责下面行的位移，FLIP 这一次不播
  // （否则位移叠成两倍，还会先往上跳）；FLIP 只留给重排（拖放、层级调整）
  const collapsedKey = Object.keys(collapsed)
    .filter((k) => collapsed[k])
    .sort()
    .join(',')
  const { rebase } = useFlip(listRef, 'data-layer', collapsedKey)

  // 画布 / 其他面板上改选的图层可能在长列表的视口之外：一律滚到恰好看得见（与图内元素树同一写法；
  // 不平滑，所以 reduced-motion 下也是即时的）——哪怕树此刻还持有焦点。只有**用户在树里**用键盘 / 点击
  // 造成的选择变化不额外滚：键盘移动的 focus() 自己会带进视野，再滚一次会和它抢。来源靠树上的捕获
  // 阶段记一笔（按键 / 按下发生在选择变化之前，同一轮事件处理里就会被 effect 消费）
  const treeDriven = useRef(false)
  const markTreeDriven = () => {
    treeDriven.current = true
    setTimeout(() => (treeDriven.current = false), 0)
  }
  const primaryId = selectedIds.at(-1)
  useEffect(() => {
    const list = listRef.current
    if (treeDriven.current) {
      treeDriven.current = false
      return
    }
    if (!primaryId || !list) return
    // 收起中的组成员还保活着（退场动画，整棵 inert）：那不算「可见」（`findVisibleRow`，与元素树同一出口）
    const at = (key: string) => findVisibleRow(list, 'data-layer', key)
    // 选中项藏在折叠的组里（行没渲染）：滚到它最近的可见祖先——组标题行
    // 嵌套组：从最内层往外找第一个看得见的组标题
    const self = objects.find((o) => o.id === primaryId)
    const chain = self ? groupPathOf(self) : []
    let target = at(primaryId)
    for (let k = chain.length - 1; !target && k >= 0; k--) target = at(`g:${chain[k]}`)
    target?.scrollIntoView({ block: 'nearest' })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [primaryId, collapsed])

  // 顶层在最上面，与画布的视觉层级一致
  const zOrder = [...objects].reverse()

  // 轻量占位：起步的那个主要行动（「添加图」）只在画布中央出现一次（审计 T03），
  // 侧栏不再各配一颗按钮
  if (!zOrder.length) {
    // 画布空时工作台的起步动作只有画布中央的「添加图」：抽屉空态是纯占位，不配按钮 / 链接（审计 T03）。
    // 形态与其余抽屉的整屏空态同一种：线稿 + 标题（2026-12-17 用户：一行小灰字像草稿）
    const empty = <EmptyState art="canvas" title={lt('emptyTitle')} data-layer-empty />
    return embedded ? <li role="none">{empty}</li> : empty
  }

  // 成组的对象折进组标题下（在最上层成员的位置出现一次），嵌套组逐层挂（`lib/groupTree.layerTree`）。树的语义
  // （2026-10-07 设计审计 §10.3：listbox → tree）：每行报自己在同层里的位置与个数；收起的组下面的行不在 rows 里
  const tree = layerTree(objects)
  const rows: TreeRow[] = []
  const walk = (nodes: LayerNode[], depth: number) => {
    nodes.forEach((n, i) => {
      if (n.kind === 'object') {
        rows.push({ kind: 'object', obj: n.obj, depth, pos: i + 1, size: nodes.length, mask: n.obj.id === parentMask })
        return
      }
      rows.push({ kind: 'group', gid: n.gid, members: membersOf(n), depth, pos: i + 1, size: nodes.length, clip: !!n.mask, name: n.name })
      if (collapsed[n.gid]) return
      const outer = parentMask
      parentMask = n.mask?.id ?? null
      walk(n.children, depth + 1)
      parentMask = outer
    })
  }
  let parentMask: string | null = null
  walk(tree, 0)

  // 「上移 / 下移一层」的可换位落点：可见的对象行之间。⋯ 菜单与 Alt+方向键
  // 共用这一份顺序，两处不各数一遍
  const flatIds = rows
    .filter((r): r is Extract<TreeRow, { kind: 'object' }> => r.kind === 'object')
    .map((r) => r.obj.id)

  // 键盘漫游走可见行（对象行 + 组标题行共用 data-layer 定位）
  const keyOf = (r: TreeRow) => (r.kind === 'object' ? r.obj.id : `g:${r.gid}`)
  const focusRow = (key: string) =>
    listRef.current?.querySelector<HTMLElement>(`[data-layer="${CSS.escape(key)}"]`)?.focus()

  // 树键位（`ui/treeKeys`，与元素树同一份）：true = 这个键归树管、行该 preventDefault
  const navKey = (from: string, key: string) => {
    const action = treeKeyAction(
      key,
      rows.map((r) => (r.kind === 'group' ? { level: r.depth, expanded: !collapsed[r.gid] } : { level: r.depth })),
      rows.findIndex((r) => keyOf(r) === from),
    )
    if (!action) {
      if (key === 'ArrowLeft' && onEdge) {
        onEdge('parent')
        return true
      }
      return false
    }
    if (onEdge && action.type === 'focus') {
      const at = rows.findIndex((r) => keyOf(r) === from)
      if (key === 'ArrowUp' && at === 0) {
        onEdge('up')
        return true
      }
      if (key === 'ArrowDown' && at === rows.length - 1) {
        onEdge('down')
        return true
      }
    }
    if (action.type === 'focus') focusRow(keyOf(rows[action.index]))
    else if (from.startsWith('g:')) {
      const gid = from.slice(2)
      setCollapsed((s) => ({ ...s, [gid]: action.type === 'collapse' }))
    }
    return true
  }

  // Alt+方向键调整 z 序；行的 DOM 会重建，等提交后把焦点接回来
  const reorder = (id: string, delta: -1 | 1) => {
    const i = flatIds.indexOf(id)
    const target = i < 0 ? undefined : flatIds[i + delta]
    if (!target) return
    reorderObject(id, target, delta < 0 ? 'above' : 'below')
    // 等 React 提交后接回焦点；不用 rAF——后台/隐藏标签页里 rAF 可能永不触发
    setTimeout(() => focusRow(id), 0)
  }

  // 让 Tab 落点稳定：优先当前选中（基准）行，否则第一行
  const focusKey =
    rows.find((r) => r.kind === 'object' && r.obj.id === selectedIds.at(-1)) != null
      ? selectedIds.at(-1)!
      : keyOf(rows[0])

  const renderRow = (r: TreeRow) => {
        if (r.kind === 'group') {
          return (
            <GroupRow
              key={`g:${r.gid}`}
              gid={r.gid}
              members={r.members}
              clip={r.clip}
              name={r.name}
              depth={r.depth}
              layout={layoutGroups?.find((g) => g.id === r.gid)}
              collapsed={!!collapsed[r.gid]}
              pos={r.pos}
              size={r.size}
              tabbable={focusKey === `g:${r.gid}`}
              baseDepth={baseDepth}
              allSelected={r.members.every((m) => selectedIds.includes(m.id))}
              onToggle={() => setCollapsed((s) => ({ ...s, [r.gid]: !s[r.gid] }))}
              onNavKey={(k) => navKey(`g:${r.gid}`, k)}
            />
          )
        }
        const o = r.obj
        const selected = selectedIds.includes(o.id)
        const hint = dropHint?.id === o.id ? dropHint.pos : null
        const zi = flatIds.indexOf(o.id)
        return (
          <LayerRow
            key={o.id}
            obj={o}
            mask={r.mask}
            depth={r.depth + baseDepth}
            pos={r.pos}
            size={r.size}
            selected={selected}
            primary={selectedIds.at(-1) === o.id && selectedIds.length > 1}
            tabbable={focusKey === o.id}
            dropHint={hint}
            canMoveUp={zi > 0}
            canMoveDown={zi >= 0 && zi < flatIds.length - 1}
            onDropHint={setDropHint}
            onNavKey={(k) => navKey(o.id, k)}
            onReorder={(d) => reorder(o.id, d)}
          />
        )
      }

  // 组成员收进 `TreeBranch`（折叠 / 展开的高度过渡）；行本身与键位仍按扁平序列。嵌套组的分支套在父分支里
  const renderTree = (): ReactNode[] => {
    let i = 0
    const level = (depth: number): ReactNode[] => {
      const out: ReactNode[] = []
      while (i < rows.length && rows[i].depth >= depth) {
        const r = rows[i++]
        out.push(renderRow(r))
        if (r.kind !== 'group') continue
        const kids = level(depth + 1)
        out.push(
          <TreeBranch key={`branch:${r.gid}`} open={!collapsed[r.gid]} onSettled={rebase}>
            {kids}
          </TreeBranch>,
        )
      }
      return out
    }
    return level(0)
  }

  const list = (
    <ul
      ref={listRef}
      role={embedded ? 'group' : 'tree'}
      data-tree="layers"
      onKeyDownCapture={markTreeDriven}
      onPointerDownCapture={markTreeDriven}
      aria-label={lt('listLabel')}
      aria-multiselectable={embedded ? undefined : true}
      className={embedded ? undefined : 'min-h-0 flex-1 scroll-py-1 overflow-y-auto py-1'}
      onDragLeave={() => setDropHint(null)}
      onDrop={() => setDropHint(null)}
    >
      {renderTree()}
    </ul>
  )
  return embedded ? <li role="none">{list}</li> : list
}

/** 组标题行：点击选中整组；箭头折叠 / 展开；显示布局约束徽标 */
function GroupRow({
  gid,
  members,
  clip,
  name,
  depth,
  layout,
  collapsed,
  pos,
  size,
  tabbable,
  baseDepth,
  allSelected,
  onToggle,
  onNavKey,
}: {
  gid: string
  members: CanvasObject[]
  /** 剪切组（ADR 0191）：标题换成「剪切组」 */
  clip: boolean
  /** 组名（`groupNameOf` 的读法）；空 = 没名字，标题照旧写「组 · N 个对象」 */
  name: string
  /** 嵌套层级（顶层 = 0） */
  depth: number
  layout?: LayoutGroup
  collapsed: boolean
  pos: number
  size: number
  tabbable: boolean
  baseDepth: number
  allSelected: boolean
  onToggle: () => void
  /** 树键位：true = 已处理 */
  onNavKey: (key: string) => boolean
}) {
  useTranslation('workspace')
  // 组里混着更新的构建写进来的对象时只选认识的：选进去就能被 Delete / 拖动改掉，文档里原样保留的承诺就破了
  const selectAllMembers = () =>
    useSelectionStore.getState().set(members.filter(isKnownObject).map((m) => m.id))
  const countLabel = lt(clip ? 'clipGroupLabel' : 'groupLabel', { count: members.length })
  // 有名字时标题写名字，个数挪进悬停提示；没名字照旧
  const label = name || countLabel
  const labelRef = useBoldTrackingLock<HTMLSpanElement>(allSelected, label)
  // 双击标题 / F2 改名：与对象行同一副行内框；Enter / Esc 收起时把焦点接回行上
  const [editing, setEditing] = useState(false)
  const rowRef = useRef<HTMLLIElement>(null)
  const markKeyFinish = useRenameFocusReturn(editing, rowRef)
  return (
    <li
      ref={rowRef}
      role="treeitem"
      aria-selected={allSelected}
      aria-expanded={!collapsed}
      aria-level={1 + depth + baseDepth}
      aria-posinset={pos}
      aria-setsize={size}
      aria-label={
        layout
          ? lt('groupAriaWithLayout', {
              count: members.length,
              layout: layoutKindLabel(layout.kind),
            })
          : name
            ? lt('groupNamedAria', { name, count: members.length })
            : clip
              ? label
              : lt('groupAria', { count: members.length })
      }
      tabIndex={tabbable ? 0 : -1}
      data-layer={`g:${gid}`}
      onPointerDown={(e) => {
        if (e.button === 0) selectAllMembers()
      }}
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget) return
        if (isTreeNavKey(e.key)) {
          if (onNavKey(e.key)) {
            e.preventDefault()
            e.stopPropagation()
          }
        } else if (e.key === 'Enter') {
          e.preventDefault()
          e.stopPropagation()
          selectAllMembers()
        } else if (e.key === 'F2') {
          e.preventDefault()
          e.stopPropagation()
          setEditing(true)
        }
      }}
      style={treeIndent(depth + baseDepth)}
      className={cn(listRowClass({ tree: true, group: true, selected: allSelected }), 'pr-2')}
    >
      <TreeChevron
        expanded={!collapsed}
        onToggle={onToggle}
        label={lt(collapsed ? 'expandGroup' : 'collapseGroup')}
      />
      <TreeIcon icon={clip ? ClipMask : Layers} />
      {editing ? (
        <input
          autoFocus
          defaultValue={name}
          maxLength={GROUP_NAME_MAX_CHARS}
          placeholder={countLabel}
          aria-label={lt('rename')}
          onPointerDown={(e) => e.stopPropagation()}
          onFocus={(e) => e.currentTarget.select()}
          onBlur={(e) => {
            renameGroup(gid, e.target.value)
            setEditing(false)
          }}
          onKeyDown={(e) => {
            e.stopPropagation()
            if (e.key === 'Enter') {
              markKeyFinish()
              ;(e.target as HTMLInputElement).blur()
            }
            if (e.key === 'Escape') {
              markKeyFinish()
              setEditing(false)
            }
          }}
          // -ml-[7px] = 框的左内边距 6px + 边线 1px：编辑态文字与静态标题起笔对齐，进入改名时不横移
          className={cn('-ml-[7px] h-7 min-w-0 flex-1 px-1.5 outline-none placeholder:text-ink-3', FIELD_BOX, FIELD_FOCUS)}
        />
      ) : (
        <span
          ref={labelRef}
          data-tree-label
          title={name ? countLabel : undefined}
          onDoubleClick={() => setEditing(true)}
          className="min-w-0 flex-1 truncate"
        >
          {label}
        </span>
      )}
      {layout && <Badge>{layoutKindLabel(layout.kind)}</Badge>}
    </li>
  )
}

interface RowProps {
  obj: CanvasObject
  /** 这一行是剪切路径（ADR 0191）：不画、只裁；「已隐藏」与菜单里的隐藏 / 显示指的是暂时不裁（`clipOff`），不是 hidden */
  mask?: boolean
  depth?: number
  pos: number
  size: number
  selected: boolean
  primary: boolean
  tabbable: boolean
  dropHint: 'above' | 'below' | null
  /** 这一行上下还有没有可换位的对象——决定 ⋯ 里那两项禁不禁用 */
  canMoveUp: boolean
  canMoveDown: boolean
  onDropHint: (h: { id: string; pos: 'above' | 'below' } | null) => void
  /** 树键位：true = 已处理 */
  onNavKey: (key: string) => boolean
  onReorder: (delta: -1 | 1) => void
}

function LayerRow({
  obj,
  mask = false,
  depth = 0,
  pos,
  size,
  selected,
  primary,
  tabbable,
  dropHint,
  canMoveUp,
  canMoveDown,
  onDropHint,
  onNavKey,
  onReorder,
}: RowProps) {
  useTranslation('workspace')
  const [editing, setEditing] = useState(false)
  // 重命名用 Enter / Esc 收起时把焦点接回行上，方向键漫游不断链；点了别处收起的不抢回来（Codex #833）
  const rowRef = useRef<HTMLLIElement>(null)
  const markKeyFinish = useRenameFocusReturn(editing, rowRef)
  // ⋯ / 右键 / ⇧F10 同一份菜单（`ui/RowMenu`）；行有焦点时 ⋯ 进 Tab 顺序
  const menu = useRowMenu({ enabled: !editing })
  const Icon = mask ? ClipMask : iconFor(obj)
  // 剪切路径的 hidden 只是给旧构建看的（ADR 0191），这里不当「已隐藏」
  const hidden = mask ? !!obj.clipOff : !!obj.hidden
  const isScript = obj.type === 'panel' && !!obj.script
  // 更新的构建写进来的对象：行照常显示、能改名 / 隐藏 / 调层级，但不进选区（选进去就能被 Delete 删掉）
  const known = isKnownObject(obj)
  const pointerFocusing = useRef(false)
  const [dragging, setDragging] = useState(false)
  const labelRef = useBoldTrackingLock<HTMLSpanElement>(selected, objectLabel(obj))
  // 可编辑（能进图内编辑）与隐藏 / 锁定一样进可达名：角标只是视觉记号
  const stateLabel = [
    isScript && lt('editableState'),
    mask && lt('clipPath'),
    hidden && lt('hiddenState'),
    obj.locked && lt('lockedState'),
  ]
    .filter(Boolean)
    .join('，')

  return (
    <li
      ref={rowRef}
      {...menu.rowProps}
      role="treeitem"
      aria-selected={selected}
      aria-level={depth + 1}
      aria-posinset={pos}
      aria-setsize={size}
      aria-label={
        stateLabel ? lt('rowAria', { label: objectLabel(obj), state: stateLabel }) : objectLabel(obj)
      }
      tabIndex={tabbable ? 0 : -1}
      data-layer={obj.id}
      onFocus={(e) => {
        menu.rowProps.onFocus(e)
        // 焦点即选中（方向键漫游）；子按钮的焦点冒泡上来时不动选区
        if (e.target === e.currentTarget && !selected && !pointerFocusing.current && known) {
          useSelectionStore.getState().set([obj.id])
        }
      }}
      onKeyDown={(e) => {
        menu.rowProps.onKeyDown?.(e)
        if (e.defaultPrevented || e.target !== e.currentTarget) return
        // 键位契约（2026-10-07 设计审计 §10.3）：↑↓ 走行 · Enter 主操作（只选这一个）· F2 改名 ·
        // ⌥↑↓ 改层级 · ⇧F10 菜单 · Esc 清选区。此前 Enter 是改名，与其它列表的 Enter 不是一件事
        if (e.altKey && (e.key === 'ArrowDown' || e.key === 'ArrowUp')) {
          e.preventDefault()
          e.stopPropagation()
          onReorder(e.key === 'ArrowDown' ? 1 : -1)
        } else if (isTreeNavKey(e.key)) {
          if (onNavKey(e.key)) {
            e.preventDefault()
            e.stopPropagation()
          }
        } else if (e.key === 'Enter') {
          e.preventDefault()
          e.stopPropagation()
          if (known) useSelectionStore.getState().set([obj.id])
        } else if (e.key === 'F2') {
          e.preventDefault()
          e.stopPropagation()
          setEditing(true)
        } else if (e.key === 'Escape') {
          // 这一下只清选区：不拦的话它接着冒到窗口级 useKeyboard，图内编辑态还开着时再退一次
          // 选中元素 / 图内编辑（换左栏页签不结束那一段，Codex #832）
          e.preventDefault()
          e.stopPropagation()
          useSelectionStore.getState().clear()
        }
      }}
      draggable={!editing}
      onDragStart={(e) => {
        e.dataTransfer.setData('application/x-layer-id', obj.id)
        e.dataTransfer.effectAllowed = 'move'
        setDragging(true)
      }}
      onDragEnd={() => setDragging(false)}
      data-dragging={dragging || undefined}
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes('application/x-layer-id')) return
        e.preventDefault()
        const r = e.currentTarget.getBoundingClientRect()
        onDropHint({ id: obj.id, pos: e.clientY < r.top + r.height / 2 ? 'above' : 'below' })
      }}
      onDrop={(e) => {
        const from = e.dataTransfer.getData('application/x-layer-id')
        onDropHint(null)
        if (!from || from === obj.id) return
        e.preventDefault()
        const r = e.currentTarget.getBoundingClientRect()
        reorderObject(from, obj.id, e.clientY < r.top + r.height / 2 ? 'above' : 'below')
      }}
      onPointerDown={(e) => {
        if (editing || e.button !== 0) return
        pointerFocusing.current = true
        e.currentTarget.focus({ preventScroll: true })
        pointerFocusing.current = false
        // Mac Control-click 是上下文菜单入口；接住焦点，但不改变已有选区。
        if (isMac && e.ctrlKey) return
        if (!known) return
        const sel = useSelectionStore.getState()
        if (e.shiftKey || e.ctrlKey || e.metaKey) sel.toggle(obj.id)
        else sel.set([obj.id])
      }}
      onDoubleClick={() => setEditing(true)}
      style={treeIndent(depth)}
      className={cn(listRowClass({ tree: true, selected, hidden, dragging }), 'pr-0.5')}
    >
      {/* 落点线：2px accent + 圆点（`dropLineClass`，此前是 1px 的内阴影线，几乎看不见） */}
      <span aria-hidden data-layer-drop={dropHint ?? undefined} className={dropLineClass(dropHint === 'above' ? 'before' : dropHint === 'below' ? 'after' : null)} />
      {/* 顶层对象没有折叠箭头，留一个空列：与组标题行的图标对齐 */}
      <TreeChevron />
      <span className="contents" title={mask ? lt('clipPathTip') : undefined}>
        {mask || !glyphKeyOf(obj) ? (
          <TreeIcon icon={Icon} />
        ) : (
          <span className="flex h-4 w-4 shrink-0 items-center justify-center" aria-hidden>
            <LayerGlyph obj={obj} hidden={hidden} />
          </span>
        )}
      </span>
      {editing ? (
        <input
          autoFocus
          defaultValue={objectLabel(obj)}
          onBlur={(e) => {
            renameObject(obj.id, e.target.value)
            setEditing(false)
          }}
          onKeyDown={(e) => {
            e.stopPropagation()
            if (e.key === 'Enter') {
              markKeyFinish()
              ;(e.target as HTMLInputElement).blur()
            }
            if (e.key === 'Escape') {
              markKeyFinish()
              setEditing(false)
            }
          }}
          // 行内改名框是「可编辑框」那一副（fieldBox），28 高 = 整行（左栏审计 L31）
          className={cn('h-7 min-w-0 flex-1 px-1.5 outline-none', FIELD_BOX, FIELD_FOCUS)}
        />
      ) : (
        <span ref={labelRef} data-tree-label className="min-w-0 flex-1 truncate">{objectLabel(obj)}</span>
      )}
      {/* 「可编辑的图」角标与素材卡同源（`ui/semanticIcons`），尺寸与色也同源：xs / ink-3——
          角标不该比行首 14px 的类型图标更响（左栏审计 L28）；行首的 Braces 是大括号形状的
          种类图标，两个角色靠位置（行尾）与图形分开。悬停说清它是什么——审计 B04：一个
          没有名字的记号只能靠猜 */}
      {isScript && !editing && (
        <span
          className="flex h-4 w-4 shrink-0 items-center justify-center text-ink-3"
          title={lt('editableBadge')}
        >
          <EditableFigureIcon size={ICON_SIZE.sm} aria-hidden />
        </span>
      )}
      {/* 「基准」是一个词不是取值代号：type-meta，不用等宽（左栏审计 L29） */}
      {/* 剪切路径（ADR 0191）：行尾一个词说清它是什么，与「基准」同一副 */}
      {mask && !editing && <span className="shrink-0 type-meta font-normal">{lt('clipPath')}</span>}
      {primary && !editing && (
        <span className="shrink-0 type-meta font-normal">{lt('primary')}</span>
      )}

      {/* 锁定 / 隐藏状态常驻，动作收进 ⋯——与图内元素行同一副行尾（2026-09-15 全面打磨拍板）。
          此前这里是两颗常驻的 28px 钮：省一次点击，代价是每一行都挂着两颗钮，
          两棵并列的树对同一对操作长出两种形态。状态图标是 xs / ink-3，与元素行同源 */}
      {obj.locked && (
        <Lock size={ICON_SIZE.xs} className="shrink-0 text-ink-3" aria-label={lt('lockedState')} />
      )}
      {hidden && (
        <EyeOff size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-label={lt('hiddenState')} />
      )}

      {/* 低频操作收进 ⋯（hover / 行有焦点时出现）；右键、⇧F10 开同一份。外面这层挡住按下：开菜单不改选区 */}
      <span className="ml-auto flex shrink-0" onPointerDown={(e) => e.stopPropagation()}>
        <RowMenu state={menu} label={lt('rowActions', { label: objectLabel(obj) })} width={180} data-layer-menu>
          <MenuItem icon={Pencil} shortcut="F2" onSelect={() => setEditing(true)}>
            {lt('rename')}
          </MenuItem>
          <MenuSeparator />
          <MenuItem icon={obj.locked ? LockOpen : Lock} onSelect={() => toggleLocked(obj.id)}>
            {lt(obj.locked ? 'unlock' : 'lock')}
          </MenuItem>
          {/* 剪切路径：隐藏 = 暂时不裁（`toggleHidden` 切的是 clipOff，ADR 0191） */}
          <MenuItem icon={hidden ? Eye : EyeOff} onSelect={() => toggleHidden(obj.id)}>
            {lt(hidden ? 'show' : 'hide')}
          </MenuItem>
          <MenuSeparator />
          {/* 层级动作作用在**这一行**上，不看选区——菜单是从这一行打开的。
              走的是行自己那条 `onReorder`（与 ⌥↑↓ 同一份实现），
              到顶 / 到底时那一项禁用，而不是点了什么都不发生 */}
          <MenuItem icon={ChevronUp} shortcut={combo(ALT, '↑')} disabled={!canMoveUp} onSelect={() => onReorder(-1)}>
            {lt('moveUp')}
          </MenuItem>
          <MenuItem icon={ChevronDown} shortcut={combo(ALT, '↓')} disabled={!canMoveDown} onSelect={() => onReorder(1)}>
            {lt('moveDown')}
          </MenuItem>
        </RowMenu>
      </span>
    </li>
  )
}
