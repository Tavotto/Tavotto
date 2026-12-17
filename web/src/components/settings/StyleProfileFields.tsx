import { memo, useMemo, useRef, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Bold, Italic, X } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { t as translate } from '@/i18n'
import type { Manifest } from '@/lib/api'
import { FIGURE_LINE_ROWS, FIGURE_TEXT_ROWS } from '@/lib/stylePanelModel'
import { CANVAS_TEXT_FAMILIES, styleIsItalic, weightIsBold, withMachineFamilies } from '@/lib/typography'
import { changeFigureFont, figureFontChoice } from '@/lib/figureFontChoice'
import { useRenderStore } from '@/store/renderStore'
import { cn } from '@/lib/utils'
import { fontFamilyOptionLabel, optionLabel } from '../inspector/roles/registry'
import { FontMissingHint, FontMissingTag, StyleToggle } from '../inspector/controls/textRows'
import { IconButton } from '../ui/Button'
import { FieldGroup, FormSection } from '../ui/FormSection'
import { NumberField } from '../ui/Input'
import { Select } from '../ui/Select'
import { clearPath, rawValueText, readPath, writePath } from './profilePath'
import { SettingRow, SettingValueRow } from './SettingRow'

/**
 * 设置 › 样式页的编辑区：**与左栏「样式」面板同一张行表**（`lib/stylePanelModel` 的
 * `FIGURE_TEXT_ROWS` / `FIGURE_LINE_ROWS`）。
 *
 * 面板 2026-09-26 起每行文字能改字体 + 字号 + 粗体 / 斜体、线条能改刻度方向 / 长度 / 线宽，
 * 这里当时只有八个数字框——同一份样式，在画布旁改得了的东西到样式库里反而改不了。行表
 * 从同一处派生：面板加一行，这里跟着多一行，不另抄一份角色 × 属性。
 *
 * 与面板的不同只有一处：这里编辑的是**样式本身**，不是一张图——
 *
 * * 每一格多一档「这份样式没管这一项」（未设置），且每一格都能单独回到它：数字框清空、字体下拉
 *   顶上的「未设置」、粗 / 斜体的三态循环；行尾的 × 把整行清回这一档。粗 / 斜体是三态：未设置 → 开（`bold`）→ 显式关（`normal`：「一律不加粗」
 *   也是一种规定，与「不管」不是一回事）→ 回到未设置。
 * * 字体的选项没有 manifest 可问：通用三族 + 每一张已渲染的图里引擎报过的首选项与本机字体
 *   （`font_families`，逐张并，`figureFamilyOptions`）+ 样式里已经写着的那个名字（不认识也照样显示，
 *   不替用户换掉）；哪个运行时都画不出来的（`options_unavailable`）标「未安装」。画布标注是画布文字的
 *   闭集 `CANVAS_TEXT_FAMILIES`。
 * * 形状跟着数据走：图内那几行写 `element.<role>.<prop>`（`weight` / `style` 是 `bold` /
 *   `italic` / `normal`），画布标注写 `annotation.{fontFamily,sizePt,bold,italic}`（boolean），
 *   与 `StyleProfileData` / `styleBinding.editBoundStyle` 写出来的同一种形状。
 */

const st = (key: string, values?: Record<string, unknown>) =>
  translate(`profiles.${key}`, { ns: 'dialogs', ...(values ?? {}) })
const sp = (key: string, values?: Record<string, unknown>) =>
  translate(`stylePanel.${key}`, { ns: 'workspace', ...(values ?? {}) })

/** 行名写成字面量表：模板拼出来的键死键门禁看不见。面板有的行用面板那一份字 */
const ROW_LABEL: Record<string, () => string> = {
  title: () => sp('row.title'),
  axis_label: () => sp('row.axisLabel'),
  ticks: () => sp('row.ticks'),
  legend: () => sp('row.legend'),
  text: () => st('row.text'),
  annotation: () => sp('row.annotation'),
  dataLine: () => sp('row.dataLine'),
  frame: () => sp('row.frame'),
  tickDirection: () => sp('row.tickDirection'),
  tickLength: () => sp('row.tickLength'),
  tickWidth: () => sp('row.tickWidth'),
}

/** 一行文字：各格在样式内容里的点分路径；没有的格不摆 */
interface TextRowSpec {
  id: string
  /** `annotation` 的粗 / 斜体是 boolean，图内的是 `weight` / `style` 的取值 */
  kind: 'element' | 'annotation'
  family: string
  size: string
  weight: string | null
  style: string | null
}

export const STYLE_TEXT_ROWS: readonly TextRowSpec[] = [
  ...FIGURE_TEXT_ROWS.map((r) => ({
    id: r.id,
    kind: 'element' as const,
    family: `element.${r.familyRole}.fontfamily`,
    size: `element.${r.sizeRole}.fontsize`,
    weight: r.faceRole ? `element.${r.faceRole}.weight` : null,
    style: r.faceRole ? `element.${r.faceRole}.style` : null,
  })),
  // 其余图内文字（`text` 角色；应用时只落在 `text` 角色上，示例图里没有它的一笔）：面板上没有这一行——
  // 它不是一张图上的某一类字——但样式页一直管着它的字号
  {
    id: 'text',
    kind: 'element',
    family: 'element.text.fontfamily',
    size: 'element.text.fontsize',
    weight: 'element.text.weight',
    style: 'element.text.style',
  },
  {
    id: 'annotation',
    kind: 'annotation',
    family: 'annotation.fontFamily',
    size: 'annotation.sizePt',
    weight: 'annotation.bold',
    style: 'annotation.italic',
  },
]

/** 数字格的值域与步长（按属性；与面板的步长同一档：字号 0.5、线宽类 0.05） */
export const NUMBER_SPEC: Record<string, { min: number; max: number; step: number }> = {
  fontsize: { min: 3, max: 200, step: 0.5 },
  sizePt: { min: 3, max: 200, step: 0.5 },
  linewidth: { min: 0.1, max: 10, step: 0.05 },
  spine_linewidth: { min: 0.1, max: 10, step: 0.05 },
  length: { min: 0, max: 20, step: 0.5 },
  width: { min: 0.1, max: 10, step: 0.05 },
}

/** 刻度方向的取值（引擎 `ticks.direction` 的选项） */
const TICK_DIRECTIONS = ['out', 'in', 'inout'] as const

export const STYLE_LINE_ROWS = FIGURE_LINE_ROWS.map((r) => ({
  id: r.id,
  path: `element.${r.role}.${r.prop}`,
  prop: r.prop,
}))

const GENERIC_FAMILIES = ['serif', 'sans-serif', 'monospace']

const leaf = (path: string) => path.slice(path.lastIndexOf('.') + 1)

/**
 * 粗 / 斜体格读出来的状态。`on`：`null` = 这份样式没管；`raw`：样式里写着的是**非规范值**时的原值
 * （从图里提取的样式可能是 `oblique`、`semibold`、`600`——引擎与后端都原样保留），规范值时为 null。
 * 非规范值按与引擎同一口径归一来显示（`weightIsBold` ≥ 600、`styleIsItalic` 非 normal），但不改写它。
 */
interface FaceRead {
  on: boolean | null
  raw: string | null
}

function readFace(kind: TextRowSpec['kind'], which: 'weight' | 'style', value: unknown): FaceRead {
  if (value === undefined || value === null) return { on: null, raw: null }
  if (kind === 'annotation') {
    if (typeof value === 'boolean') return { on: value, raw: null }
    // 画布标注存 boolean；导入的样式里写着别的（`"bold"`、`1`）时同样按非规范值对待，不塌成「关」
    return { on: which === 'weight' ? weightIsBold(value) : styleIsItalic(value), raw: String(value) }
  }
  const canonOn = which === 'weight' ? 'bold' : 'italic'
  if (value === canonOn) return { on: true, raw: null }
  if (value === 'normal') return { on: false, raw: null }
  return { on: which === 'weight' ? weightIsBold(value) : styleIsItalic(value), raw: String(value) }
}

const faceValue = (kind: TextRowSpec['kind'], which: 'weight' | 'style', on: boolean): unknown =>
  kind === 'annotation' ? on : on ? (which === 'weight' ? 'bold' : 'italic') : 'normal'

/** 图内字体下拉的选项，与其中**哪一个运行时都画不出来**的那几个（`options_unavailable`） */
export interface FigureFamilies {
  options: string[]
  unavailable: string[]
  latinOnly?: string[]
  names?: Record<string, string>
  /**
   * **每一张**图的运行时都报了完整的本机表（`font_families`）：这时**不在选项里**的名字就是哪个
   * 看得到的运行时都没有的字体，样式里写着它（没有哪张图正在用）也标「未安装」。只要有一个老引擎
   * 不报本机表，它装了什么就不知道，不标——免得把装了的字体误报成没装（Codex #703）
   */
  machineKnown: boolean
}

/**
 * 图内字体下拉的选项：通用三族 + **每一张**已渲染的图里引擎报过的首选项与本机族。
 *
 * 逐张并、不挑「第一张带本机表的」：连着不报 `font_families` 的老引擎时，后面几张图的首选项
 * 不能被第一张挡掉；几个 runtime 各报各的本机表时，选项也不能随渲染先后变（Codex #703）。
 * 每张图的首选项与本机表怎么并，走唯一的并表出处 `withMachineFamilies`；图按键排序再并，
 * 先后次序与渲染顺序无关。
 *
 * 不可用标记跟着并（Codex #703）：引擎把脚本写死、本机没装的字体也放进 `options`（下拉得显示
 * 当前值），同时列进 `options_unavailable`——属性页据此标「未安装」。样式是给**所有**图用的，
 * 所以口径是「**任一**运行时画得出就不算不可用」：一张图的运行时画得出（本机表里有、或在它的
 * 选项里且没被标不可用），这个名字就是一个真实可选的字体；只有报过它的运行时全都画不出，才标。
 */
export function figureFamilyOptions(manifests: Record<string, Manifest | null | undefined>): FigureFamilies {
  const out = new Set<string>(GENERIC_FAMILIES)
  const missing = new Set<string>()
  let allKnown = true
  let seen = false
  let latinOnly: Set<string> | null = null
  const renderable = new Set<string>(GENERIC_FAMILIES)
  const names: Record<string, string> = {}
  for (const key of Object.keys(manifests).sort()) {
    const manifest = manifests[key]
    if (!manifest) continue
    const safe = new Set(manifest.font_latin_only_families ?? [])
    if (latinOnly === null) latinOnly = safe
    else for (const v of latinOnly as Set<string>) if (!safe.has(v)) latinOnly.delete(v)
    for (const [family, display] of Object.entries(manifest.font_family_names ?? {})) names[family] ??= display
    // 每一个看得到的运行时都报了完整本机表才算已知：混着一个老运行时，它装了什么不知道（Codex #703）
    if (!manifest.font_families?.length) allKnown = false
    seen = true
    const preferred = new Set<string>()
    const unavailable = new Set<string>()
    for (const e of manifest.elements) {
      for (const f of e.editable) {
        if (f.prop !== 'fontfamily') continue
        for (const o of f.options ?? []) preferred.add(o)
        for (const o of f.options_unavailable ?? []) unavailable.add(o)
      }
    }
    // 本机表里有的名字算画得出：由 `withMachineFamilies` 从不可用里撤掉（与属性页同一口径）
    const field = withMachineFamilies(
      { prop: 'fontfamily', options: [...preferred], options_unavailable: [...unavailable] },
      manifest.font_families,
    )
    const stillMissing = new Set(field?.options_unavailable ?? [])
    for (const o of field?.options ?? []) {
      out.add(o)
      if (stillMissing.has(o)) missing.add(o)
      else renderable.add(o)
    }
  }
  return { latinOnly: [...(latinOnly ?? [])], options: [...out], unavailable: [...missing].filter((o) => !renderable.has(o)).sort(), machineKnown: seen && allKnown,
    ...(Object.keys(names).length ? { names } : {}) }
}

const sameList = (a: readonly string[], b: readonly string[]) =>
  a.length === b.length && a.every((v, i) => v === b[i])

/**
 * 图内字体选项，**内容没变就交回同一个对象**：渲染态每次更新（进度、状态、别的图换了 SVG）都换一个
 * 新的 `byKey`，manifest 与本机表却没变——按 `byKey` 的引用 memo 会每次交出新数组，`FamilySelect`
 * 按引用比较选项，于是五个字体下拉各把几百个 Radix 项重建一遍（Codex #703）。并表照算（逐张并
 * 几百个名字，比重建下拉便宜得多），交出去之前按内容与上一份比——**选项与不可用标记两样都比**，
 * 只改了标记也得换新的——一样就沿用上一份。
 */
export function useFigureFamilies(): FigureFamilies {
  const byKey = useRenderStore((s) => s.byKey)
  const last = useRef<FigureFamilies | null>(null)
  return useMemo(() => {
    const next = figureFamilyOptions(Object.fromEntries(Object.entries(byKey).map(([k, r]) => [k, r.manifest])))
    const prev = last.current
    if (
      prev &&
      prev.machineKnown === next.machineKnown &&
      JSON.stringify(prev.names ?? {}) === JSON.stringify(next.names ?? {}) &&
      sameList(prev.latinOnly ?? [], next.latinOnly ?? []) &&
      sameList(prev.options, next.options) &&
      sameList(prev.unavailable, next.unavailable)
    )
      return prev
    last.current = next
    return next
  }, [byKey])
}

const CANVAS_FAMILIES: FigureFamilies = { options: [...CANVAS_TEXT_FAMILIES], unavailable: [], machineKnown: false }

export function StyleProfileFields({
  draft,
  editable,
  onChange,
}: {
  draft: Record<string, unknown>
  editable: boolean
  /**
   * 交出一次修改（这里不持有状态）。**给的是函数不是结果**：字体下拉按数据 memo，跳过重画时
   * 它手里的回调是上一次渲染的——回调里要是捏着当时的草稿，改字体会把之后改过的字号冲掉
   */
  onChange: (update: (draft: Record<string, unknown>) => Record<string, unknown>) => void
}) {
  useTranslation(['dialogs', 'workspace', 'inspector'])
  const figureFamilies = useFigureFamilies()
  const set = (path: string, value: unknown) => onChange((d) => writePath(d, path, value))
  const clear = (paths: (string | null)[]) =>
    onChange((d) => paths.reduce<Record<string, unknown>>((acc, p) => (p ? clearPath(acc, p) : acc), d))
  const font = (path: string, part: 'primary' | 'fallback', value: string | null) =>
    onChange((d) => {
      const next = changeFigureFont(readPath(d, path), part, value)
      return next === null ? clearPath(d, path) : writePath(d, path, next)
    })

  // 两组直接成为页面内容列的子项（分组之间 24 由外壳给），不再自己包一层 gap
  return (
    <>
      {/* 文字是一张按列对齐的表（2026-12-17 用户：「Times · 9 pt · 粗体」拼成一串、各行长短不一很难读；编辑态各控件零散不齐）：
          只读与编辑同一副列——英文字体 / 中文字体 / 字号 / 字重 / 字形，列头一行 */}
      <StyleFieldGroup group="text">
        <TextTableHead editable={editable} />
        {STYLE_TEXT_ROWS.map((row) =>
          editable ? (
            <TextRowEditor
              key={row.id}
              row={row}
              draft={draft}
              families={row.kind === 'annotation' ? CANVAS_FAMILIES : figureFamilies}
              onSet={set}
              onClear={clear}
              onFont={font}
            />
          ) : (
            <TextSummaryRow key={row.id} row={row} draft={draft} />
          ),
        )}
      </StyleFieldGroup>
      <StyleFieldGroup group="lines">
        {STYLE_LINE_ROWS.map((row) =>
          editable ? (
            <LineRowEditor key={row.id} row={row} draft={draft} onSet={set} onClear={clear} />
          ) : (
            <SettingValueRow key={row.id} data-style-row={row.id} label={ROW_LABEL[row.id]()} value={lineSummary(row, draft)} />
          ),
        )}
      </StyleFieldGroup>
    </>
  )
}

/**
 * 一组：`FormSection`（组名）+ `FieldGroup`（12 圆角的组底、行间内缩分隔线）——与规范页同一种分组，
 * 组名留在 `data-field-group`（2026-10-07 设计审计 §9.1：此前是一条 type-section 小标题 + 裸行）。
 */
function StyleFieldGroup({ group, children }: { group: 'text' | 'lines'; children: ReactNode }) {
  return (
    <FormSection title={st(`group.${group}`)}>
      <FieldGroup data-field-group={group}>{children}</FieldGroup>
    </FormSection>
  )
}

function TextRowEditor({
  row,
  draft,
  families,
  onSet,
  onClear,
  onFont,
}: {
  row: TextRowSpec
  draft: Record<string, unknown>
  families: FigureFamilies
  onSet: (path: string, value: unknown) => void
  onClear: (paths: (string | null)[]) => void
  onFont: (path: string, part: 'primary' | 'fallback', value: string | null) => void
}) {
  const label = ROW_LABEL[row.id]()
  const family = readPath(draft, row.family)
  const choice = row.kind === 'element' ? figureFontChoice(family) : null
  const primaryFamily = choice ? choice.primary : family
  const size = readPath(draft, row.size)
  const weight = row.weight ? readFace(row.kind, 'weight', readPath(draft, row.weight)) : null
  const style = row.style ? readFace(row.kind, 'style', readPath(draft, row.style)) : null
  const paths = [row.family, row.size, row.weight, row.style]
  const anySet = paths.some((p) => p && readPath(draft, p) !== undefined)
  const range = NUMBER_SPEC[leaf(row.size)]
  const sizeSet = typeof size === 'number' && Number.isFinite(size)
  // 每一格都能单独回到「未设置」（Codex #703）：行尾 × 清整行会连带删掉别的格——删掉的若是
  // 控件造不回来的值（`semibold`、认不出的字体名），就丢了。样式里写着控件认不出的值（字号是
  // `large`、字体是一串候选）时照原值显示、不当成没设
  const sizeRaw = size !== undefined && !sizeSet ? rawText(size) : null
  const familyRaw = primaryFamily != null && !(typeof primaryFamily === 'string' && primaryFamily) ? rawText(primaryFamily) : null
  // 粗 / 斜体三态：未设置（应用时保留图里原样）→ 开 → 显式关（应用时一律去掉：图内写 `normal`、
  // 画布标注写 false）→ 回到未设置。「关」与「未设置」应用起来不是一回事，所以看得出来：未设置用
  // 与面板「多个值」同一副第三态视觉（按钮下一道短横、`aria-pressed="mixed"`），名字换成「未设置」。
  // 非规范值（`oblique` / `semibold` / `600`…）按归一后的开 / 关显示，悬停说出原值；不点就原样留着，
  // 点一下按它**显示的**那一态往下走（显示为开 → 显式关；显示为关 → 开），按下去看得见变化
  const face = (which: 'weight' | 'style', path: string | null, f: FaceRead | null) => {
    if (!path || !f) return null
    const { on, raw } = f
    const hintKey = raw !== null ? (on ? 'otherOn' : 'otherOff') : on === null ? 'unset' : on ? 'on' : 'off'
    return (
      <span className="contents" data-style-face={`${row.id}.${which}`}>
        <StyleToggle
          state={on === null ? 'mixed' : on ? 'on' : 'off'}
          mixedText={st('unset')}
          label={sp(which === 'weight' ? 'boldOf' : 'italicOf', { row: label })}
          hint={st(`faceHint.${which}.${hintKey}`, { value: raw ?? '' })}
          onClick={() =>
            on === false && raw === null ? onClear([path]) : onSet(path, faceValue(row.kind, which, !on))
          }
        >
          {which === 'weight' ? <Bold size={ICON_SIZE.sm} /> : <Italic size={ICON_SIZE.sm} />}
        </StyleToggle>
      </span>
    )
  }
  const shadowed =
    choice && (typeof primaryFamily !== 'string' || !families.latinOnly?.includes(primaryFamily))
      ? translate('textBar.cjkFallbackShadowed', { ns: 'inspector' })
      : undefined
  return (
    <div data-style-row={row.id} data-style-table-row className={cn(TEXT_GRID, TEXT_COLS_EDIT, '@max-[560px]:py-2')}>
      <span className={cn('min-w-0 truncate text-base text-ink', TEXT_WIDE_CELL)} title={label}>
        {label}
      </span>
      <div data-style-cell={`${row.id}.family`} className={cn('min-w-0', TEXT_WIDE_CELL)}>
        <FamilySelect
          label={sp('familyOf', { row: label })}
          value={familyRaw !== null ? RAW_FAMILY : typeof primaryFamily === 'string' ? primaryFamily : ''}
          rawLabel={familyRaw}
          families={families}
          allowed={choice && row.kind === 'element' ? families.latinOnly ?? [] : undefined}
          onChange={(v) => row.kind === 'element'
            ? v !== RAW_FAMILY && onFont(row.family, 'primary', v === UNSET_FAMILY ? null : v)
            : v === UNSET_FAMILY ? onClear([row.family]) : v !== RAW_FAMILY && onSet(row.family, v)}
        />
      </div>
      {/* 中文字体一格：画布标注没有这一项（它用的是界面字体），格子空着，列照样对齐。
          英文字体自带中文字形时这一格不起作用：原因放悬停（此前是格子后面一颗 ⓘ，把这一行挤得比别的行短） */}
      <div data-style-cell={`${row.id}.fallback`} className="min-w-0" title={shadowed}>
        {row.kind === 'element' && (
          <>
            <Select
              className="w-full min-w-0"
              ariaLabel={translate('textBar.cjkFallback', { ns: 'inspector' })}
              value={choice?.fallback ?? '__auto__'}
              onChange={(v) => onFont(row.family, 'fallback', v === '__auto__' ? null : v)}
              options={[
                { value: '__auto__', label: translate('textBar.cjkFallbackAuto', { ns: 'inspector' }) },
                ...withCurrent(families.options, choice?.fallback ?? '').map((v) => ({ value: v, label: fontFamilyOptionLabel(v, families.names, families.options) })),
              ]}
            />
            {shadowed && <span className="sr-only">{shadowed}</span>}
            {choice && families.machineKnown && !families.options.includes(choice.fallback) && <FontMissingHint />}
          </>
        )}
      </div>
      <div data-style-cell={`${row.id}.size`} className="min-w-0">
        <NumberField
          value={sizeSet ? (size as number) : range.min}
          mixed={!sizeSet}
          mixedPlaceholder={sizeRaw ?? st('unset')}
          min={range.min}
          max={range.max}
          step={range.step}
          precision={2}
          unit="pt"
          fill
          ariaLabel={sp('sizeOf', { row: label })}
          className="w-full"
          onChange={(v) => onSet(row.size, v)}
          onClear={size !== undefined ? () => onClear([row.size]) : undefined}
        />
      </div>
      <span className="flex justify-center">{face('weight', row.weight, weight)}</span>
      <span className="flex justify-center">{face('style', row.style, style)}</span>
      <span className="flex justify-center">
        {anySet && <ClearButton label={st('clearRow', { row: label })} onClick={() => onClear(paths)} />}
      </span>
    </div>
  )
}

/**
 * 文字表的列（只读与编辑同一副：行名 / 英文字体 / 中文字体 / 字号 / 字重 / 字形；编辑态多一列行尾 ×）。
 * 行名列定宽，两列字体按比例分剩下的宽度，数字与开关列定宽——每一行的同一项都在同一条竖线上
 */
const TEXT_GRID = 'grid min-h-8 items-center gap-x-3 @max-[560px]:gap-y-1.5'
// 组宽（`FieldGroup` 是 @container）不足 560 时换成两行：名字与英文字体各占一整行，中文字体与字号 / B / I / × 排第三行
// （设置窗收窄或缩放到 350–400 CSS px 时，七列的定宽轨道就要 316px，字体两列会被挤没、行尾控件越出被裁，Codex #3065 P2）
const TEXT_COLS_EDIT =
  'grid-cols-[4.5rem_minmax(0,1.25fr)_minmax(0,1fr)_5.5rem_1.75rem_1.75rem_1.75rem] @max-[560px]:grid-cols-[minmax(0,1fr)_5.5rem_1.75rem_1.75rem_1.75rem]'
const TEXT_COLS_READ =
  'grid-cols-[4.5rem_minmax(0,1.25fr)_minmax(0,1fr)_4rem_3.5rem_3.5rem] @max-[560px]:grid-cols-[minmax(0,1fr)_4rem_3.5rem_3.5rem]'
/** 窄时独占一行的格：名字、英文字体 */
const TEXT_WIDE_CELL = '@max-[560px]:col-span-full'

/** 列头：一行小字，与下面的格子同一副列 */
function TextTableHead({ editable }: { editable: boolean }) {
  const head = (key: string) => <span className="min-w-0 truncate">{st(`col.${key}`)}</span>
  return (
    <div
      aria-hidden
      data-style-table-head
      // 窄时两行排法与列头对不上：列头收起，各格的值 / 控件自带可达名
      className={cn(TEXT_GRID, editable ? TEXT_COLS_EDIT : TEXT_COLS_READ, 'min-h-0 !pb-0 type-meta text-ink-3 @max-[560px]:hidden')}
    >
      <span />
      {head('latin')}
      {head('cjk')}
      {head('size')}
      <span className={cn('truncate', editable && 'text-center')}>{st('col.weight')}</span>
      <span className={cn('truncate', editable && 'text-center')}>{st('col.style')}</span>
      {editable && <span />}
    </div>
  )
}

/** 只读的一行：每一格一个值，没管的格是一道淡灰短横（整行都没管时同样是一行短横，不另说「未设置」） */
function TextSummaryRow({ row, draft }: { row: TextRowSpec; draft: Record<string, unknown> }) {
  const label = ROW_LABEL[row.id]()
  const c = textCells(row, draft)
  const cell = (v: string | null, key: string, extra?: string) => (
    <span key={key} className={cn('min-w-0 truncate tabular-nums', v ? 'text-ink-2' : 'text-ink-faint', extra)} title={v ?? undefined}>
      {v ?? '—'}
    </span>
  )
  return (
    <div
      data-style-row={row.id}
      data-summary-row
      role="group"
      aria-label={`${label}：${textSummary(row, draft)}`}
      className={cn(TEXT_GRID, TEXT_COLS_READ, 'text-sm')}
    >
      <span className={cn('min-w-0 truncate text-base text-ink', TEXT_WIDE_CELL)} title={label}>
        {label}
      </span>
      {cell(c.latin, 'latin', TEXT_WIDE_CELL)}
      {/* 没设中文字体 = 自动（与编辑态下拉的「自动」同一个词） */}
      {row.kind === 'element' ? cell(c.cjk ?? translate('textBar.cjkFallbackAuto', { ns: 'inspector' }), 'cjk') : <span />}
      {cell(c.size, 'size')}
      {cell(c.weight, 'weight')}
      {cell(c.style, 'style')}
    </div>
  )
}

function LineRowEditor({
  row,
  draft,
  onSet,
  onClear,
}: {
  row: (typeof STYLE_LINE_ROWS)[number]
  draft: Record<string, unknown>
  onSet: (path: string, value: unknown) => void
  onClear: (paths: (string | null)[]) => void
}) {
  const label = ROW_LABEL[row.id]()
  const raw = readPath(draft, row.path)
  const isSet = raw !== undefined
  // 控件认不出的值（线宽写成 `"thin"`、方向写成数字…）照原值显示、不说成「未设置」，与文字行同一条
  const num = typeof raw === 'number' && Number.isFinite(raw)
  const dirKnown = typeof raw === 'string' && raw !== ''
  return (
    <SettingRow label={label} density="compact" data-style-row={row.id}>
      {/* 与文字行同一副格子：控件从控件列左缘起排（与上面的字号框同一条竖线），× 在右缘；
          × 出现 / 消失时控件不左右跳 */}
      <div className="flex w-[var(--setting-control)] min-w-0 items-center gap-1">
        <div data-style-cell={row.id} className="contents">
          {row.prop === 'direction' ? (
            <Select
              className="w-28"
              ariaLabel={label}
              value={dirKnown ? (raw as string) : isSet ? RAW_VALUE : ''}
              placeholder={st('unset')}
              onChange={(v) => v !== RAW_VALUE && onSet(row.path, v)}
              options={[
                ...(isSet && !dirKnown ? [{ value: RAW_VALUE, label: rawText(raw) }] : []),
                ...withCurrent(TICK_DIRECTIONS, dirKnown ? (raw as string) : '').map((o) => ({
                  value: o,
                  label: optionLabel('direction', o),
                })),
              ]}
            />
          ) : (
            <NumberField
              value={num ? (raw as number) : NUMBER_SPEC[row.prop].min}
              mixed={!num}
              mixedPlaceholder={isSet && !num ? rawText(raw) : st('unset')}
              min={NUMBER_SPEC[row.prop].min}
              max={NUMBER_SPEC[row.prop].max}
              step={NUMBER_SPEC[row.prop].step}
              precision={2}
              unit="pt"
              fill
              ariaLabel={label}
              className="w-28"
              onChange={(v) => onSet(row.path, v)}
              onClear={isSet ? () => onClear([row.path]) : undefined}
            />
          )}
        </div>
        {isSet && <ClearButton label={st('clearField', { field: label })} onClick={() => onClear([row.path])} />}
      </div>
    </SettingRow>
  )
}

function ClearButton({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <IconButton iconSize="sm" className="ml-auto shrink-0" label={label} onClick={onClick}>
      <X size={ICON_SIZE.sm} aria-hidden className="text-ink-3" />
    </IconButton>
  )
}

const rawText = rawValueText

/** 字体下拉里的两个非字体项：「未设置」（选了删掉这个键）与「样式里原来写着的那个认不出的值」 */
const UNSET_FAMILY = '\u0000unset'
const RAW_FAMILY = '\u0000raw'
/** 下拉里「样式里原来写着的那个认不出的值」（线条行的方向同一个办法） */
const RAW_VALUE = RAW_FAMILY

/** 当前值不在选项里（样式里写着一个本机没有的族）时照样列出来：替用户换掉是最坏的处置 */
const withCurrent = (options: readonly string[], current: string): string[] =>
  current && !options.includes(current) ? [current, ...options] : [...options]

/**
 * 字体下拉。选项常有几百项（本机字体），Radix Select 收起时也把全部 item 渲一遍——按数据
 * 比较，值与选项没变就不重画（与属性页 `FontFamilyRow` 同一个理由），改字号时不拖着字体下拉重建。
 * 哪一个运行时都画不出来的字体（`unavailable`）照样列出、名字不换，标记与当前值下的 warning
 * 用属性页同一副（`FontMissingTag` / `FontMissingHint`）。
 */
const FamilySelect = memo(
  function FamilySelect({
    label,
    value,
    rawLabel,
    families,
    allowed,
    onChange,
  }: {
    label: string
    /** 字体名；`''` = 未设置；`RAW_FAMILY` = 样式里写着认不出的值（`rawLabel` 说它是什么） */
    value: string
    rawLabel: string | null
    /** 选项与不可用标记是一个对象（`useFigureFamilies` 内容没变时引用不变）：按它一次比完 */
    families: FigureFamilies
    allowed?: readonly string[]
    /** 选到「未设置」时交出 `UNSET_FAMILY` */
    onChange: (v: string) => void
  }) {
    const missing = new Set(families.unavailable)
    const current = value === RAW_FAMILY ? '' : value
    // 样式里写着、却没有哪张图请求过的名字（`withCurrent` 补进来的那个）：运行时的本机表已知时，
    // 它不在任何一份里 = 哪儿都画不出，与图报的不可用同样标
    if (current && families.machineKnown && !families.options.includes(current)) missing.add(current)
    const fonts = withCurrent(allowed ? families.options.filter((v) => allowed.includes(v)) : families.options, current)
    return (
      <div className="flex min-w-0 flex-1 flex-col">
        {/* 列方向的容器里不许 flex-1（基准 0 会把下拉压矮，曾让「英文字体」比「中文字体」矮一截） */}
        <Select
          className="w-full min-w-0"
          ariaLabel={label}
          value={value}
          placeholder={st('unset')}
          onChange={onChange}
          options={[
            // 顶上一项「未设置」：这一格单独回到没设置（没设置时它就是占位，不再列一遍）
            ...(value ? [{ value: UNSET_FAMILY, label: <span className="text-ink-3">{st('unset')}</span> }] : []),
            ...(value === RAW_FAMILY && rawLabel !== null ? [{ value: RAW_FAMILY, label: rawLabel }] : []),
            ...fonts.map((o) => ({
              value: o,
              label: (
                <span>
                  {fontFamilyOptionLabel(o, families.names, fonts)}
                  {missing.has(o) && <FontMissingTag />}
                </span>
              ),
            })),
          ]}
        />
        {missing.has(value) && <FontMissingHint />}
      </div>
    )
  },
  (a, b) => a.value === b.value && a.rawLabel === b.rawLabel && a.label === b.label && a.families === b.families && a.allowed === b.allowed,
)

/* --------------------------------- 只读摘要 -------------------------------- */

const ptText = (v: unknown): string | null =>
  typeof v === 'number' && Number.isFinite(v) ? `${v} pt` : null

/** 只读表里一行的各格（没管的格是 null）；认不出的值照原值说（与编辑态同一条：不当成没设） */
export function textCells(row: TextRowSpec, draft: Record<string, unknown>) {
  const family = readPath(draft, row.family)
  const choice = figureFontChoice(family)
  const primary = choice ? choice.primary : family
  const size = readPath(draft, row.size)
  const weight = row.weight ? readFace(row.kind, 'weight', readPath(draft, row.weight)) : null
  const style = row.style ? readFace(row.kind, 'style', readPath(draft, row.style)) : null
  return {
    latin: typeof primary === 'string' && primary ? optionLabel('fontfamily', primary) : primary != null ? rawText(primary) : null,
    cjk: choice ? optionLabel('fontfamily', choice.fallback) : null,
    size: ptText(size) ?? (size !== undefined ? rawText(size) : null),
    weight:
      weight?.raw != null ? optionLabel('weight', weight.raw) : weight && weight.on !== null ? st(weight.on ? 'face.bold' : 'face.regular') : null,
    style:
      style?.raw != null ? optionLabel('style', style.raw) : style && style.on !== null ? st(style.on ? 'face.italic' : 'face.upright') : null,
  }
}

/** 一行文字在只读摘要里的读法：「Arial · 9 pt · 粗体」；一项都没管就是「未设置」 */
export function textSummary(row: TextRowSpec, draft: Record<string, unknown>): string {
  const family = readPath(draft, row.family)
  const choice = figureFontChoice(family)
  const primary = choice ? choice.primary : family
  const size = readPath(draft, row.size)
  // 认不出的值照原值说（与编辑态同一条：不当成没设）
  const parts = [
    typeof primary === 'string' && primary ? optionLabel('fontfamily', primary) : primary != null ? rawText(primary) : null,
    choice ? optionLabel('fontfamily', choice.fallback) : null,
    ptText(size) ?? (size !== undefined ? rawText(size) : null),
  ]
  const weight = row.weight ? readFace(row.kind, 'weight', readPath(draft, row.weight)) : null
  const style = row.style ? readFace(row.kind, 'style', readPath(draft, row.style)) : null
  // 非规范值照原值说（「字重 半粗」「字形 倾斜」「字重 600」），不归一成「粗体」/「不加粗」
  if (weight?.raw != null) parts.push(st('face.weightValue', { value: optionLabel('weight', weight.raw) }))
  else if (weight && weight.on !== null) parts.push(st(weight.on ? 'face.bold' : 'face.notBold'))
  if (style?.raw != null) parts.push(st('face.styleValue', { value: optionLabel('style', style.raw) }))
  else if (style && style.on !== null) parts.push(st(style.on ? 'face.italic' : 'face.notItalic'))
  const shown = parts.filter((p): p is string => !!p)
  return shown.length ? shown.join(' · ') : st('unset')
}

export function lineSummary(row: (typeof STYLE_LINE_ROWS)[number], draft: Record<string, unknown>): string {
  const raw = readPath(draft, row.path)
  if (raw === undefined) return st('unset')
  if (row.prop === 'direction') return typeof raw === 'string' && raw ? optionLabel('direction', raw) : rawText(raw)
  return ptText(raw) ?? rawText(raw)
}
