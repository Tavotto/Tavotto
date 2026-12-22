import { t as translate } from '@/i18n'
import type { EditableField } from '@/lib/api'
import { PAGE_PT_PROPS, PALETTE_PROP, STYLE_ROLE_PROPS } from '@/lib/stylePresets'
import { cn } from '@/lib/utils'
import { engineLabel, fontFamilyOptionLabel, optionLabel, propLabel, roleName } from '@/components/inspector/roles/registry'
import { Button, IconButton } from '@/components/ui/Button'
import { Card } from '@/components/ui/Card'
import { ICON_SIZE } from '@/components/ui/Icon'
import { ChevronDown, Plus, Trash2, X } from '@/components/ui/icons'
import { ColorField, NumberField } from '@/components/ui/Input'
import { Menu, MenuItem } from '@/components/ui/Menu'
import { Segmented } from '@/components/ui/Segmented'
import { Select } from '@/components/ui/Select'
import { Toggle } from '@/components/ui/Toggle'
import { isPalette, newBrushItemId, nextColor, type BrushItem } from '@/lib/styleBrush'
import { PALETTES } from '@/lib/palette/catalog'
import { ElementSample } from '@/components/inspector/ElementSample'

export const br = (key: string, values?: Record<string, unknown>): string =>
  translate(`brush.${key}` as never, { ns: 'inspector', ...values } as never) as unknown as string

export interface CardData { key: string; role: string; only?: BrushItem['only']; items: BrushItem[] }

const ORDER = ['title', 'axis_label', 'ticks', 'ticklabel', 'text', 'legend', 'legend_text', 'line', 'scatter', 'bar_series', 'bar', 'errorbar', 'fill', 'axes', 'colorbar', 'figure']
export const roleRank = (r: string) => { const i = ORDER.indexOf(r); return i < 0 ? ORDER.length : i }
export const defaultProps = (r: string) => [...(STYLE_ROLE_PROPS[r] ?? []), ...(PALETTE_PROP[r] ? [PALETTE_PROP[r]] : [])]

/** 一个元素一张卡：同类全部一张；只针对某一个的（如「Catalyst」曲线）自己一张 */
export function cardsOf(items: BrushItem[]): CardData[] {
  const by = new Map<string, CardData>()
  for (const i of items) {
    const key = i.only ? `${i.role}#${i.only.index}` : i.role
    const c = by.get(key) ?? { key, role: i.role, only: i.only, items: [] }
    c.items.push(i)
    by.set(key, c)
  }
  return [...by.values()].sort((a, b) => roleRank(a.role) - roleRank(b.role) || (a.only?.index ?? -1) - (b.only?.index ?? -1))
}

const isColor = (v: unknown): v is string => typeof v === 'string' && /^#[0-9a-f]{3,8}$/i.test(v)
const first = (v: unknown) => (Array.isArray(v) ? String(v[0]) : String(v))
const isBold = (v: unknown) => /^(bold|semibold|heavy|black)$/.test(String(v)) || Number(v) >= 600

const ROW_ORDER = ['fontfamily', 'fontsize', 'weight', 'style', 'color', 'facecolor', 'edgecolor', 'linestyle', 'linewidth', 'marker', 'markersize', 'direction']
const rowRank = (p: string) => { const i = ROW_ORDER.indexOf(p); return i < 0 ? 99 : i }

/** 卡片里有什么就套用什么：不要的点 ×，没有的在下面点 + 加进来（值一直留着，加回来还是原来的） */
export function BrushCard({ card, all, fields, open, onOpen, onChange }: {
  card: CardData
  all: BrushItem[]
  fields: EditableField[]
  open: boolean
  onOpen: (v: boolean) => void
  onChange: (items: BrushItem[]) => void
}) {
  const { role, only, items } = card
  const live = items.filter((i) => i.on)
  const name = cardName(card, all)
  const pal = only ? undefined : PALETTE_PROP[role]
  const label = (p: string, list?: boolean) => (p !== pal ? propLabel(p, role) : br(list ? 'palette' : 'oneColor'))
  const patch = (id: string, v: Partial<BrushItem>) => onChange(items.map((i) => (i.id === id ? { ...i, ...v } : i)))
  const rows = [...live].sort((a, b) => rowRank(a.prop) - rowRank(b.prop))
  const common = defaultProps(role)
  const cur = items.find((i) => i.prop === pal)
  const rest = [
    // 「配色」与「统一颜色」二选一，点另一个就换过去
    ...(cur?.on ? [{ prop: pal!, text: label(pal!, !isPalette(cur)), add: () => patch(cur.id, { value: isPalette(cur) ? cur.value[0] : [first(cur.value)] }) }] : []),
    ...items.filter((i) => !i.on).map((i) => ({ prop: i.prop, text: label(i.prop, isPalette(i)), add: () => patch(i.id, { on: true }) })),
    ...fields.filter((f) => !items.some((i) => i.prop === f.prop)).map((f) => ({
      prop: f.prop, text: label(f.prop), add: () => onChange([...items, { id: newBrushItemId(), role, prop: f.prop, value: f.value, on: true, only }]),
    })),
  ].sort((a, b) => +common.includes(b.prop) - +common.includes(a.prop))
  return (
    <Card padding="none" data-brush-card={card.key} className="group/card shrink-0">
      <div className="relative flex items-center gap-2 py-1.5 pl-2 pr-3">
        <button type="button" aria-expanded={open} aria-label={name} onClick={() => onOpen(!open)} className="absolute inset-0 rounded-lg outline-none focus-visible:focus-ring" />
        <ElementSample role={role} v={(p) => live.find((i) => i.prop === p)?.value} />
        <span className="pointer-events-none relative min-w-0 flex-1">
          <span className="block truncate text-base font-medium text-ink" title={name}>{name}</span>
          {!open && <span className="block truncate text-xs text-ink-3">{summary(live, role)}</span>}
        </span>
        <IconButton label={br('remove', { name })} iconSize="xs" className={cn('relative shrink-0 text-ink-3 hover:text-ink', QUIET)} onClick={() => onChange(items.map((i) => ({ ...i, on: false })))}>
          <Trash2 size={ICON_SIZE.xs} />
        </IconButton>
        <ChevronDown size={ICON_SIZE.xs} className={cn('pointer-events-none relative shrink-0 text-ink-3 transition-transform duration-fast', open && 'rotate-180')} />
      </div>
      {open && (
        <div className="flex flex-col gap-1.5 pb-3 pl-3 pr-2">
          {rows.map((i) => (
            <div key={i.id} data-brush-row={i.prop} className="grid min-h-7 grid-cols-[4.5rem_minmax(0,1fr)_1.5rem] items-center gap-1">
              <span className="truncate text-sm text-ink-2" title={label(i.prop, isPalette(i))}>{label(i.prop, isPalette(i))}</span>
              <div className="flex min-w-0"><Value item={i} label={label(i.prop, isPalette(i))} field={fields.find((f) => f.prop === i.prop)} onChange={(v) => patch(i.id, { value: v })} /></div>
              <Remove label={br('remove', { name: label(i.prop, isPalette(i)) })} onClick={() => patch(i.id, { on: false })} />
            </div>
          ))}
          <AddChips className="pt-1" items={rest.map((r) => ({ key: r.prop, label: r.text, add: r.add }))} />
        </div>
      )}
    </Card>
  )
}

export function cardName(card: CardData, all: BrushItem[]): string {
  if (card.only) return engineLabel(card.only.name)
  return all.some((i) => i.on && i.role === card.role && i.only) ? br('allOf', { name: roleName(card.role) }) : roleName(card.role)
}

/** 平时不露，指针进卡片 / 键盘走到时出现；没有悬停的触屏一直露着 */
const QUIET = 'opacity-0 transition-opacity duration-fast focus-visible:opacity-100 group-hover/card:opacity-100 [@media(hover:none)]:opacity-100'

const Remove = ({ label, onClick }: { label: string; onClick: () => void }) => (
  <IconButton label={label} iconSize="xs" className={cn('shrink-0 text-ink-3 hover:text-ink', QUIET)} onClick={onClick}><X size={ICON_SIZE.xs} /></IconButton>
)

/** 还没加进来的：直接写出名字，点一下就加；多出来的收进「更多」 */
export function AddChips({ items, className, max = 3 }: { items: { key: string; label: string; add: () => void }[]; className?: string; max?: number }) {
  if (!items.length) return null
  const cut = items.length > max + 1 ? max : items.length
  return (
    <div className={cn('flex flex-wrap gap-x-1 gap-y-0.5', className)} data-brush-add>
      {items.slice(0, cut).map((i) => (
        <Button key={i.key} variant="ghost" size="sm" className="-ml-1 px-1.5 text-ink-2" onClick={i.add}><Plus size={ICON_SIZE.xs} />{i.label}</Button>
      ))}
      {cut < items.length && (
        <Menu align="end" width={168} trigger={<Button variant="ghost" size="sm" className="-ml-1 px-1.5 text-ink-2">{br('more')}<ChevronDown size={ICON_SIZE.xs} /></Button>}>
          <div className="max-h-72 overflow-y-auto">{items.slice(cut).map((i) => <MenuItem key={i.key} onSelect={i.add}>{i.label}</MenuItem>)}</div>
        </Menu>
      )}
    </div>
  )
}

/** 收起时的一句：最能认出这套样式的三项 */
function summary(items: BrushItem[], role: string): string {
  const rank = ['fontfamily', 'fontsize', 'linewidth', 'linestyle', 'markersize', 'direction', 'frameon', 'spine_linewidth', 'tick_fontsize', 'weight', 'style']
  const at = (p: string) => { const i = rank.indexOf(p); return i < 0 ? 99 : i }
  const pal = items.find(isPalette)
  const text = items.filter((i) => !isPalette(i) && !/alpha/.test(i.prop)).sort((a, b) => at(a.prop) - at(b.prop)).flatMap((i) => {
    const v = i.value
    if (isColor(v)) return []
    if (typeof v === 'number') return [i.prop === 'fontsize' || i.prop === 'linewidth' ? `${+v.toFixed(2)} pt` : `${propLabel(i.prop, role)} ${+v.toFixed(2)}`]
    if (typeof v === 'boolean') return [br(v ? 'on' : 'off', { name: propLabel(i.prop, role) })]
    if (i.prop === 'weight') return isBold(v) ? [optionLabel('weight', 'bold')] : []
    if (i.prop === 'style') return v === 'normal' ? [] : [optionLabel('style', 'italic')]
    if (i.prop === 'marker' && /^none$/i.test(first(v))) return []
    return [i.prop === 'fontfamily' ? fontFamilyOptionLabel(first(v), undefined, [first(v)]) : optionLabel(i.prop, first(v))]
  })
  if (pal && pal.value.length > 1) text.unshift(br('colors', { count: pal.value.length }))
  return text.slice(0, 2 + +(text.join('').length < 16)).join(' · ') || items.map((i) => propLabel(i.prop, role)).slice(0, 3).join(' · ')
}

/** 加颜色时从推荐配色里依次取还没用过的 */
const COLOR_POOL = PALETTES.flatMap((p) => p.colors)

const Pick = ({ label, value, options, onChange }: { label: string; value: string; options: string[][]; onChange: (v: unknown) => void }) => (
  <Segmented className="w-full" ariaLabel={label} value={value} onChange={onChange} items={options.map(([v, l]) => ({ value: v, label: l }))} />
)

function Value({ item, label, field, onChange }: { item: BrushItem; label: string; field?: EditableField; onChange: (v: unknown) => void }) {
  const v = item.value
  if (isPalette(item)) {
    const colors = item.value
    return (
      <div className="flex flex-wrap items-center gap-1" data-brush-palette>
        {colors.map((c, k) => (
          <span key={k} className="group/color relative">
            <ColorField ariaLabel={br('colorN', { n: k + 1 })} value={c} swatchOnly onChange={(n) => onChange(colors.map((x, j) => (j === k ? n : x)))} />
            {colors.length > 1 && (
              <button type="button" aria-label={br('dropColor', { n: k + 1 })} onClick={() => onChange(colors.filter((_, j) => j !== k))}
                className="absolute -right-1.5 -top-1.5 flex size-4 items-center justify-center rounded-full border border-border bg-surface text-ink-2 opacity-0 outline-none transition-opacity duration-fast hover:text-ink focus-visible:opacity-100 focus-visible:focus-ring group-hover/color:opacity-100 [@media(hover:none)]:opacity-100">
                <X size={10} />
              </button>
            )}
          </span>
        ))}
        <IconButton label={br('addColor')} iconSize="xs" className="text-ink-3 hover:text-ink" onClick={() => onChange([...colors, nextColor(colors, COLOR_POOL)])}><Plus size={ICON_SIZE.xs} /></IconButton>
      </div>
    )
  }
  if (typeof v === 'boolean') return <Toggle aria-label={label} checked={v} onChange={onChange} />
  if (typeof v === 'number')
    return <NumberField ariaLabel={label} value={v} precision={2} fill min={PAGE_PT_PROPS.has(item.prop) ? 0 : field?.min} max={PAGE_PT_PROPS.has(item.prop) ? undefined : field?.max}
      step={field?.step ?? (item.prop.includes('size') ? 0.5 : 0.1)} unit={PAGE_PT_PROPS.has(item.prop) ? 'pt' : undefined} onChange={onChange} />
  if (isColor(v)) return <ColorField ariaLabel={label} value={v} onChange={onChange} />
  const cur = first(v)
  const opts = field?.options ?? []
  if (item.prop === 'weight') return <Pick label={label} value={isBold(v) ? 'bold' : 'normal'} options={['normal', 'bold'].map((o) => [o, optionLabel('weight', o)])} onChange={onChange} />
  if (item.prop === 'style') return <Pick label={label} value={cur === 'normal' ? 'normal' : 'italic'} options={['normal', 'italic'].map((o) => [o, optionLabel('style', o)])} onChange={onChange} />
  const all = opts.includes(cur) ? opts : [cur, ...opts]
  if (all.length > 1 && all.length <= 3) return <Pick label={label} value={cur} options={all.map((o) => [o, optionLabel(item.prop, o)])} onChange={onChange} />
  return <Select ariaLabel={label} value={cur} onChange={onChange}
    options={all.map((o) => ({ value: o, label: item.prop === 'fontfamily' ? fontFamilyOptionLabel(o, undefined, all) : optionLabel(item.prop, o) }))} />
}
