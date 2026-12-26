import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  ArrowDownToLine,
  ArrowUpToLine,
  Clipboard,
  ClipboardPaste,
  Group,
  MoveDown,
  MoveHorizontal,
  MoveUp,
  MoveVertical,
  Ungroup,
} from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Select } from '@/components/ui/Select'
import { t as translate } from '@/i18n'
import { cn, combo, MOD } from '@/lib/utils'
import {
  alignModeLabel,
  alignRefLabel,
  alignSelectedTo,
  changeZOrder,
  copySelectionStyle,
  createLayoutGroup,
  dissolveLayoutGroup,
  groupSelected,
  pasteSelectionStyle,
  reflowLayoutGroup,
  selectionHasGroup,
  setSelectionSpacing,
  styleClipKind,
  toggleLayoutPinned,
  ungroupSelected,
  updateLayoutGroup,
  type AlignRef,
  type ZMove,
} from '@/store/actions'
import { useArrangeStore } from '@/store/arrangeStore'
import { arraySelection } from '@/store/transformActions'
import { ARRAY_MAX, arrayCount, type ArraySpec } from '@/lib/array'
import { useDocumentStore } from '@/store/documentStore'
import { useInspectorPrefs } from '@/store/inspectorPrefs'
import { useSelectionStore } from '@/store/selectionStore'
import type { CanvasObject, LayoutGroup } from '@/types/document'
import { Button, IconButton } from '../ui/Button'
import { Row, ROW_GRID_COLS, Section } from '../ui/Field'
import { SummaryRow } from '../ui/SummaryRow'
import { INSPECTOR_LABEL_W } from './layout'
import { NumberField } from '../ui/Input'
import { Segmented } from '../ui/Segmented'
import { Toggle } from '../ui/Toggle'
import { Tip } from '../ui/Tooltip'
import {
  ALIGN_BUTTONS,
  ALIGN_REFS,
  DISTRIBUTE_BUTTONS,
  SIZE_BUTTONS,
  type ArrangeButton,
} from './arrangeButtons'
import { useSelectedObjects } from './common'
import { PathfinderRows, usePathfinderCommands } from './PathfinderRows'

/** 本组的文案在 inspector:arrange.* 下；对齐动作名复用 inspector:alignMode.* */
const ar = (key: string, values?: Record<string, unknown>) =>
  translate(`arrange.${key}`, { ns: 'inspector', ...(values ?? {}) })

type AlignMode = Parameters<typeof alignSelectedTo>[0]

/**
 * 排列面板的行网格：左列定宽短标签，右列 minmax(0,1fr) 操作区。
 * 常驻区与「更多排列」各自一张网格，但列宽一致，展开后起点不错位。
 * 标签列与全检查器同一个数（打磨 L1：此前这里是 3.75rem = 60，同一页的
 * 缩放 / 取景那几行是 44——一页两种控件竖线）。
 */
function ArrangeGrid({ children }: { children: ReactNode }) {
  // 与全栏同一张行网格（`ROW_GRID_COLS`：标签 · 控件 · 20px 状态槽），这里状态槽空着
  return <div className={cn('grid items-center gap-x-2 gap-y-2', ROW_GRID_COLS)}>{children}</div>
}

/** 网格里的一行：标签 + 操作区。传 htmlFor 时标签是真正的 <label>。 */
function ArrangeRow({
  label,
  htmlFor,
  children,
}: {
  label: string
  htmlFor?: string
  children: ReactNode
}) {
  // 标签 12/400 ink-2，放不下折两行（全栏同一条规则）
  const cls = 'line-clamp-2 min-w-0 break-words text-sm leading-tight text-ink-2'
  return (
    <>
      {htmlFor ? (
        <label htmlFor={htmlFor} className={cls} title={label}>
          {label}
        </label>
      ) : (
        <span className={cls} title={label}>
          {label}
        </span>
      )}
      <div className="flex min-w-0 flex-wrap items-center gap-x-2.5 gap-y-1">{children}</div>
      <span aria-hidden />
    </>
  )
}

/**
 * 面板内的工具键全部走公共 primitive（Session 2 删掉了这里的第二套 ToolButton）：
 * 方块键 = `IconButton`（ghost、28×28、16px 图标、名字即气泡），文字键 = `Button`
 * ghost sm。对齐六颗是一条等宽六列的浅灰托盘，组间不画竖线（发丝线只留给节与节之间）。
 */
const ZORDER: { move: ZMove; icon: typeof MoveUp; key: string; shortcut?: string }[] = [
  { move: 'top', icon: ArrowUpToLine, key: 'zTop', shortcut: combo('⇧', MOD, ']') },
  { move: 'up', icon: MoveUp, key: 'zUp', shortcut: combo(MOD, ']') },
  { move: 'down', icon: MoveDown, key: 'zDown', shortcut: combo(MOD, '[') },
  { move: 'bottom', icon: ArrowDownToLine, key: 'zBottom', shortcut: combo('⇧', MOD, '[') },
]

/** 层级：按 ZORDER 实际数量组成的紧凑键组，不再占六列 */
function ZOrderToolbar() {
  useTranslation('inspector')
  return (
    <div role="toolbar" aria-label={ar('zorderLabel')} className="flex items-center gap-0.5">
      {ZORDER.map(({ move, icon: Icon, key, shortcut }) => (
        <IconButton key={move} label={ar(key)} shortcut={shortcut} side="left" onClick={() => changeZOrder(move)}>
          <Icon size={ICON_SIZE.md} />
        </IconButton>
      ))}
    </div>
  )
}

const H_ALIGN = new Set<string>(['left', 'hcenter', 'right'])

/**
 * 六向对齐：水平三键 | 垂直三键，两组各自紧凑（gap-0.5）、中间一根 hairline，
 * 不再把六颗键撑满整行等距分布——那样组的边界就没了。窄栏时整组换行。
 */
function AlignToolbar({
  label,
  nameFor,
  tipFor,
  onPick,
}: {
  label: string
  nameFor: (mode: AlignMode) => string
  tipFor: (mode: AlignMode) => string
  onPick: (mode: AlignMode) => void
}) {
  const horizontal = ALIGN_BUTTONS.filter((b) => H_ALIGN.has(b.mode))
  const vertical = ALIGN_BUTTONS.filter((b) => !H_ALIGN.has(b.mode))
  return (
    <div role="toolbar" aria-label={label} data-arrange-toolbar="align" className="grid w-full grid-cols-6 items-center gap-1 rounded-md bg-surface-hover p-1">
      {[...horizontal, ...vertical].map(({ mode, icon: Icon }) => (
        <IconButton
          key={mode}
          data-inspector-align-mode={mode}
          label={nameFor(mode)}
          tip={tipFor(mode)}
          side="left"
          className="h-7 w-full rounded-sm hover:bg-surface"
          onClick={() => onPick(mode)}
        >
          <Icon size={ICON_SIZE.md} />
        </IconButton>
      ))}
    </div>
  )
}

/** 六向对齐，参照整个画布 —— 单选时唯一说得通的对齐 */
export function AlignToCanvasRow() {
  useTranslation('inspector')
  const name = (mode: AlignMode) => ar('alignRelativeCanvas', { mode: alignModeLabel(mode) })
  return (
    <AlignToolbar
      label={ar('alignToolbar')}
      nameFor={name}
      tipFor={name}
      onPick={(mode) => alignSelectedTo(mode, 'page')}
    />
  )
}

/**
 * 排列：紧凑无外框工具带。
 *
 * **单选是同一张「排列」组：对齐（相对画布）一行 + 层级一行**，面板、文字、
 * 标注都长这样——同一个控件在每种对象上结构相同（2026-09-13 审计 B09 / §8
 * 完成标准）。此前面板把对齐塞在位置组里、层级单独挂在面板最底下，箭头 / 文字
 * 则是「层级常驻、对齐收进更多排列」（审计 T28），三种对象三种排法。
 * 多选是「相关任务」：对齐 / 分布 / 尺寸常驻，参照、间距、成组与样式搬运
 * 收进「更多排列」。
 */
export function ArrangeSection({
  count,
  multi = false,
}: {
  count: number
  multi?: boolean
}) {
  useTranslation('inspector')
  const foldOpen = useInspectorPrefs((s) => s.foldOpen)
  const setFoldOpen = useInspectorPrefs((s) => s.setFoldOpen)
  // 层级摘要行的当前值：「第 2 层 / 共 3」——按绘制顺序（`doc.objects` 自底向上）数，单选才有答案
  const stack = useDocumentStore((s) => s.doc.objects)
  const selectedIds = useSelectionStore((s) => s.ids)
  const layerIndex = !multi && selectedIds.length === 1 ? stack.findIndex((o) => o.id === selectedIds[0]) : -1
  const layerValue =
    layerIndex >= 0 ? ar('layerValue', { n: layerIndex + 1, total: stack.length }) : undefined
  // 路径查找器（ADR 0185 M2）：选区适用时多一行摘要，点开才是那几排图标（不撑大排列卡片）
  const pathfinder = usePathfinderCommands()
  const pathfinderFold = () =>
    pathfinder.length > 0 && fold('pathfinder', ar('pathfinderLabel'), <PathfinderRows commands={pathfinder} />)
  /** 摘要行（设计稿 A1 / A9）：展开状态按「arrange:id」记在会话里，单选与多选各自一份 */
  const fold = (id: string, label: string, children: ReactNode, value?: string) => {
    const key = `arrange:${multi ? 'multi' : 'single'}:${id}`
    return (
      <SummaryRow
        data-fold={id}
        label={label}
        value={value}
        open={foldOpen[key] ?? false}
        onToggle={() => setFoldOpen(key, !(foldOpen[key] ?? false))}
      >
        {children}
      </SummaryRow>
    )
  }

  if (!multi) {
    return (
      <>
        {/* `data-arrange-section`：浮动栏「更多」滚到这里；属性页没有 section 路由 */}
        <Section title={ar('title')} className="scroll-mt-2" data-arrange-section="">
          <div data-single-align>
            <AlignToCanvasRow />
          </div>
        </Section>
        {/* 层级是低频的：收成摘要行（设计稿 A1），点开是原来的四个键 */}
        {fold('zorder', ar('zorderLabel'), <ZOrderToolbar />, layerValue)}
        {pathfinderFold()}
        {fold('array', ar('arrayLabel'), <ArrayRows />)}
      </>
    )
  }

  return (
    <>
      <Section
        title={ar('titleMulti')}
        className="scroll-mt-2"
        data-arrange-section=""
      >
        <ArrangeGrid>
          <MultiAlignRows count={count} />
        </ArrangeGrid>
      </Section>
      {/* 低频的四件事各是一行摘要（设计稿 A9）：等距分布、层级、间距 / 成组 / 布局、复制 / 粘贴样式 */}
      {fold(
        'distribute',
        ar('distributeToolbar'),
        <DistributeRow count={count} />,
        count < DISTRIBUTE_MIN ? ar('distributeNeed', { count: DISTRIBUTE_MIN }) : undefined,
      )}
      {fold('zorder', ar('zorderLabel'), <ZOrderToolbar />)}
      {fold('spacingGroup', ar('foldSpacingGroup'), <MultiSpacingGroupLayout />)}
      {fold('style', ar('foldStyle'), <MultiStyleRow />)}
      {pathfinderFold()}
      {fold('array', ar('arrayLabel'), <ArrayRows />)}
    </>
  )
}

function MultiAlignRows({ count }: { count: number }) {
  useTranslation('inspector')
  // 对齐参照与画布上的多选浮动栏共用 arrangeStore：这边切了那边当场就是新值
  const ref = useArrangeStore((s) => s.alignRef)
  const setRef = useArrangeStore((s) => s.setAlignRef)

  return (
    <>
      {/* 参照只是对齐的一个设置：一行标签 + 紧凑下拉，不再像整块面板的主导航 */}
      {/* 参照是个普通下拉（ui/Select，全仓唯一的下拉控件——`nativeSelect.test` 守着）。
          可达名走 ariaLabel：`<label for>` 指向 Radix 的 `<button>` 不算取名（webkit）。
          当前取值的一句解释挂在触发器的 title 上。 */}
      <ArrangeRow label={ar('refLabel')}>
        <Select
          value={ref}
          onChange={setRef}
          ariaLabel={ar('refLabel')}
          title={ar(`refTip.${ref}`)}
          options={ALIGN_REFS.map((r) => ({ value: r, label: alignRefLabel(r) }))}
          className="w-full"
        />
      </ArrangeRow>

      <ArrangeRow label={ar('align')}>
        <AlignToolbar
          label={ar('alignToolbar')}
          nameFor={(mode) => alignModeLabel(mode)}
          tipFor={(mode) =>
            ar('alignRelativeRef', { mode: alignModeLabel(mode), ref: alignRefLabel(ref) })
          }
          onPick={(mode) => alignSelectedTo(mode, ref)}
        />
      </ArrangeRow>

      {/*
        均匀分布与等宽等高是两件事（审计 T29）：前者动位置、后者动尺寸。统一尺寸
        留在面上，分布是低频的、收成摘要行（`DistributeRow`，设计稿 A9）。
      */}
      <ArrangeRow label={ar('sizeToolbar')}>
        <ArrangeToolbar
          name="size"
          label={ar('sizeToolbar')}
          buttons={SIZE_BUTTONS}
          refName={ref}
          count={count}
        />
      </ArrangeRow>
    </>
  )
}

/** 分布至少要这么多个对象（水平 / 垂直等距都一样）：摘要行右边提示它 */
const DISTRIBUTE_MIN = Math.min(...DISTRIBUTE_BUTTONS.map((b) => b.min))

/** 摘要行「分布」展开后的一行：水平 / 垂直等距，参照取当前对齐参照（只看选区，提示里不报参照） */
function DistributeRow({ count }: { count: number }) {
  useTranslation('inspector')
  const ref = useArrangeStore((s) => s.alignRef)
  return (
    <ArrangeGrid>
      <ArrangeRow label={ar('distributeToolbar')}>
        <ArrangeToolbar
          name="distribute"
          label={ar('distributeToolbar')}
          buttons={DISTRIBUTE_BUTTONS}
          refName={ref}
          count={count}
        />
      </ArrangeRow>
    </ArrangeGrid>
  )
}

/** 一条命名的排列工具带；等宽等高的提示要报出参照，分布不用（它只看选区） */
function ArrangeToolbar({
  name,
  label,
  buttons,
  refName,
  count,
}: {
  name: 'size' | 'distribute'
  label: string
  buttons: readonly ArrangeButton[]
  refName: AlignRef
  count: number
}) {
  return (
    // 与六向对齐同一副浅灰托盘，按键数等分
    <div
      role="toolbar"
      aria-label={label}
      data-arrange-toolbar={name}
      className="grid w-full items-center gap-1 rounded-md bg-surface-hover p-1"
      style={{ gridTemplateColumns: `repeat(${buttons.length}, minmax(0, 1fr))` }}
    >
      {buttons.map(({ mode, icon: Icon, tipKey, min }) => {
        const tip = tipKey ? ar(tipKey) : alignModeLabel(mode)
        return (
          <IconButton
            key={mode}
            label={tip}
            tip={
              mode === 'samew' || mode === 'sameh'
                ? ar('alignRelativeRef', { mode: tip, ref: alignRefLabel(refName) })
                : true
            }
            side="left"
            className="h-7 w-full rounded-sm hover:bg-surface"
            disabled={count < min}
            onClick={() => alignSelectedTo(mode, refName)}
          >
            <Icon size={ICON_SIZE.md} />
          </IconButton>
        )
      })}
    </div>
  )
}

/** 摘要行「间距、成组、排成行 / 列 / 网格」展开后的内容 */
/**
 * 阵列（ADR 0185 M6）：选区当一个整体复制成网格（行 × 列 + 间距）或环形（份数 + 半径，可跟着转）。收在「阵列」摘要行里，
 * 点开才有这几行；设置只在这一屏里记着，「生成」才写文档（一次 commit）。与 ⌘D 的重复复制互不相干。
 */
function ArrayRows() {
  useTranslation('inspector')
  const [kind, setKind] = useState<'grid' | 'radial'>('grid')
  const [rows, setRows] = useState(2)
  const [cols, setCols] = useState(3)
  const [gapX, setGapX] = useState(2)
  const [gapY, setGapY] = useState(2)
  const [count, setCount] = useState(6)
  const [radius, setRadius] = useState(20)
  const [rotate, setRotate] = useState(true)
  const spec: ArraySpec =
    kind === 'grid' ? { kind, rows, cols, gapX, gapY } : { kind, count, radius, rotate }
  const n = arrayCount(spec)
  return (
    <ArrangeGrid>
      <ArrangeRow label={ar('arrayKind')}>
        <Segmented
          ariaLabel={ar('arrayKind')}
          value={kind}
          onChange={setKind}
          items={[
            { value: 'grid', label: ar('arrayGrid') },
            { value: 'radial', label: ar('arrayRadial') },
          ]}
          data-array-kind=""
        />
      </ArrangeRow>
      {kind === 'grid' ? (
        <>
          <ArrangeRow label={ar('arrayRowsCols')}>
            <div className="grid w-full min-w-0 grid-cols-2 gap-1.5">
              <NumberField fill min={1} max={50} step={1} precision={0} value={rows} ariaLabel={ar('arrayRows')} prefix="↓" prefixInside dataProp="array.rows" onChange={(v) => setRows(Math.round(v))} />
              <NumberField fill min={1} max={50} step={1} precision={0} value={cols} ariaLabel={ar('arrayCols')} prefix="→" prefixInside dataProp="array.cols" onChange={(v) => setCols(Math.round(v))} />
            </div>
          </ArrangeRow>
          <ArrangeRow label={ar('spacing')}>
            <div className="grid w-full min-w-0 grid-cols-2 gap-1.5">
              <NumberField fill unit="mm" step={0.5} precision={1} value={gapX} ariaLabel={ar('spacingH')} prefix={<MoveHorizontal size={ICON_SIZE.sm} aria-hidden />} dataProp="array.gapX" onChange={setGapX} />
              <NumberField fill unit="mm" step={0.5} precision={1} value={gapY} ariaLabel={ar('spacingV')} prefix={<MoveVertical size={ICON_SIZE.sm} aria-hidden />} dataProp="array.gapY" onChange={setGapY} />
            </div>
          </ArrangeRow>
        </>
      ) : (
        <>
          <ArrangeRow label={ar('arrayCountRadius')}>
            <div className="grid w-full min-w-0 grid-cols-2 gap-1.5">
              <NumberField fill min={2} max={120} step={1} precision={0} value={count} ariaLabel={ar('arrayCount')} prefix="#" prefixInside dataProp="array.count" onChange={(v) => setCount(Math.round(v))} />
              <NumberField fill min={0.5} step={1} precision={1} unit="mm" value={radius} ariaLabel={ar('arrayRadius')} prefix="R" prefixInside dataProp="array.radius" onChange={setRadius} />
            </div>
          </ArrangeRow>
          <ArrangeRow label={ar('arrayRotate')}>
            <Toggle checked={rotate} onChange={setRotate} aria-label={ar('arrayRotate')} />
          </ArrangeRow>
        </>
      )}
      <ArrangeRow label="">
        <Button
          variant="secondary"
          size="sm"
          data-array-make=""
          disabled={n < 2 || n > ARRAY_MAX}
          title={n > ARRAY_MAX ? ar('arrayTooMany', { max: ARRAY_MAX }) : undefined}
          onClick={() => void arraySelection(spec)}
        >
          {ar('arrayMake', { count: n - 1 })}
        </Button>
      </ArrangeRow>
    </ArrangeGrid>
  )
}

function MultiSpacingGroupLayout() {
  useTranslation('inspector')
  const objs = useSelectedObjects()
  const grouped = selectionHasGroup()

  return (
    <ArrangeGrid>
      {/*
        间距的两个方向以前写作 H / V——而 H 在上面的尺寸里是「高度」，同一个
        字母在同一个面板里代表两件事（审计 T29）。换成方向图示 + 明确的名字，
        名字进 aria-label 与提示，图示只是视觉。
        两个复合输入等宽（图标 · 数值 · mm 同在一个框内）；窄栏时整个输入换行，
        绝不缩成一条细缝。
      */}
      <ArrangeRow label={ar('spacing')}>
        <div className="grid w-full min-w-0 grid-cols-[repeat(auto-fit,minmax(6.5rem,1fr))] gap-1.5">
          <NumberField
            fill
            prefix={<MoveHorizontal size={ICON_SIZE.sm} aria-hidden />}
            unit="mm"
            ariaLabel={ar('spacingH')}
            step={0.5}
            precision={1}
            value={spacingOf(objs, 'x') ?? 0}
            mixed={spacingOf(objs, 'x') === undefined}
            title={ar('spacingHTitle')}
            onChange={(v) => setSelectionSpacing('x', v)}
          />
          <NumberField
            fill
            prefix={<MoveVertical size={ICON_SIZE.sm} aria-hidden />}
            unit="mm"
            ariaLabel={ar('spacingV')}
            step={0.5}
            precision={1}
            value={spacingOf(objs, 'y') ?? 0}
            mixed={spacingOf(objs, 'y') === undefined}
            title={ar('spacingVTitle')}
            onChange={(v) => setSelectionSpacing('y', v)}
          />
        </div>
      </ArrangeRow>

      {/* 成组 / 取消成组都是即时命令：点完不留选中态 */}
      <ArrangeRow label={ar('group')}>
        <div className="flex gap-0.5">
          <IconButton label={ar('group')} onClick={groupSelected}>
            <Group size={ICON_SIZE.md} />
          </IconButton>
          <IconButton label={ar('ungroup')} tip={ar('ungroupTip')} disabled={!grouped} onClick={ungroupSelected}>
            <Ungroup size={ICON_SIZE.md} />
          </IconButton>
        </div>
      </ArrangeRow>

      <LayoutGroupControls />
    </ArrangeGrid>
  )
}

/** 摘要行「复制 / 粘贴样式」展开后的内容 */
function MultiStyleRow() {
  useTranslation('inspector')
  // 样式剪贴板不在 store 里（不属于文档），复制后自己触发一次重渲染
  const [, bump] = useState(0)
  const clip = styleClipKind()

  return (
    <ArrangeGrid>
      {/* 样式搬运暂留在这里（不跨面板迁移）、同样轻量 */}
      <ArrangeRow label={translate('group.style', { ns: 'inspector' })}>
        <div className="flex flex-wrap gap-0.5">
          <Tip label={ar('copyStyleTip')}>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                copySelectionStyle()
                bump((n) => n + 1)
              }}
            >
              <Clipboard size={ICON_SIZE.sm} />
              {ar('copyStyle')}
            </Button>
          </Tip>
          <Tip
            label={
              clip
                ? ar('pasteStyleTip', { kind: translate(`objectType.${clip}`) })
                : ar('pasteStyleEmpty')
            }
          >
            <Button variant="ghost" size="sm" disabled={!clip} onClick={pasteSelectionStyle}>
              <ClipboardPaste size={ICON_SIZE.sm} />
              {ar('pasteStyle')}
            </Button>
          </Tip>
        </div>
      </ArrangeRow>
    </ArrangeGrid>
  )
}

/**
 * 结构化布局组：行 / 列 / 网格约束。创建即按阅读顺序排一次；
 * 之后改间距 / 列数 / 对齐即时重排，替换素材、改面板比例后自动归位。
 * 成员可单独「固定位置」不随重排。
 */
function LayoutGroupControls() {
  useTranslation('inspector')
  const selIds = useSelectionStore((s) => s.ids)
  const group = useDocumentStore((s): LayoutGroup | null => {
    const gs = s.doc.layoutGroups
    if (!gs?.length) return null
    return (
      gs.find((g) => s.doc.objects.some((o) => selIds.includes(o.id) && o.groupId === g.id)) ??
      null
    )
  })
  const anyPinned = useDocumentStore((s) =>
    s.doc.objects.some((o) => selIds.includes(o.id) && o.layoutPinned),
  )

  if (!group) {
    // 行 / 列 / 网格是「创建」命令，不是模式：轻量文字键，点完不留选中态
    return (
      <ArrangeRow label={ar('layoutGroup')}>
        <div className="flex flex-wrap gap-0.5">
          {(['row', 'col', 'grid'] as const).map((kind) => {
            const label = ar(
              kind === 'row' ? 'layoutRow' : kind === 'col' ? 'layoutCol' : 'layoutGrid',
            )
            return (
              <Tip key={kind} label={ar('createLayoutTip', { kind: label })}>
                <Button variant="ghost" size="sm" onClick={() => createLayoutGroup(kind)}>
                  {label}
                </Button>
              </Tip>
            )
          })}
        </div>
      </ArrangeRow>
    )
  }

  // 已有布局组：这是一块有状态的设置区，横跨两列
  return (
    <div className="col-span-2 flex flex-col gap-1.5 rounded-sm border border-border p-1.5">
      <Row label={ar('layout')} labelWidth={INSPECTOR_LABEL_W}>
        <Segmented
          className="w-full"
          value={group.kind}
          onChange={(kind) => updateLayoutGroup(group.id, { kind })}
          items={[
            { value: 'row', label: ar('layoutRow') },
            { value: 'col', label: ar('layoutCol') },
            { value: 'grid', label: ar('layoutGrid') },
          ]}
        />
      </Row>
      <Row label={ar('spacing')} labelWidth={INSPECTOR_LABEL_W}>
        <NumberField
          half
          unit="mm"
          ariaLabel={ar('spacing')}
          value={group.gap}
          min={0}
          max={50}
          step={0.5}
          onChange={(gap) => updateLayoutGroup(group.id, { gap })}
        />
        {group.kind === 'grid' && (
          <NumberField
            prefix={ar('columns')}
            value={group.cols ?? 2}
            min={1}
            max={8}
            step={1}
            onChange={(cols) => updateLayoutGroup(group.id, { cols: Math.round(cols) })}
          />
        )}
      </Row>
      <Row label={ar('align')} labelWidth={INSPECTOR_LABEL_W}>
        <Segmented
          className="w-full"
          value={group.align}
          onChange={(align) => updateLayoutGroup(group.id, { align })}
          items={[
            { value: 'start', label: ar(group.kind === 'col' ? 'alignStartCol' : 'alignStartRow') },
            { value: 'center', label: ar('alignCenter') },
            { value: 'end', label: ar(group.kind === 'col' ? 'alignEndCol' : 'alignEndRow') },
          ]}
        />
      </Row>
      <Row label={ar('uniform')} labelWidth={INSPECTOR_LABEL_W}>
        <Segmented
          className="w-full"
          value={group.uniform ?? 'none'}
          onChange={(v) =>
            updateLayoutGroup(group.id, { uniform: v === 'none' ? null : (v as 'width' | 'height') })
          }
          items={[
            { value: 'none', label: ar('uniformNone') },
            { value: 'width', label: ar('uniformWidth') },
            { value: 'height', label: ar('uniformHeight') },
          ]}
        />
      </Row>
      <label className="flex items-center gap-1.5 text-xs text-ink-2">
        <Toggle
          aria-label={ar('pinMembers')}
          checked={anyPinned}
          onChange={() => toggleLayoutPinned(selIds)}
        />
        {ar('pinMembers')}
      </label>
      <div className="flex flex-wrap gap-0.5">
        <Button variant="ghost" size="sm" title={ar('reflowTitle')} onClick={() => reflowLayoutGroup(group.id)}>
          {ar('reflow')}
        </Button>
        <Button variant="ghost" size="sm" title={ar('dissolveTitle')} onClick={() => dissolveLayoutGroup(group.id)}>
          {ar('dissolve')}
        </Button>
      </div>
    </div>
  )
}

/** 当前相邻间距；对象间距不一致时返回 undefined（输入框显示「多个值」） */
function spacingOf(objs: CanvasObject[], axis: 'x' | 'y'): number | undefined {
  if (objs.length < 2) return undefined
  const s = axis === 'x' ? 'w' : 'h'
  const sorted = objs.slice().sort((a, b) => a[axis] - b[axis])
  const gaps: number[] = []
  for (let i = 1; i < sorted.length; i++) {
    gaps.push(sorted[i][axis] - (sorted[i - 1][axis] + sorted[i - 1][s]))
  }
  return gaps.every((g) => Math.abs(g - gaps[0]) < 0.01) ? Math.round(gaps[0] * 100) / 100 : undefined
}
