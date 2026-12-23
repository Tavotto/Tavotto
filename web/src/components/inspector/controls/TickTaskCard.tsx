import { useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import type { EditableField } from '@/lib/api'
import { Row, type RowLabelWidth } from '../../ui/Field'
import { ColorField, NumberField } from '../../ui/Input'
import { Segmented } from '../../ui/Segmented'
import { Tab, TabList, TabPanel } from '../../ui/Tabs'
import { Toggle } from '../../ui/Toggle'
import {
  axisChoice,
  axisChoicePlan,
  sidesOfAxis,
  type AxesTickModel,
  type AxisTickChoice,
  type SidePlan,
  type TickDirection,
} from '@/lib/tickSides'
import type { TickAxis } from '../tickAdapter'
import { ResetChip, labeledWithState } from './textRows'
import { INSPECTOR_LABEL_W } from '../layout'

/**
 * 刻度任务卡：**「刻度朝哪、多长多粗、要不要次刻度」在同一处完成**。
 *
 * 修改前这三件事分散在三个地方：四边开关在子图页的状态图上，方向与长宽在
 * 「刻度组」元素的「刻度线」折叠组里，次刻度在同一个元素的「刻度定位」折叠
 * 组里——而「刻度组」这个元素本身要先在元素树里展开「坐标轴」才找得到。
 * 用户得先理解 axes / xticks / yticks 三个内部对象的关系，才能改一件事。
 *
 * **每组设置只有一处控件**（审计 T13）：方向只有这里的一组分段；「在哪几条边
 * 显示」只在示意图上点（`TickAndSpineDiagram` 的内 / 外两带，键盘可达）；
 * 这里不再摆一排与示意图重复的开关。次刻度关着时它的长度 / 线宽 / 方式 /
 * 格式一并收起——摆一排此刻写了不生效的控件比藏起来更不诚实；用户改过的
 * 照样显示（不因折叠而不可发现）。
 *
 * 本组件只负责**摆放与写入**；能力仍由 manifest 说了算：
 * `axis.has(prop)` 为假就整行不画，绝不摆一个「点了不生效」的控件。3D 的
 * Z 轴由此天然只剩长度 / 宽度 / 次刻度（引擎摘掉了 direction 与 minor_*）。
 * 主刻度**没有** `major_visible` 字段，所以这里也不造一个——次刻度开关说的
 * 是「只要主刻度 / 主刻度 + 次刻度」，不是「主刻度开关」。
 *
 * 同一个组件被两处复用：
 *   * 选中子图  → 两个轴都给，顶部出 X / Y 分段切换；
 *   * 选中刻度组 → 只给它自己那个轴，不出切换（切过去会写到另一个元素，
 *     而用户选的是这一个）。
 */

const tk = (key: string, values?: Record<string, unknown>) =>
  translate(`tick.${key}`, { ns: 'inspector', ...(values ?? {}) })

/** 一个轴的刻度写入面。由调用方按 host 元素组装（axes 页与刻度组页各一份） */
export interface TickAxisAdapter {
  axis: TickAxis
  has: (prop: string) => boolean
  fieldOf: (prop: string) => EditableField | undefined
  read: (prop: string) => unknown
  /**
   * 这个字段此刻该不该显示（展示注册表的 `visibleWhen` + 用户改过的必须能看到）
   * ——次刻度关着时长度 / 线宽收起，与通用列表同一条判据（`registry.fieldVisible`）
   */
  visible: (prop: string) => boolean
  /** 离散写入（方向、次刻度开关）：一次点击 = 一条历史 + 一次渲染 */
  writeOnce: (prop: string, value: unknown) => void
  /** 连续写入（长度 / 宽度 scrub）：整轮一条历史 */
  write: (prop: string, value: unknown) => void
  beginGesture: () => void
  endGesture: () => void
  isOverridden: (prop: string) => boolean
  reset: (prop: string) => void
  /** 刻度元素的 gid（`data-gid` 锚点；问题面板定位到方向字段要靠它） */
  gid?: string
}

/** 卡片承接掉的属性——刻度组页的通用字段列表要把它们让出来，避免两套控件 */
export const TICK_CARD_PROPS = [
  'direction',
  'minor_visible',
  'length',
  'width',
  'mark_color',
  'minor_length',
  'minor_width',
  'minor_mark_color',
] as const

const DIRECTIONS: TickDirection[] = ['in', 'out', 'inout']
/** 方向档的显示顺序：三个真方向 + 「隐藏」（两边都不显示刻度线的派生态） */
const CHOICES: AxisTickChoice[] = ['in', 'out', 'inout', 'hidden']

const AXIS_NAME: Record<TickAxis, string> = { x: 'axisX', y: 'axisY', z: 'axisZ' }
const AXIS_TAB: Record<TickAxis, string> = { x: 'xTicks', y: 'yTicks', z: 'zTicks' }

export function TickTaskCard({
  axes,
  labelWidth = INSPECTOR_LABEL_W,
  model = null,
  applyPlan,
  placement,
  minorExtra,
  hideMinor = false,
}: {
  /** 一个或多个轴；给多个时顶部出 X / Y 切换 */
  axes: TickAxisAdapter[]
  labelWidth?: RowLabelWidth
  /**
   * 宿主子图的四边刻度模型（`readAxesTickModel`）。有它方向档多出「隐藏」
   * ——与画布命中区 / 示意图同一份计划函数。
   */
  model?: AxesTickModel | null
  applyPlan?: (plan: SidePlan) => void
  /** 主刻度的位置字段（方式 / 间距 / 固定值）：排在长宽之后、次刻度之前 */
  placement?: ReactNode
  /** 次刻度的从属字段（方式 / 间距 / 格式）：跟在次刻度的长宽后面 */
  minorExtra?: ReactNode
  /**
   * 次刻度那一段不在卡里画：刻度组页把它收成一行摘要「小刻度」（设计稿 A5），
   * 由调用方用 `TickMinorBlock` 摆在摘要行里。**同一份控件换了地方，不是两套**
   */
  hideMinor?: boolean
}) {
  useTranslation('inspector')
  const [active, setActive] = useState<TickAxis>(axes[0]?.axis ?? 'x')
  const cur = axes.find((a) => a.axis === active) ?? axes[0]
  if (!cur) return null

  // 这个轴一条能力都没有就整块不画
  const usable = TICK_CARD_PROPS.filter((p) => cur.has(p))
  if (!usable.length) return null

  const dirField = cur.fieldOf('direction')
  // 方向选项以 manifest 声明的为准；引擎将来加了第四档也不用改这里
  const dirOptions = (dirField?.options ?? DIRECTIONS).filter((o): o is TickDirection =>
    (DIRECTIONS as string[]).includes(o),
  )
  const length = cur.fieldOf('length')
  const width = cur.fieldOf('width')
  // 四边模型在、且这条轴在模型里：方向档带「隐藏」，写入走计划（一次 commit
  // 可能同时动方向与两边显隐）；不在（Z 轴、没发 spines 的轴）：退回只写 direction 的三档
  const modelSides =
    model && cur.axis !== 'z' ? sidesOfAxis(cur.axis).filter((sd) => model.sides[sd]) : []
  const zoned = !!model && !!applyPlan && modelSides.length > 0
  const choice: AxisTickChoice = zoned
    ? (axisChoice(model!, cur.axis as 'x' | 'y') ?? 'out')
    : (String(cur.read('direction') ?? 'out') as TickDirection)
  const choices: AxisTickChoice[] = zoned ? CHOICES : dirOptions
  const pickChoice = (v: AxisTickChoice) => {
    if (zoned) {
      const plan = axisChoicePlan(model!, cur.axis as 'x' | 'y', v)
      if (plan) applyPlan!(plan)
    } else if (v !== 'hidden') {
      cur.writeOnce('direction', v)
    }
  }

  return (
    <div className="flex flex-col gap-1.5" data-tick-card={cur.axis}>
      {axes.length > 1 && (
        /* 「X 刻度 / Y 刻度」是看哪一条轴的页，不是一个取值：下划线页签（`Tabs`）；
           下面的「方向」才是取值，走 `Segmented` */
        /* 与右栏自己的 tablist 同形：36 高、不画底线（打磨 E8——页内唯一一根横线） */
        <div className="flex h-9 items-center">
          <TabList label={tk('axisSwitch')}>
            {axes.map((a) => (
              <Tab
                key={a.axis}
                panelId={`tick-card-${a.axis}`}
                active={active === a.axis}
                onClick={() => setActive(a.axis)}
              >
                {tk(AXIS_TAB[a.axis])}
              </Tab>
            ))}
          </TabList>
        </div>
      )}

      {/* 页签对应的内容区：多轴时是 tabpanel（由当前页签命名），单轴时只是一个容器 */}
      <Body axis={active} tabbed={axes.length > 1}>
      {dirField && dirOptions.length > 0 && (
        /* `data-prop="direction"` 是问题面板的定位锚点（`tick-direction` 规则
           报的就是这个字段）：卡把通用行接管了，锚点也得跟着搬过来 */
        <div data-prop="direction" data-gid={cur.gid}>
          <Row
            label={labeledWithState(tk('direction'), cur.isOverridden('direction'))}
            labelWidth={labelWidth}
            status={cur.isOverridden('direction') ? <ResetChip label={tk('direction')} onReset={() => cur.reset('direction')} /> : undefined}
          >
            <Segmented
              className="min-w-0 flex-1"
              ariaLabel={tk('direction')}
              value={choice}
              onChange={pickChoice}
              items={choices.map((o) => ({
                value: o,
                icon: <DirectionGlyph axis={cur.axis} direction={o} />,
                tip: tk(`dir.${o}`),
                ariaLabel: tk(`dir.${o}`),
              }))}
            />
          </Row>
        </div>
      )}

      {/* 长度与宽度各一行，与其余数值行同一个骨架（标签列 + 贴着数字的框） */}
      {length && (
        <NumberRow
          item={{ label: tk('length'), field: length, prop: 'length' }}
          axis={cur}
          labelWidth={labelWidth}
        />
      )}
      {width && (
        <NumberRow
          item={{ label: tk('width'), field: width, prop: 'width' }}
          axis={cur}
          labelWidth={labelWidth}
        />
      )}
      {cur.has('mark_color') && (
        <MarkColorRow axis={cur} prop="mark_color" label={tk('markColor')} labelWidth={labelWidth} />
      )}

      {placement}

      {!hideMinor && <TickMinorBlock axis={cur} labelWidth={labelWidth} extra={minorExtra} />}
      </Body>
    </div>
  )
}

/**
 * 次刻度那一段：开关 + 长度 / 线宽 + 从属字段（方式 / 间距 / 格式）。
 * 卡里默认接在长宽后面；刻度组页用 `hideMinor` 把它挪进「小刻度」摘要行。
 * 这个轴一条次刻度能力都没有就整段不画（Z 轴）。
 */
export function TickMinorBlock({
  axis: cur,
  labelWidth = INSPECTOR_LABEL_W,
  extra,
}: {
  axis: TickAxisAdapter
  labelWidth?: RowLabelWidth
  extra?: ReactNode
}) {
  useTranslation('inspector')
  const minorLength = cur.fieldOf('minor_length')
  const minorWidth = cur.fieldOf('minor_width')
  const minorOn = cur.read('minor_visible') === true
  return (
    <>
      {cur.has('minor_visible') && (
        <div data-prop="minor_visible" data-gid={cur.gid}>
          <Row
            label={labeledWithState(tk('minor'), cur.isOverridden('minor_visible'))}
            labelWidth={labelWidth}
            status={cur.isOverridden('minor_visible') ? <ResetChip label={tk('minor')} onReset={() => cur.reset('minor_visible')} /> : undefined}
          >
            <Toggle
              checked={minorOn}
              onChange={(v) => cur.writeOnce('minor_visible', v)}
              aria-label={tk('minorAria', { axis: tk(AXIS_NAME[cur.axis]) })}
            />
          </Row>
        </div>
      )}
      {/* 次刻度自己的长度 / 线宽：主刻度那两条只动主刻度。**关着时收起**
          ——值虽然是「开了会是多少」，但此刻写了看不见；改过的照样显示。
          收不收由展示注册表的 visibleWhen 说（`cur.visible`），这里不另判 */}
      {minorLength && cur.visible('minor_length') && (
        <NumberRow
          item={{ label: tk('minorLength'), field: minorLength, prop: 'minor_length' }}
          axis={cur}
          labelWidth={labelWidth}
        />
      )}
      {minorWidth && cur.visible('minor_width') && (
        <NumberRow
          item={{ label: tk('minorWidth'), field: minorWidth, prop: 'minor_width' }}
          axis={cur}
          labelWidth={labelWidth}
        />
      )}
      {cur.has('minor_mark_color') && cur.visible('minor_mark_color') && (
        <MarkColorRow axis={cur} prop="minor_mark_color" label={tk('minorMarkColor')} labelWidth={labelWidth} />
      )}
      {extra}
    </>
  )
}

function MarkColorRow({ axis, prop, label, labelWidth }: {
  axis: TickAxisAdapter
  prop: 'mark_color' | 'minor_mark_color'
  label: string
  labelWidth: RowLabelWidth
}) {
  const changed = axis.isOverridden(prop)
  return (
    <div data-prop={prop} data-gid={axis.gid}>
      <Row label={labeledWithState(label, changed)} labelWidth={labelWidth}
        status={changed ? <ResetChip label={label} onReset={() => axis.reset(prop)} /> : undefined}>
        <ColorField
          ariaLabel={label}
          value={String(axis.read(prop))}
          onChange={(value) => {
            axis.beginGesture()
            axis.write(prop, value)
          }}
          onGestureEnd={axis.endGesture}
        />
      </Row>
    </div>
  )
}

function Body({ axis, tabbed, children }: { axis: TickAxis; tabbed: boolean; children: ReactNode }) {
  return tabbed ? (
    <TabPanel id={`tick-card-${axis}`} className="flex flex-col gap-1.5">
      {children}
    </TabPanel>
  ) : (
    <div className="flex flex-col gap-1.5">{children}</div>
  )
}

interface NumberItem {
  /** 完整名称：行首标签、无障碍名与重置芯片都用它 */
  label: string
  field: EditableField
  prop: string
}

/**
 * 一个数值字段占一行：标签在标签列、框在控件列，与 ElementInspector 里其余数值行
 * 同一个骨架（框只比数字大一圈，单位在框里）。
 *
 * 以前「长度 / 宽度」挤在一行——首项走行首标签、次项用内联小标签跟在框前——
 * 属性栏 320px 时次项折到下一行却仍从控件列起头，「宽度」悬在半空、框与上一行
 * 的框不对齐（2026-09-12 用户实测：躲过了裁切，但排版更怪了）。一行放不下就
 * 老老实实两行，标签回到标签列，什么宽度下都是同一个样子；那种「一行两个字段」
 * 的第二形态连同它的内联标签一起去掉。
 * 每个字段保留 `data-prop` / `data-gid` 锚点（问题面板定位用）、覆盖态与重置芯片。
 */
function NumberRow({
  item,
  axis,
  labelWidth,
}: {
  item: NumberItem
  axis: TickAxisAdapter
  labelWidth: RowLabelWidth
}) {
  const { label, field, prop } = item
  return (
    <div data-prop={prop} data-gid={axis.gid}>
      <Row label={labeledWithState(label, axis.isOverridden(prop))} labelWidth={labelWidth}
        status={axis.isOverridden(prop) ? <ResetChip label={label} onReset={() => axis.reset(prop)} /> : undefined}
      >
        <NumberField
          half
          dataProp={prop}
          ariaLabel={label}
          value={Number(axis.read(prop) ?? 0)}
          min={field.min}
          max={field.max}
          step={field.step ?? 0.1}
          precision={2}
          unit={field.unit}
          onChange={(v) => axis.write(prop, v)}
          onScrubStart={axis.beginGesture}
          onScrubEnd={axis.endGesture}
        />
      </Row>
    </div>
  )
}

/**
 * 方向按钮的图形：一小段轴 + 一根朝对应方向的刻度。
 * **不只靠文字**——「朝内 / 朝外 / 内外」三个词在中英文里都容易看混，
 * 而这件事本来就是图形化的。选中态由 Segmented 统一给（底色 + 字重）。
 */
function DirectionGlyph({ axis, direction }: { axis: TickAxis; direction: AxisTickChoice }) {
  // X 轴画一条横线（下边框），刻度上下伸；Y / Z 轴画一条竖线（左边框），刻度左右伸。
  // 「内」= 朝坐标框里，对下边框就是往上；轴线本身要够实，否则三档只差
  // 「短线在线的哪一侧」，在 18px 里根本分不出来（实测截图上确实分不出）。
  // 「隐藏」= 只有轴线、没有短线。
  const horizontal = axis === 'x'
  const L = 5
  const [t0, t1] = direction === 'in' ? [0, -L] : direction === 'inout' ? [-L, L] : [0, L]
  const marks =
    direction === 'hidden'
      ? []
      : [5, 9, 13].map((p) =>
          horizontal ? `M${p} ${9 + t0} L${p} ${9 + t1}` : `M${9 - t0} ${p} L${9 - t1} ${p}`,
        )
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden className="shrink-0">
      <path
        d={horizontal ? 'M2 9 H16' : 'M9 2 V16'}
        stroke="currentColor"
        strokeWidth="1.5"
        fill="none"
      />
      {marks.length > 0 && (
        <path
          d={marks.join(' ')}
          stroke="currentColor"
          strokeWidth="1.5"
          strokeOpacity="0.75"
          fill="none"
        />
      )}
    </svg>
  )
}
