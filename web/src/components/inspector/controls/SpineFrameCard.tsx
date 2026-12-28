import { isEdited } from '@/lib/overrideCounts'
import { useState, type ReactNode } from 'react'
import { ICON_SIZE } from '@/components/ui/Icon'
import { msg, t as translate } from '@/i18n'
import type { EditableField, ManifestElement } from '@/lib/api'
import { clearOverrides } from '@/store/actions'
import type { PanelObject } from '@/types/document'
import { Row, type RowLabelWidth } from '../../ui/Field'
import { ColorField, NumberField } from '../../ui/Input'
import { GroupToggle } from '../GroupToggle'
import { INSPECTOR_LABEL_W } from '../layout'
import { useElementWriter } from '../elementWrite'
import { propLabel } from '../roles/registry'
import { ModifiedDot, ResetChip, ResetPairChip } from './textRows'

/**
 * 子图边框：**默认四边联动，需要差异时再展开逐边**（审计 T12）。
 *
 * 引擎本来就有两档（`overrides.apply_spine_model`）：`spine_color` /
 * `spine_linewidth` 是「全部」，`spine_<side>_color` / `_linewidth` 是逐边覆盖，
 * 优先级 逐边 > 全部 > 脚本原样。修改前界面把十条字段平铺在「更多」里，
 * 用户要改一下边框粗细得先弄懂这十条的关系。
 *
 * 这里的两条纪律：
 *   * 联动那一行写「全部」；**若某边此刻有逐边覆盖，先把它清掉**——否则
 *     引擎按优先级仍画逐边那条，用户改了颜色那一边纹丝不动，而界面又什么都
 *     不说。清掉是一次独立的历史（「统一各边」），随后的取色是另一次；
 *   * 四边现值不一致（脚本本来就画得不一样、或用户逐边改过）时联动行显示
 *     「多个值」，逐边区自动展开且不许收起——一个宣称「作用于四边」的控件
 *     不能在四边并不相同时装作它们相同。
 *
 * 能力仍由 manifest 说了算：没有 `spine_<side>_color` 的边整行不画。
 */

const SIDES = ['top', 'right', 'bottom', 'left'] as const
type Side = (typeof SIDES)[number]
type Kind = 'color' | 'linewidth'

/** 卡承接的字段——子图页的通用列表要把它们让出来 */
export const SPINE_FRAME_PROPS = [
  'spine_color',
  'spine_linewidth',
  ...SIDES.flatMap((s) => [`spine_${s}_color`, `spine_${s}_linewidth`]),
] as const

const linked = (kind: Kind) => (kind === 'color' ? 'spine_color' : 'spine_linewidth')
const perSide = (side: Side, kind: Kind) => `spine_${side}_${kind}`

const ctl = (key: string, values?: Record<string, unknown>) =>
  translate(`control.${key}`, { ns: 'inspector', ...(values ?? {}) })

export function SpineFrameCard({
  panel,
  element,
  labelWidth = INSPECTOR_LABEL_W,
}: {
  panel: PanelObject
  /** 宿主子图（字段都在它身上） */
  element: ManifestElement
  labelWidth?: RowLabelWidth
}) {
  const w = useElementWriter(panel, element)
  const sides = SIDES.filter((s) => w.has(perSide(s, 'color')) || w.has(perSide(s, 'linewidth')))
  const hasLinked = w.has('spine_color') || w.has('spine_linewidth')
  const overridden = (prop: string) =>
    isEdited(panel, element.gid, prop)
  /** 列表里有没有这一条（取值与写入看它；`overridden` 只说「用户改过」） */
  const present = (prop: string) => panel.overrides.some((o) => o.gid === element.gid && o.prop === prop)

  /** 一种属性在四边上的现值；逐边覆盖优先、其次 manifest 的逐边值（显示用：页面值） */
  const sideValues = (kind: Kind) => sides.map((s) => w.read(perSide(s, kind)))
  /**
   * 四边是否一致：在**脚本值**上比。显示的线宽是两位小数的页面值，本来不同的两条边
   * （1.01 与 1.02 在 0.6 下都是 0.61）比页面值会被判成一样，逐边区就能收起来了
   */
  const sidesDiffer = (kind: Kind) => {
    const vs = sides.map((s) => String(w.readScript(perSide(s, kind))))
    return vs.some((v) => v !== vs[0])
  }
  const anySideOverridden = (kind: Kind) => sides.some((s) => overridden(perSide(s, kind)))

  /**
   * 联动行显示什么：用户改过「全部」就是那个值（逐边覆盖会在写入时被清掉，
   * 渲染回来四边必然相同）；否则看四边是否一致——不一致就是「多个值」。
   */
  const linkedState = (kind: Kind): { value: unknown; mixed: boolean } => {
    if (present(linked(kind))) return { value: w.read(linked(kind)), mixed: false }
    const vs = sideValues(kind)
    if (vs.length && !sidesDiffer(kind)) return { value: vs[0], mixed: false }
    return { value: vs[0] ?? w.read(linked(kind)), mixed: vs.length > 0 }
  }

  const differ = (['color', 'linewidth'] as Kind[]).some(
    (k) => sidesDiffer(k) || anySideOverridden(k),
  )
  const [openPref, setOpenPref] = useState(false)
  const open = openPref || differ

  /** 联动写入前先把逐边覆盖清掉（一次历史）；没有就什么都不做 */
  const unifySides = (kind: Kind) => {
    const targets = sides
      .filter((s) => present(perSide(s, kind)))
      .map((s) => ({ gid: element.gid, prop: perSide(s, kind) }))
    if (!targets.length) return
    clearOverrides(
      panel.id,
      msg('element.editProp', { label: propLabel(linked(kind), element.role) }, 'inspector'),
      targets,
      'remove',
    )
  }

  if (!hasLinked && !sides.length) return null

  const colorField = w.fieldOf('spine_color')
  const widthField = w.fieldOf('spine_linewidth')
  const color = linkedState('color')
  const width = linkedState('linewidth')
  const frameLabel = translate('element.groupFrame', { ns: 'inspector' })
  const linkedModified = overridden('spine_color') || overridden('spine_linewidth')

  return (
    /*
      一张带列头的小表收成一种行语法（2026-09-15 全面打磨 L11）：
      `边框 [■] [0.6 pt]`，逐边行同形。列头「颜色 / 线宽」删掉——色块与框内的 pt
      已经自说明；总行的标签也不再加粗（它是行标签，不是小标题）。
    */
    <div className="flex flex-col gap-1.5" data-spine-frame>
      {(colorField || widthField) && (
        <FrameRow
          side="all"
          labelWidth={labelWidth}
          // 上面的组头已经写着「边框」，这一行说的是四边一起改
          label={translate('element.spineAllSides', { ns: 'inspector' })}
          modified={linkedModified}
          color={
            colorField && (
              <div
                data-prop="spine_color"
                data-gid={element.gid}
                data-spine-mixed={color.mixed ? 'color' : undefined}
                className="flex shrink-0 items-center"
              >
                {/* 各边颜色不一致：色块自己说「多个值」（ColorField mixed），行尾不再补一句字 */}
                <ColorField
                  swatchOnly
                  ariaLabel={propLabel('spine_color', element.role)}
                  mixed={color.mixed}
                  value={String(color.value ?? '#000000')}
                  onChange={(v) => {
                    unifySides('color')
                    w.write('spine_color', v, true)
                  }}
                  onGestureEnd={w.endGesture}
                />
              </div>
            )
          }
          width={
            widthField && (
              <div
                data-prop="spine_linewidth"
                data-gid={element.gid}
                data-spine-mixed={width.mixed ? 'linewidth' : undefined}
                className="flex min-w-0 flex-1 items-center"
              >
                <NumberField
                  fill
                  dataProp="spine_linewidth"
                  ariaLabel={propLabel('spine_linewidth', element.role)}
                  value={Number(width.value ?? 0)}
                  mixed={width.mixed}
                  min={widthField.min}
                  max={widthField.max}
                  step={widthField.step ?? 0.1}
                  precision={2}
                  unit={widthField.unit}
                  onChange={(v) => {
                    unifySides('linewidth')
                    w.write('spine_linewidth', v)
                  }}
                  onScrubStart={() => w.beginGesture()}
                  onScrubEnd={w.endGesture}
                />
              </div>
            )
          }
          reset={
            linkedModified && (
              // 状态槽只有一格，但颜色与线宽是两条各自的 override：只改了一条就只清那一条，
              // 两条都改了给「恢复颜色 / 恢复线宽 / 两项都恢复」（Codex #829 P2；改版前是两颗钮）
              <ResetPairChip
                label={frameLabel}
                fields={(['spine_color', 'spine_linewidth'] as const)
                  .filter((p) => overridden(p))
                  .map((prop) => ({ prop, label: propLabel(prop, element.role) }))}
                onReset={(props, label) =>
                  clearOverrides(
                    panel.id,
                    msg('element.resetProp', { label }, 'inspector'),
                    // 联动写入时腾掉的原图逐边值一起找回来
                    props.flatMap((prop) => [
                      prop,
                      ...sides.map((s) => perSide(s, prop === 'spine_color' ? 'color' : 'linewidth'))
                        .filter((side) => !present(side)),
                    ]).map((prop) => ({ gid: element.gid, prop })),
                  )
                }
              />
            )
          }
        />
      )}

      {sides.length > 0 && (
        <GroupToggle
          open={open}
          onToggle={() => setOpenPref(!open)}
          // 四边不一致时不许收起：收起就是把「各边不同」藏起来
          disabled={differ}
          data-spine-per-side
          summary={differ ? ctl('spineSidesDiffer') : undefined}
        >
          {ctl('spinePerSide')}
        </GroupToggle>
      )}
      {sides.length > 0 &&
        open &&
        sides.map((side) => (
          <SideRow
            key={side}
            side={side}
            colorField={w.fieldOf(perSide(side, 'color'))}
            widthField={w.fieldOf(perSide(side, 'linewidth'))}
            read={w.read}
            write={w.write}
            beginGesture={() => w.beginGesture()}
            endGesture={w.endGesture}
            overridden={overridden}
            // 一行一颗重置：这一边的颜色与线宽一起回到脚本值，一条历史、一次渲染（Codex #829 P2）
            reset={(props, label) =>
              clearOverrides(
                panel.id,
                msg('element.resetProp', { label }, 'inspector'),
                props.map((prop) => ({ gid: element.gid, prop })),
              )
            }
            gid={element.gid}
            role={element.role}
            labelWidth={labelWidth}
          />
        ))}
    </div>
  )
}

/**
 * 边位示意：逐边只点亮那一条边。**四边联动那一行不画字形**——一个 1.2px 描边的
 * 空方框长得就是未勾选的复选框，首次用户会去点它（2026-09-12 critique）。
 *
 * 那一行连字形位也不占（2026-09-15 打磨 L11）：它是这一段的第一行，标签要与同页的
 * 「长度」「宽度」排在同一条竖线上；逐边行在「分别设置各边」之下，字形位带来的 18px
 * 缩进正好读作「这是上面那一行的细分」。
 */
function SideGlyph({ side }: { side: Side | 'all' }) {
  const edge: Record<Side, string> = {
    top: 'M3 3h12',
    right: 'M15 3v12',
    bottom: 'M3 15h12',
    left: 'M3 3v12',
  }
  if (side === 'all') return null
  return (
    <svg
      viewBox="0 0 18 18"
      width={ICON_SIZE.xs}
      height={ICON_SIZE.xs}
      fill="none"
      aria-hidden
      data-side-glyph={side}
      className="shrink-0"
    >
      <rect x="3" y="3" width="12" height="12" rx="0.6" stroke="var(--color-border-strong)" strokeWidth={1} />
      <path d={edge[side]} stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}

/** 边框的一行：标签列（边位字形 + 边名）+ 色块 + 线宽 + 还原，与全页同一条控件竖线 */
function FrameRow({
  side,
  label,
  modified,
  labelWidth,
  color,
  width,
  reset,
}: {
  side: Side | 'all'
  label: string
  modified: boolean
  labelWidth: RowLabelWidth
  color?: ReactNode
  width?: ReactNode
  reset?: ReactNode
}) {
  return (
    <Row
      labelWidth={labelWidth}
      // 恢复钮住在状态槽里（2026-10-07 行网格），色块与线宽各占半列
      status={reset || undefined}
      label={
        // 修改点悬挂在整个标签（字形 + 边名）左边 8px
        <span
          className="relative flex min-w-0 items-center gap-1.5"
          title={modified ? `${label} · ${translate('element.modified', { ns: 'inspector' })}` : label}
        >
          <ModifiedDot state={modified} />
          <SideGlyph side={side} />
          <span className="line-clamp-2 min-w-0 break-words">{label}</span>
          {modified && <span className="sr-only">{translate('element.modified', { ns: 'inspector' })}</span>}
        </span>
      }
    >
      {color}
      {width}
    </Row>
  )
}

function SideRow({
  side,
  colorField,
  widthField,
  read,
  write,
  beginGesture,
  endGesture,
  overridden,
  reset,
  gid,
  role,
  labelWidth,
}: {
  side: Side
  colorField?: EditableField
  widthField?: EditableField
  read: (prop: string) => unknown
  write: (prop: string, value: unknown, immediate?: boolean) => void
  beginGesture: () => void
  endGesture: () => void
  overridden: (prop: string) => boolean
  reset: (props: string[], label: string) => void
  gid: string
  role: string
  labelWidth: RowLabelWidth
}) {
  const colorProp = perSide(side, 'color')
  const widthProp = perSide(side, 'linewidth')
  const modified = overridden(colorProp) || overridden(widthProp)
  const sideName = translate(`tick.side.${side}`, { ns: 'inspector' })
  return (
    <FrameRow
      side={side}
      labelWidth={labelWidth}
      label={sideName}
      modified={modified}
      color={
        colorField && (
          <div data-prop={colorProp} data-gid={gid} className="flex shrink-0 items-center">
            <ColorField
              swatchOnly
              ariaLabel={`${sideName} ${propLabel(colorProp, role)}`}
              value={String(read(colorProp) ?? '#000000')}
              onChange={(v) => write(colorProp, v, true)}
              onGestureEnd={endGesture}
            />
          </div>
        )
      }
      width={
        widthField && (
          <NumberField
            fill
            // 逐边线宽的定位落点与颜色一样是 data-prop（issueFocus 认它）
            dataProp={widthProp}
            ariaLabel={propLabel(widthProp, role)}
            value={Number(read(widthProp) ?? 0)}
            min={widthField.min}
            max={widthField.max}
            step={widthField.step ?? 0.1}
            precision={2}
            unit={widthField.unit}
            onChange={(v) => write(widthProp, v)}
            onScrubStart={beginGesture}
            onScrubEnd={endGesture}
          />
        )
      }
      reset={
        modified && (
          <ResetChip
            label={sideName}
            onReset={() => reset([colorProp, widthProp].filter(overridden), sideName)}
          />
        )
      }
    />
  )
}
